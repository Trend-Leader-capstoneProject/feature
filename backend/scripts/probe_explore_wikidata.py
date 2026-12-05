"""Standalone non-publishing Slot 6 check. Stage outside the live backend.

Use the existing protected venv with -I -B. Approval is per invocation,
not a persistent new budget or authorization to run supply.
"""

import argparse
import hashlib
import json
import os
import sqlite3
import stat
import subprocess
import sys
from contextlib import closing
from dataclasses import asdict
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs

RUNTIME = Path("/opt/trend-leader-auto-supply")
BACKEND = RUNTIME / "backend"
PYTHON = RUNTIME / "venv/bin/python"
TREE = "29683bc0ca3e96d4b307f9ca5c07bfdbd1067f26"
BLOBS = 309
FIXTURE = "/m/01b638"
QID = "Q190868"
ROLES = ("collect", "write")
APPROVAL = "ONE_TOPIC_TWO_ROLES_MAX_FOUR_HTTP"
RATE_REASONS = frozenset({
    "WIKIDATA_HTTP_429", "WIKIDATA_HTTP_503", "WIKIDATA_MAXLAG",
})
BLOCK_REASONS = frozenset({
    "PROBE_BLOCKED", "PROBE_QUERY_SCOPE", "PROBE_REQUEST_CAP",
    "PROBE_MAXLAG_CHANGED", "WIKIDATA_TIMEOUT", "WIKIDATA_NETWORK_ERROR",
    "WIKIDATA_HTTP_403", "WIKIDATA_HTTP_503", "WIKIDATA_INVALID_JSON",
    "WIKIDATA_API_ERROR", "WIKIDATA_RESPONSE_INVALID",
    "WIKIDATA_RESPONSE_MEDIA_INVALID", "WIKIDATA_SEARCH_RESPONSE_INVALID",
    "WIKIDATA_REDIRECT_BLOCKED", "WIKIDATA_UNEXPECTED_STATUS",
    "WIKIDATA_RESPONSE_TOO_LARGE",
})
GUARD_REASONS = frozenset({
    "UNPROTECTED_DIRECTORY", "UNPROTECTED_RUNTIME_ENTRY",
    "RUNTIME_FILE_INVALID", "RUNTIME_SIZE_INVALID", "RUNTIME_TREE_MISMATCH",
    "PROBE_RESULT_INVALID", "SERVICE_NOT_IDLE", "JOURNAL_ANCHOR_MISMATCH",
    "JOURNAL_SIDECAR_PRESENT", "JOURNAL_IDENTITY_OR_INTEGRITY",
    "JOURNAL_UNRESOLVED_OR_INVALID", "JOURNAL_SLOT6_COLLISION",
    "FOLLOWUP_TARGET_REQUIRED", "SLOT6_NOT_DUE", "ACTIVE_SLOT",
    "PROTECTED_STATE_CHANGED", "APPROVAL_CHANGED", "ROLE_MISMATCH",
    "PROBE_CHILD_BLOCKED", "ISOLATED_LINUX_REQUIRED", "UNPROTECTED_PROBE",
    "ROLE_LAUNCH_REQUIRED", "OPERATOR_APPROVAL_REQUIRED",
    "WIKIDATA_CONTACT_UNAVAILABLE", "WIKIDATA_CONTACT_SCOPE_INVALID",
    "WIKIDATA_CONTACT_INVALID", "EXECUTION_PRINCIPAL_MISMATCH",
})


def require(condition, reason):
    if not condition:
        raise RuntimeError(reason)


def oid(kind, data):
    return hashlib.sha1(f"{kind} {len(data)}\0".encode() + data).digest()


def protected_directory(path):
    for parent in (path, *path.parents):
        info = parent.lstat()
        require(stat.S_ISDIR(info.st_mode) and info.st_uid == 0
                and not info.st_mode & 0o022, "UNPROTECTED_DIRECTORY")


