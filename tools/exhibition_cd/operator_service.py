"""CD-B1 local root operator service; installation and approval are separate.

No arbitrary command, registry pull, DB write, migration or supplier invocation.
First-cutover legacy baseline only. Never auto-replay an interrupted operation.
"""

import argparse
import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import audit
import cutover
import deployment_evidence as evidence
import gate
import preflight
import preservation
import protected_check
import protected_records as records
from contract import Hold
from docker_engine import DockerEngine
from staging_contract import verify_equivalent

LEGACY_IMAGE = "sha256:5da7315f22d32d049ac8c5bc26cd7f2134a6bf68e0e5914b72fe9a3ae9509fc5"


def require(ok, code):
    if not ok:
        raise Hold(code)


def wait_ready(role, host):
    deadline = time.monotonic() + 60
    while True:
        try:
            health = audit.success_data(*audit.request_route(role, "/api/health", host))
            ready = audit.success_data(*audit.request_route(role, "/api/health/ready", host))
            require(health.get("status") == "healthy" and ready.get("status") == "ready"
                    and ready.get("database") == "available", "ROLE_NOT_READY")
            return
        except Exception:
            if time.monotonic() >= deadline:
                raise Hold("ROLE_READY_TIMEOUT") from None
            time.sleep(2)


class OperatorService:
    def __init__(self, deployment_id, baseline_raw, release_raw, engine):
        self.deployment_id = deployment_id
        self.baseline_raw = baseline_raw
        self.release_raw = release_raw
        self.baseline = records.baseline(baseline_raw)
        self.release = records.release_record(release_raw)
        require(self.baseline.image == LEGACY_IMAGE and LEGACY_IMAGE not in
                {self.release.config_digest, self.release.manifest_digest},
                "UNSUPPORTED_FIRST_BASELINE")
        self.engine = engine
        self.proof = None
        self.approval = None
        self.identity = None

    def resolve_image(self, release):
        require(release == self.release, "RELEASE_IDENTITY_BINDING")
        identity = audit.resolve_local_image(preflight, release)
        require(identity.release == release and identity.runtime_image_id != self.baseline.image,
                "RELEASE_IDENTITY_BINDING")
        require(self.identity is None or self.identity == identity, "RUNTIME_IDENTITY_DRIFT")
        self.identity = identity
        return identity

    def authorize(self, release, deployment_id, action):
        require(release == self.release and deployment_id == self.deployment_id,
                "OPERATION_BINDING")
        require(records.read_record("baseline.json") == self.baseline_raw
                and records.read_record("release.json") == self.release_raw,
                "PROTECTED_RECORD_DRIFT")
        current = records.read_record("approval.json")
        if self.approval is None:
            self.approval = current
        require(current == self.approval, "APPROVAL_CHANGED")
        records.verify_approval(current, baseline_raw=self.baseline_raw,
                                release_raw=self.release_raw, deployment_id=deployment_id,
                                action=action, now=datetime.now(timezone.utc))
        require(Path("/etc/machine-id").read_text().strip() == self.baseline.machine_id,
                "HOST_BASELINE")
        protected_check.check_db(self.baseline)
        self.check_supply()
        if self.identity is not None:
            self.resolve_image(release)
        return True

    def check_supply(self):
        for unit, expected in (
            ("trend-leader-auto-supply.timer", {"ActiveState": "inactive",
                                               "UnitFileState": "disabled"}),
            ("trend-leader-auto-supply.service", {"ActiveState": "inactive"}),
        ):
            cmd = ["/usr/bin/systemctl", "show", unit, "--no-pager"]
            for key in expected:
                cmd.extend(["-p", key])
            actual = dict(line.split("=", 1) for line in
                          preflight.read_command(cmd).splitlines() if "=" in line)
            require(actual == expected, "SUPPLY_NOT_INACTIVE")

    def inspect(self, ref):
        return self.engine.inspect(ref)

    def list_names(self):
        return self.engine.list_names()

    def create(self, stage, old, identity):
        self.authorize(identity.release, self.deployment_id, "apply")
        require(self.identity is not None and identity == self.identity, "RUNTIME_IDENTITY_DRIFT")
        return self.engine.create(stage, old, identity)

    def stop(self, cid):
        self.authorize(self.release, self.deployment_id, self.approval["action"])
        self.engine.stop(cid)

    def rename(self, cid, name):
        self.authorize(self.release, self.deployment_id, self.approval["action"])
        self.engine.rename(cid, name)

    def start(self, cid):
        self.authorize(self.release, self.deployment_id, self.approval["action"])
        self.engine.start(cid)

    def read_data(self, policy):
        started = time.monotonic()
        before = preservation.capture()
        if policy == "legacy":
            preservation.require_legacy_safe(before)
        for target in ("reader", "https"):
            preservation.verify_page(audit.request_route(
                target, "/api/trends?limit=50", self.baseline.https_host), before[policy])
        after = preservation.capture()
        if policy == "legacy":
            preservation.require_legacy_safe(after)
        preservation.same_data(before, after)
        require(before[policy] == after[policy] and time.monotonic() - started < 30,
                "VISIBILITY_WINDOW_DRIFT")
        return after

    def preflight(self, release):
        protected_check.check_identity(self.baseline)
        image = gate.collect("check", self.baseline, release, preflight, audit)
        identity = self.resolve_image(release)
        require(image["runtime_image_id"] == identity.runtime_image_id
                and image["image_store"] == identity.store, "RUNTIME_IDENTITY_DRIFT")
        old = {role: self.engine.bind(role, getattr(self.baseline, role + "_id"))
               for role in cutover.ROLES}
        for role, value in old.items():
            preflight.validate_runtime(role, value, self.baseline.image,
                                       getattr(self.baseline, role + "_fingerprint"))
        data = self.read_data("legacy")
        self.authorize(release, self.deployment_id, "apply")
        self.proof = evidence.build(self.deployment_id, self.baseline_raw,
                                    self.release_raw, data, old)
        evidence.write(self.deployment_id, "apply", self.proof)
        return old

    def verify_role(self, role, cid, release):
        self.authorize(release, self.deployment_id, "apply")
        require(self.inspect(preflight.NAMES[role])["Id"] == cid, "ROLE_ID_DRIFT")
        wait_ready(role, self.baseline.https_host)
        audit.audit_database(role)
        if role == "reader":
            preservation.same_data(self.proof, self.read_data("explore"))
        else:
            for target in ("auth", "https"):
                require(audit.request_route(target, "/api/trends/personalized",
                                            self.baseline.https_host)[0] == 401, "AUTH_GATE")
        return True

    def verify_pair(self, ids, image, policy):
        args = SimpleNamespace(image=image, reader_fingerprint=self.baseline.reader_fingerprint,
                               auth_fingerprint=self.baseline.auth_fingerprint)
        for role in cutover.ROLES:
            wait_ready(role, self.baseline.https_host)
        preflight.check(args)
        for role, cid in ids.items():
            require(self.inspect(preflight.NAMES[role])["Id"] == cid, "FINAL_ROLE_ID")
        audit.verify_reader_sources(self.inspect(preflight.NAMES["reader"]),
                                    self.baseline.reader_sources)
        audit.check_service_evidence(self.baseline.https_host)
        preservation.same_data(self.proof, self.read_data(policy))
        protected_check.check_db(self.baseline)
        self.check_supply()
        return True

    def verify_final(self, release, old, new):
        identity = self.resolve_image(release)
        result = self.verify_pair(new, identity.runtime_image_id, "explore")
        self.authorize(release, self.deployment_id, "apply")
        return result

    def recovery_snapshot(self, old_ids, new_ids):
        """Read using a known currently running API, not a new credential.
        No HTTP health requirement; no fallback after a failed DB probe.
        """
        available = set(self.list_names())
        for role in cutover.ROLES:
            name = preflight.NAMES[role]
            if name not in available:
                continue
            active = self.inspect(name)
            require(active["Id"] in {old_ids[role], new_ids[role]}, "RECOVERY_ACTIVE_ID")
            if active["State"]["Running"] is not True:
                continue
            audit.audit_database(role)
            data = preservation.capture(role)
            preservation.require_legacy_safe(data)
            return data
        raise Hold("RECOVERY_DB_PROBE_UNAVAILABLE")

    def recovery_preflight(self, release, entry):
        old_ids = {"reader": entry.old_reader, "auth": entry.old_auth}
        new_ids = {"reader": entry.new_reader, "auth": entry.new_auth}
        require(old_ids == {role: getattr(self.baseline, role + "_id")
                            for role in cutover.ROLES}, "RECOVERY_BASELINE_IDS")
        self.proof = evidence.validate(evidence.read(self.deployment_id, "apply"),
                                       self.deployment_id, self.baseline_raw,
                                       self.release_raw, old_ids)
        identity = self.resolve_image(release)
        old = {}
        for role in cutover.ROLES:
            prior = self.engine.bind(role, old_ids[role])
            candidate = self.engine.bind(role, new_ids[role])
            require(prior["Image"] == self.baseline.image and preflight.fingerprint(prior) ==
                    getattr(self.baseline, role + "_fingerprint"), "RECOVERY_OLD_CONFIG")
            verify_equivalent(prior, candidate, identity)
            old[role] = prior
        audit.verify_reader_sources(old["reader"], self.baseline.reader_sources)
        current = self.recovery_snapshot(old_ids, new_ids)
        if entry.phase == "COMPLETED":
            for role in cutover.ROLES:
                require(self.inspect(preflight.NAMES[role])["Id"] == new_ids[role],
                        "RECOVERY_ACTIVE_RELEASE")
            self.proof = evidence.build(self.deployment_id, self.baseline_raw,
                                        self.release_raw, current, old)
        else:
            preservation.same_data(self.proof, current)
        self.authorize(release, self.deployment_id, "rollback")
        evidence.write(self.deployment_id, "rollback", self.proof)
        return True

    def verify_restored(self, release, old_ids, new_ids):
        result = self.verify_pair(old_ids, self.baseline.image, "legacy")
        self.authorize(release, self.deployment_id, "rollback")
        return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("check", "apply", "rollback", "rollback-completed"))
    parser.add_argument("--deployment-id")
    args = parser.parse_args(argv)
    try:
        require(os.geteuid() == 0, "LOCAL_ROOT_REQUIRED")
        if args.action == "check":
            require(args.deployment_id is None, "UNEXPECTED_DEPLOYMENT_ID")
            return protected_check.main([])
        require(records.hex_value(args.deployment_id, 32), "INVALID_DEPLOYMENT_ID")
        evidence.protected_directory(evidence.JOURNALS)
        evidence.protected_directory(evidence.EVIDENCE)
        service = OperatorService(args.deployment_id, records.read_record("baseline.json"),
                                  records.read_record("release.json"), DockerEngine(args.deployment_id))
        if args.action == "apply":
            entry = cutover.apply(service.release, args.deployment_id, protected_check.LOCK,
                                  evidence.JOURNALS, service)
        else:
            entry = cutover.rollback(service.release, args.deployment_id, protected_check.LOCK,
                                     evidence.JOURNALS, service,
                                     completed=args.action == "rollback-completed")
        print(json.dumps({"status": entry.phase, "deployment_id": args.deployment_id}))
        return 0
    except Exception:
        print(json.dumps({"status": "HOLD", "reason": "OPERATOR_REVIEW_REQUIRED"}))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
