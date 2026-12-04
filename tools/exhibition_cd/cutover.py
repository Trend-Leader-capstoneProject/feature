"""B-1 cutover orchestration. No CLI or production authority is provided here.

The future protected adapter must bind all observations and authorization to
the same release, host, DB baseline and operation. Exceptions are HOLD, never
permission to retry. No automatic rollback or container deletion.
"""

import re
from pathlib import Path

from contract import Hold, RuntimeIdentity
from deployment_guard import deployment_lock, fresh_deployment, require_clear_journals
from gate import stable
from journal_contract import Entry, TERMINAL
from journal_store import JournalStore
from preflight import NAMES
from staging_contract import verify_equivalent, verify_staged

ROLES = ("reader", "auth")


def require(ok, reason):
    if not ok:
        raise Hold(reason)


def journal_path(directory, deployment_id):
    require(isinstance(deployment_id, str) and
            re.fullmatch(r"[0-9a-f]{32}", deployment_id), "INVALID_DEPLOYMENT_ID")
    return Path(directory) / ("deployment-" + deployment_id + ".sqlite3")


def names(role, deployment_id):
    base = NAMES[role]
    return base, base + "-stage-" + deployment_id, base + "-rollback-" + deployment_id


def authorize(ops, release, deployment_id, action):
    require(ops.authorize(release, deployment_id, action) is True,
            "RELEASE_NOT_AUTHORIZED")


def observed(ops, cid):
    require(isinstance(cid, str) and re.fullmatch(r"[0-9a-f]{64}", cid),
            "INVALID_CONTAINER_ID")
    value = ops.inspect(cid)
    require(value["Id"] == cid, "CONTAINER_ID_MISMATCH")
    return value


def expect(ops, cid, name, running):
    value = observed(ops, cid)
    require(value["Name"] == "/" + name and value["State"]["Running"] is running,
            "CONTAINER_STATE_MISMATCH")
    require(ops.inspect(name)["Id"] == cid, "NAME_IDENTITY_MISMATCH")
    return value


def append_hold(store, entry):
    # Never overwrite an ambiguous journal result. A failed append itself
    # leaves an unresolved intent or HOLD and blocks a fresh deployment.
    if entry.phase not in TERMINAL and entry.phase != "HOLD":
        store.append(entry, "HOLD")


def apply(release, deployment_id, lock_path, directory, ops):
    """Run the approved release under exclusion using an independently trusted adapter."""
    path = journal_path(directory, deployment_id)
    with fresh_deployment(lock_path, directory, lambda p: JournalStore(p).read()):
        authorize(ops, release, deployment_id, "apply")
        identity = ops.resolve_image(release)
        require(type(identity) is RuntimeIdentity and identity.release == release, "RELEASE_IDENTITY_BINDING")
        old = ops.preflight(release)
        require(set(old) == set(ROLES), "BASELINE_ROLES")
        for role in ROLES:
            base, stage, rollback = names(role, deployment_id)
            require(stable(old[role], expect(ops, old[role]["Id"], base, True)),
                    "BASELINE_DRIFT")
            require(not {stage, rollback} & set(ops.list_names()),
                    "RESERVED_NAME_EXISTS")
        store = JournalStore(path)
        entry = store.initialize(Entry(release.revision, release.manifest_digest,
                                       old["reader"]["Id"], old["auth"]["Id"]))
        try:
            entry = store.append(entry, "STAGE_INTENT")
            new = {}
            for role in ROLES:
                authorize(ops, release, deployment_id, "apply")
                base, stage, rollback = names(role, deployment_id)
                require(stable(old[role], expect(ops, old[role]["Id"], base, True)),
                        "BASELINE_DRIFT")
                cid = ops.create(stage, old[role], identity)
                created = expect(ops, cid, stage, False)
                new[role] = verify_staged(old[role], created, identity, stage)
            # Both stages must exist and pass before the first old API is stopped.
            entry = store.append(entry, "STAGED", staged_ids=tuple(new[r] for r in ROLES))
            for role in ROLES:
                base, stage, rollback = names(role, deployment_id)
                cid = old[role]["Id"]
                entry = store.append(entry, role.upper() + "_INTENT")
                authorize(ops, release, deployment_id, "apply")
                require(stable(old[role], expect(ops, cid, base, True)), "BASELINE_DRIFT")
                verify_staged(old[role], expect(ops, new[role], stage, False), identity, stage)
                require(rollback not in ops.list_names(), "RESERVED_NAME_EXISTS")
                ops.stop(cid)
                expect(ops, cid, base, False)
                ops.rename(cid, rollback)
                expect(ops, cid, rollback, False)
                ops.rename(new[role], base)
                expect(ops, new[role], base, False)
                ops.start(new[role])
                running = expect(ops, new[role], base, True)
                verify_equivalent(old[role], running, identity)
                require(ops.verify_role(role, new[role], release) is True, "ROLE_VERIFY_FAILED")
                entry = store.append(entry, role.upper() + "_VERIFIED")
            for role in ROLES:
                base, stage, rollback = names(role, deployment_id)
                expect(ops, old[role]["Id"], rollback, False)
                verify_equivalent(old[role], expect(ops, new[role], base, True), identity)
            authorize(ops, release, deployment_id, "apply")
            require(ops.verify_final(release, old, new) is True, "FINAL_VERIFY_FAILED")
            entry = store.append(entry, "FINAL_VERIFIED")
            return store.append(entry, "COMPLETED")
        except Exception:
            append_hold(store, entry)
            raise Hold("CUTOVER_HOLD") from None