def verify_runtime():
    protected_directory(BACKEND)
    count = 0

    def digest(path):
        nonlocal count
        rows = []
        for item in path.iterdir():
            info = item.lstat()
            require(info.st_uid == 0 and not info.st_mode & 0o022,
                    "UNPROTECTED_RUNTIME_ENTRY")
            name = item.name.encode()
            if stat.S_ISDIR(info.st_mode):
                rows.append((name + b"/", b"40000 " + name + b"\0" + digest(item)))
            else:
                require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1
                        and not info.st_mode & 0o111, "RUNTIME_FILE_INVALID")
                count += 1
                require(count <= BLOBS and info.st_size <= 8 * 1024 * 1024,
                        "RUNTIME_SIZE_INVALID")
                rows.append((name, b"100644 " + name + b"\0"
                             + oid("blob", item.read_bytes())))
        return oid("tree", b"".join(row[1] for row in sorted(rows)))

    require(digest(BACKEND).hex() == TREE and count == BLOBS,
            "RUNTIME_TREE_MISMATCH")


def probe_client(client):
    """Reuse the deployed client; permit only two fixed requests."""
    from app.trend_collection.wikidata_client import WikidataRateLimited

    original = client._request
    count = 0
    phase = "BEFORE_REQUEST"

    def observed(query, *, require_success):
        nonlocal count, phase
        values = parse_qs(query, strict_parsing=True, keep_blank_values=True)
        if count == 0:
            require(values.get("action") == ["query"]
                    and values.get("list") == ["search"]
                    and values.get("srsearch") == ["haswbstatement:P646=" + FIXTURE]
                    and require_success is False, "PROBE_QUERY_SCOPE")
        elif count == 1:
            require(values.get("action") == ["wbgetentities"]
                    and values.get("ids") == [QID]
                    and require_success is True, "PROBE_QUERY_SCOPE")
        else:
            raise RuntimeError("PROBE_REQUEST_CAP")
        require(values.get("maxlag") == ["5"], "PROBE_MAXLAG_CHANGED")
        count += 1
        phase = "REVERSE_LOOKUP" if count == 1 else "ENTITY_DETAIL"
        return original(query, require_success=require_success)

    client._request = observed
    status, reason, deadline = "BLOCKED", "PROBE_BLOCKED", None
    try:
        entity = client.find_topic(FIXTURE)
        if type(entity) is dict and entity.get("id") == QID and count == 2:
            status, reason = "AVAILABLE", "NONE"
        else:
            status, reason = "NO_CONFIRMED_MATCH", "PROBE_MATCH_UNCONFIRMED"
    except WikidataRateLimited as exc:
        if str(exc) in RATE_REASONS:
            status, reason = "RATE_LIMITED", str(exc)
            value = exc.retry_not_before
            if type(value) is int and 0 <= value <= 253402300799:
                deadline = value
    except Exception as exc:
        # Only fixed diagnostic codes, not raw exceptions or provider content.
        if str(exc) in BLOCK_REASONS:
            reason = str(exc)
    finally:
        client._request = original
    return {"status": status, "reason": reason, "phase": phase,
            "http_attempts": count, "retry_not_before": deadline}


def validate_result(value):
    reasons = {
        "AVAILABLE": {"NONE"},
        "NO_CONFIRMED_MATCH": {"PROBE_MATCH_UNCONFIRMED"},
        "BLOCKED": BLOCK_REASONS,
        "RATE_LIMITED": RATE_REASONS,
    }
    require(type(value) is dict and set(value) == {
        "status", "reason", "phase", "http_attempts", "retry_not_before",
    }, "PROBE_RESULT_INVALID")
    status, reason = value["status"], value["reason"]
    count, deadline = value["http_attempts"], value["retry_not_before"]
    require(type(status) is str and status in reasons
            and type(reason) is str and reason in reasons[status]
            and type(count) is int and 0 <= count <= 2
            and value["phase"] == (
                "BEFORE_REQUEST", "REVERSE_LOOKUP", "ENTITY_DETAIL"
            )[count]
            and (status != "AVAILABLE" or count == 2)
            and (status != "RATE_LIMITED" or count > 0)
            and (deadline is None or (status == "RATE_LIMITED"
                 and type(deadline) is int and 0 <= deadline <= 253402300799)),
            "PROBE_RESULT_INVALID")
    return value