def rollback(release, deployment_id, lock_path, directory, ops, *, completed=False):
    """Explicit recovery only. Unknown staging IDs need manual reconciliation.

    The adapter must confirm the authorized old image/configuration, database
    and journal identity before any action. Completed releases require explicit
    mode and exact active/retained identity checks.
    """
    path = journal_path(directory, deployment_id)
    with deployment_lock(lock_path):
        authorize(ops, release, deployment_id, "rollback")
        store = JournalStore(path)
        entry = store.read()
        require(entry.release_revision == release.revision and
                entry.release_digest == release.manifest_digest, "JOURNAL_RELEASE_MISMATCH")
        require(entry.phase not in {"ROLLED_BACK", "ROLLBACK_INTENT"}
                and (entry.phase == "COMPLETED") is completed,
                "RECOVERY_REQUIRES_INVESTIGATION")
        require_clear_journals(directory, lambda p: JournalStore(p).read(), recovering=path)
        require(entry.new_reader is not None and entry.new_auth is not None,
                "STAGE_IDS_UNRESOLVED")
        old_ids = {"reader": entry.old_reader, "auth": entry.old_auth}
        new_ids = {"reader": entry.new_reader, "auth": entry.new_auth}
        identity = ops.resolve_image(release)
        require(type(identity) is RuntimeIdentity and identity.release == release, "RELEASE_IDENTITY_BINDING")
        require(ops.recovery_preflight(release, entry) is True, "RECOVERY_PREFLIGHT_FAILED")
        # Validate every identity and allowed name before mutating either role.
        for role in ROLES:
            base, stage, retained = names(role, deployment_id)
            prior, candidate = observed(ops, old_ids[role]), observed(ops, new_ids[role])
            require(prior["Name"] in {"/" + base, "/" + retained}
                    and candidate["Name"] in {"/" + stage, "/" + base},
                    "RECOVERY_NAME_MISMATCH")
            require(not (prior["Name"] == "/" + retained and prior["State"]["Running"]),
                    "RECOVERY_OLD_RUNNING")
            require(not (candidate["Name"] == "/" + stage and candidate["State"]["Running"]),
                    "RECOVERY_STAGE_RUNNING")
            if completed:
                expect(ops, old_ids[role], retained, False)
                # Completed release may have a crashed/stopped API. Exact
                # identity is required, but running is not a rollback precondition.
                expect(ops, new_ids[role], base, candidate["State"]["Running"])
            verify_equivalent(prior, candidate, identity)
        if entry.phase not in {"HOLD", "COMPLETED"}:
            entry = store.append(entry, "HOLD")
        entry = store.append(entry, "ROLLBACK_INTENT")
        try:
            for role in reversed(ROLES):
                authorize(ops, release, deployment_id, "rollback")
                base, stage, retained = names(role, deployment_id)
                prior, candidate = observed(ops, old_ids[role]), observed(ops, new_ids[role])
                require(prior["Name"] in {"/" + base, "/" + retained}
                        and candidate["Name"] in {"/" + stage, "/" + base},
                        "RECOVERY_NAME_MISMATCH")
                if candidate["State"]["Running"]:
                    ops.stop(new_ids[role])
                expect(ops, new_ids[role], candidate["Name"][1:], False)
                if candidate["Name"] == "/" + base:
                    ops.rename(new_ids[role], stage)
                expect(ops, new_ids[role], stage, False)
                if prior["Name"] == "/" + retained:
                    ops.rename(old_ids[role], base)
                prior = observed(ops, old_ids[role])
                if not prior["State"]["Running"]:
                    ops.start(old_ids[role])
                expect(ops, old_ids[role], base, True)
            require(ops.verify_restored(release, old_ids, new_ids) is True,
                    "RESTORE_VERIFY_FAILED")
            return store.append(entry, "ROLLED_BACK")
        except Exception:
            # A failed rollback must not be automatically replayed.
            # Retain ROLLBACK_INTENT for explicit investigation.
            raise Hold("ROLLBACK_HOLD") from None