def service_guard():
    for name, accepted in (
        ("timer", {"inactive:disabled"}),
        ("service", {"inactive:static", "failed:static"}),
    ):
        result = subprocess.run(
            ["/usr/bin/systemctl", "show", "--no-pager",
             f"trend-leader-auto-supply.{name}", "-p", "ActiveState",
             "-p", "UnitFileState"], capture_output=True, timeout=10,
            check=True, text=True,
        )
        values = dict(row.split("=", 1) for row in result.stdout.splitlines())
        require(values.get("ActiveState", "") + ":"
                + values.get("UnitFileState", "") in accepted, "SERVICE_NOT_IDLE")


def journal_snapshot(base, profile):
    from app.trend_collection.searchapi_explore import GROUPS
    from app.trend_collection.searchapi_explore_snapshot import field_batch_id

    path = base.JOURNAL_PATH
    base._root_directory(path.parent.parent)
    parent, info = path.parent.lstat(), path.lstat()
    require(stat.S_ISDIR(parent.st_mode) and parent.st_uid == profile.writer_uid
            and not parent.st_mode & 0o077 and stat.S_ISREG(info.st_mode)
            and info.st_uid == profile.writer_uid and not info.st_mode & 0o077
            and info.st_nlink == 1 and (info.st_dev, info.st_ino)
            == (profile.journal_device, profile.journal_inode),
            "JOURNAL_ANCHOR_MISMATCH")
    require(not any(os.path.lexists(str(path) + suffix)
                    for suffix in ("-journal", "-wal", "-shm")),
            "JOURNAL_SIDECAR_PRESENT")
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True,
                                 timeout=0)) as conn:
        conn.execute("PRAGMA query_only=ON")
        require(conn.execute("PRAGMA journal_mode").fetchone() == ("delete",)
                and conn.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
                and conn.execute("SELECT journal_id FROM identity").fetchall()
                == [(profile.journal_id,)], "JOURNAL_IDENTITY_OR_INTEGRITY")
        require(not conn.execute(
            "SELECT 1 FROM attempts WHERE profile_id <> ? OR policy_version <> ? "
            "OR target <> ? OR mode <> ? OR investigation_ref <> attempt_id "
            "OR state NOT IN ('COMMITTED','ROLLED_BACK') LIMIT 1",
            (base.PROFILE, base.VERSION, profile.target, "AUTHORIZED_OPERATIONAL"),
        ).fetchone(), "JOURNAL_UNRESOLVED_OR_INVALID")
        ids = [field_batch_id(root, 6) for group in GROUPS for root in group]
        require(not conn.execute(
            "SELECT 1 FROM attempts WHERE batch_id IN ("
            + ",".join("?" for _ in ids) + ") LIMIT 1", ids,
        ).fetchone(), "JOURNAL_SLOT6_COLLISION")
    return hashlib.sha256(path.read_bytes()).hexdigest()


def guard(base, control):
    from app.trend_collection.explore_followup_budget import (
        ISSUANCE_NAME,
        followup,
        reservation_name,
    )

    service_guard()
    verify_runtime()
    with control._control_lock():
        profile = base._read_explore_profile()
        require(profile.environment == "lightsail" and followup(profile) is not None,
                "FOLLOWUP_TARGET_REQUIRED")
        state = control.validate_state(
            control._read_record(base.CONTROL / control.STATE_NAME), profile,
        )
        old = control.legacy.load_state(
            base.CONTROL / "scheduler-state.json", control._read_record,
        )
        now = int(base.now_utc().timestamp())
        require(state["ordinal"] == 5 and state["next_group"] == 1
                and not state["pending"] and not old["pending"]
                and now >= max(state["last_clock"], state["not_before"],
                               old["not_before"])
                and control._followup_window_open(profile, now),
                "SLOT6_NOT_DUE")
        control._verify_issuance(profile)
        control._verify_reservations(profile, 5)
        slot = control._read_record(base.CONTROL / control.SLOT_NAME)
        require(slot == {"disabled": True}, "ACTIVE_SLOT")
        records = tuple(
            control._read_record(base.CONTROL / name)
            for name in (ISSUANCE_NAME, reservation_name(5))
        )
        return profile, state, old, slot, records, journal_snapshot(base, profile)


def run_roles(invoke, check):
    initial = check()
    for role in ROLES:
        try:
            result = validate_result(invoke(initial[0], role))
        finally:
            require(check() == initial, "PROTECTED_STATE_CHANGED")
        print(json.dumps({"role": role, **result}), flush=True)
        if result["status"] != "AVAILABLE":
            return False
    return True


def worker(base, role, digest, launcher):
    from app.trend_collection.publication_policy import _digest
    from scripts.run_explore_supply import _assert_launcher

    _assert_launcher(SimpleNamespace(launcher_pid=launcher))
    with base.approved_cycle(role, explore=True) as profile:
        require(profile.environment == "lightsail"
                and _digest(asdict(profile)) == digest, "APPROVAL_CHANGED")
        client = base._wikidata_client(role, explore=True)
        result = validate_result(probe_client(client))
        require(base._read_explore_profile() == profile, "APPROVAL_CHANGED")
        print(json.dumps(result), flush=True)


def invoke_worker(profile, role):
    import pwd

    from app.trend_collection.publication_policy import _digest

    uid = profile.collector_uid if role == "collect" else profile.writer_uid
    account = pwd.getpwuid(uid)
    require(account.pw_name == ("trend-collector" if role == "collect"
                                else "trend-writer"), "ROLE_MISMATCH")
    child = subprocess.run(
        [str(PYTHON), "-I", "-B", str(Path(__file__).absolute()), "worker",
         "--role", role, "--digest", _digest(asdict(profile)),
         "--launcher", str(os.getpid())],
        cwd=BACKEND, user=uid, group=account.pw_gid, extra_groups=[],
        env={"PATH": "/usr/bin:/bin", "HOME": "/nonexistent", "LANG": "C.UTF-8"},
        input=b"", capture_output=True, timeout=40, check=False,
    )
    require(child.returncode == 0 and len(child.stdout) <= 2048,
            "PROBE_CHILD_BLOCKED")
    return json.loads(child.stdout)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("check", "probe", "worker"))
    parser.add_argument("--approve-probe", choices=(APPROVAL,))
    parser.add_argument("--remaining", type=int)
    parser.add_argument("--wsl-disabled", action="store_true")
    parser.add_argument("--role", choices=ROLES)
    parser.add_argument("--digest")
    parser.add_argument("--launcher", type=int)
    args = parser.parse_args()
    try:
        require(sys.platform == "linux" and sys.flags.isolated
                and sys.dont_write_bytecode, "ISOLATED_LINUX_REQUIRED")
        script = Path(__file__).absolute()
        protected_directory(script.parent)
        info = script.lstat()
        require(stat.S_ISREG(info.st_mode) and info.st_uid == 0
                and not info.st_mode & 0o022 and info.st_nlink == 1,
                "UNPROTECTED_PROBE")
        verify_runtime()
        sys.path.insert(0, str(BACKEND))
        from scripts import (
            explore_supply_control as control,
            run_auto_supply as base,
        )

        if args.action == "worker":
            require(os.geteuid() != 0 and args.role in ROLES
                    and args.launcher is not None and args.digest is not None,
                    "ROLE_LAUNCH_REQUIRED")
            worker(base, args.role, args.digest, args.launcher)
            return 0
        require(os.getuid() == os.geteuid() == 0 and args.wsl_disabled
                and type(args.remaining) is int and args.remaining >= 6
                and (args.action == "probe") == (args.approve_probe == APPROVAL)
                and args.role is None and args.digest is None
                and args.launcher is None, "OPERATOR_APPROVAL_REQUIRED")
        import fcntl

        base._root_directory(base.CONTROL)
        with base._root_file(base.CONTROL / "scheduler.lock") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            if args.action == "check":
                guard(base, control)
                print('{"status":"CHECK_PASS_NO_REQUESTS"}')
                return 0
            available = run_roles(invoke_worker, lambda: guard(base, control))
        print(json.dumps({"status": "AVAILABLE_NO_SUPPLY" if available
                          else "HOLD_NO_SUPPLY"}))
        return 0 if available else 2
    except Exception as exc:
        reason = (
            str(exc) if str(exc) in GUARD_REASONS else "PROBE_GUARD_OR_CHILD_FAILED"
        )
        print(json.dumps({"status": "HOLD_NO_SUPPLY", "reason": reason}))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
