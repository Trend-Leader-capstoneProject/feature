"""Standalone privileged smoke test for an ephemeral GitHub-hosted runner.

Never run on a production host. All control/runtime paths are under /run/r20-*.
The protected code is copied unchanged except for a test-only child bootstrap;
the provider and DB boundaries are synthetic. No service/GRANT is changed.
"""

import grp
import json
import os
import pwd
import shutil
import subprocess
import sys
import tempfile
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

NAMES = ("trend-collector", "trend-writer")
NOW = datetime(2026, 12, 7, 2, tzinfo=timezone.utc)
AT = int(NOW.timestamp())

BOOTSTRAP = """
import json
import os
import sys
import time
from datetime import datetime
from pathlib import Path

from scripts import run_auto_supply as base
from scripts import _r20_child_original as child

ROOT = Path(__file__).resolve().parents[2].parent
base.CONTROL = ROOT / "control"
base.now_utc = lambda: datetime.fromisoformat("2026-12-07T02:00:00+00:00")
role = sys.argv[1]
other = "write" if role == "collect" else "collect"

def blocked(path):
    try:
        with path.open("rb"):
            raise AssertionError("cross-role file accessible")
    except PermissionError:
        pass

def trending(self):
    assert self._key == "synthetic-" + role
    assert self._trending_only and os.getgroups() == []
    blocked(base.CONTROL / f"searchapi-{other}-credentials.json")
    if role == "collect":
        blocked(base.CONTROL / "writer-password")
    try:
        (base.CONTROL / "approval.json").open("wb")
    except PermissionError:
        pass
    else:
        raise AssertionError("approval writable")
    observe = ROOT / "observations" / role / "result.json"
    assert not observe.exists()
    observe.write_text(json.dumps({"uid": os.getuid(), "gid": os.getgid(),
                                   "pid": os.getpid(), "ppid": os.getppid(),
                                   "groups": os.getgroups()}))
    scenario = (base.CONTROL / "test-scenario").read_text()
    if scenario == "timeout":
        time.sleep(30)
    if scenario == "overflow":
        while True:
            os.write(1, b"x" * 8192)
    return {
        "search_parameters": {"engine": "google_trends_trending_now",
                              "geo": "KR", "time": "past_24_hours"},
        "trends": [{"query": "RTX 5090 그래픽카드", "categories": ["technology"],
                    "is_active": True, "start_date": base.now_utc().isoformat()}],
    }

def no_write(*args, **kwargs):
    raise AssertionError("probe attempted DB write")

base.SearchApiClient.trending_now = trending
base._write = no_write
raise SystemExit(child.main())
"""


def protected_json(path, data, mode=0o644, gid=0):
    path.write_text(json.dumps(data), encoding="utf-8")
    path.chmod(mode)
    os.chown(path, 0, gid)


def smoke(root, accounts):
    # No import from a caller-controlled PYTHONPATH.
    source = Path(__file__).resolve().parents[2]
    runtime = root / "runtime"
    backend = runtime / "backend"
    backend.mkdir(parents=True)
    for name in ("app", "scripts"):
        shutil.copytree(source / name, backend / name,
                        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    scripts = backend / "scripts"
    (scripts / "run_r20_supply.py").rename(scripts / "_r20_child_original.py")
    (scripts / "run_r20_supply.py").write_text(BOOTSTRAP, encoding="utf-8")
    python = runtime / "venv/bin/python"
    python.parent.mkdir(parents=True)
    python.symlink_to(Path(sys.executable).resolve())
    sys.path.insert(0, str(backend))

    from app.trend_collection.r20_supply_budget import BudgetAnchor, BudgetLedger
    from app.trend_collection.r20_supply_cycle import run_cycle
    from app.trend_collection.searchapi_interest_candidate_v2 import _digest
    from scripts import r20_supply_control as control, run_auto_supply as base

    control.legacy.RUNTIME = runtime
    base.CONTROL = root / "control"
    base.CONTROL.mkdir()
    base.now_utc = lambda: NOW
    collector, writer = accounts
    approval = {
        "enabled": True, "profile_id": base.PROFILE,
        "policy_version": base.VERSION,
        "sources": [{"source_id": base.INTEREST_SOURCE_ID, "scope": base.R20_SCOPE,
                     "rights": base.RIGHTS, "rights_ref": "isolated test"}],
        "environment": "lightsail", "collector_uid": collector.pw_uid,
        "writer_uid": writer.pw_uid, "port": 3309, "database": "isolated",
        "current_user": "trend_auto_writer@localhost",
        "journal_id": "a" * 32, "journal_device": 1, "journal_inode": 2,
        "approved_at": (NOW - timedelta(hours=1)).isoformat(),
        "valid_until": (NOW + timedelta(hours=1)).isoformat(),
        "approved_by": "isolated", "g5_ref": "isolated", "g6_ref": "isolated",
        "r20_budget_id": "b" * 64, "r20_mode": "probe",
    }
    protected_json(base.CONTROL / "approval.json", approval)
    protected_json(base.CONTROL / "searchapi-interest-topics.json",
                   {"RTX 5090 그래픽카드": ["IT_DIGITAL", "PC·하드웨어"]})
    observations = root / "observations"
    observations.mkdir()
    for role, account in zip(("collect", "write"), accounts, strict=True):
        protected_json(base.CONTROL / f"searchapi-{role}-credentials.json",
                       {"api_key": "synthetic-" + role}, 0o640, account.pw_gid)
        private = observations / role
        private.mkdir(mode=0o700)
        os.chown(private, account.pw_uid, account.pw_gid)
    protected_json(base.CONTROL / "writer-password", "fake", 0o640, writer.pw_gid)
    for name in ("scheduler.lock", "control.lock"):
        (base.CONTROL / name).touch(mode=0o644)
    slot_path = base.CONTROL / control.roles.SLOT_NAME
    protected_json(slot_path, control.DISABLED)
    approved = base._read_r20_profile()
    assert control.roles.role_accounts(approved)["collect"].pw_uid == collector.pw_uid
    # Only predecessor/issuance/operation attestations are synthetic here.
    # All root-file checks, role slots, locks, claims, Popen and IPC are real.
    def check_locked(self):
        assert base._read_r20_profile() == self.profile
        control._assert_disabled()

    control.RoleLauncher._check_locked = check_locked
    control.gate.verify_runtime = lambda ref: None
    ledger_path = base.CONTROL / control.LEDGER_NAME
    ref = _digest(asdict(approved))
    auth = {"action": "run", "ordinal": 1, "mode": "probe",
            "approval_ref": ref, "reviewed_at": NOW.isoformat(),
            "valid_until": (NOW + timedelta(minutes=5)).isoformat(),
            "runtime_manifest_ref": "c" * 64}
    protected_json(base.CONTROL / control.gate.AUTH_NAME, auth)
    pids = []
    atomic = control.legacy.atomic_json

    def capture(path, value, mode):
        atomic(path, value, mode)
        if path == slot_path and "child_pid" in value:
            pids.append(value["child_pid"])

    control.legacy.atomic_json = capture

    def reset(scenario):
        # New isolated test fixture only, never a production reset.
        if ledger_path.exists():
            shutil.rmtree(ledger_path)
        ledger_path.mkdir(mode=0o700)
        for role in ("collect", "write"):
            (observations / role / "result.json").unlink(missing_ok=True)
        (base.CONTROL / "test-scenario").write_text(scenario)
        ledger = BudgetLedger(ledger_path, BudgetAnchor(
            approved.r20_budget_id, approved.target, approved.journal_id, AT,
        ))
        ledger.initialize()
        return ledger, control.RoleLauncher(approved, ledger, (auth, 1, 0))

    def check_observation(role, account, pid):
        raw = json.loads((observations / role / "result.json").read_text())
        assert raw == {"uid": account.pw_uid, "gid": account.pw_gid,
                       "pid": pid, "ppid": os.getpid(), "groups": []}
        assert not Path(f"/proc/{pid}").exists()

    ledger, launcher = reset("normal")
    with control._lock("scheduler.lock"):
        result = run_cycle(
            ledger, mode="probe", approval_ref=ref, clock=lambda: AT,
            check_current=launcher.check_current, record_event=launcher.record,
            invoke_collect=lambda n, m, h: launcher.invoke(n, m, "collect", handled=h),
            invoke_write=lambda n, m, p: launcher.invoke(n, m, "write", preview=p),
        )
    assert result.status == "PROBE_COMPLETE" and result.state.reserved_requests == 2
    assert result.outcomes[0][1] == "VERIFIED_REVIEW"
    assert len(pids) == 2 and pids[0] != pids[1]
    for role, account, pid in zip(("collect", "write"), accounts, pids, strict=True):
        check_observation(role, account, pid)
    assert control._read_record(slot_path) == control.DISABLED
    print("R20_LINUX_PROBE_PASS: two real separated roles; synthetic provider, zero DB")

    # Real UID/GID mismatch and child PID binding without any role call.
    def rejected(*, uid, gid, groups, wrong_pid, reason, changed=False):
        with control._lock("control.lock"):
            process = subprocess.Popen(
                [str(python), "-E", "-s", "-B", "-m",
                 "scripts.run_r20_supply", "collect"],
                cwd=backend, user=uid, group=gid, extra_groups=groups,
                env={"PATH": "/usr/bin:/bin", "HOME": "/nonexistent",
                     "LANG": "C.UTF-8"},
                stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
            )
            raw = control._slot(approved, 1, "collect", process.pid, NOW, None, (),
                                authorization=auth)
            if wrong_pid:
                raw["child_pid"] += 1
            atomic(slot_path, raw, 0o644)
            if changed:
                protected_json(base.CONTROL / control.gate.AUTH_NAME,
                               {**auth, "dashboard_ref": "changed"})
        try:
            out = control.ipc.exchange(process, b'{"mode":"probe","preview":null}',
                                       limit=base.MAX_INPUT, timeout=15)
            try:
                control._decode(process.returncode, base._json(out), "collect",
                                mode="probe")
            except control.diagnostics.Failure as exc:
                assert exc.details["reason"] == reason, exc.details
            else:
                raise AssertionError("unauthorized role accepted")
        finally:
            control.ipc.reap(process)
            atomic(slot_path, control.DISABLED, 0o644)
            protected_json(base.CONTROL / control.gate.AUTH_NAME, auth)

    for role in ("collect", "write"):
        (observations / role / "result.json").unlink()
    rejected(uid=writer.pw_uid, gid=writer.pw_gid, groups=[], wrong_pid=False,
             reason="EXECUTION_PRINCIPAL_MISMATCH")
    rejected(uid=collector.pw_uid, gid=collector.pw_gid,
             groups=[writer.pw_gid], wrong_pid=False,
             reason="R20_ROLE_GROUP_MISMATCH")
    rejected(uid=collector.pw_uid, gid=collector.pw_gid, groups=[], wrong_pid=True,
             reason="R20_SLOT_BINDING_MISMATCH")
    rejected(uid=collector.pw_uid, gid=collector.pw_gid, groups=[], wrong_pid=False,
             reason="R20_OPERATION_APPROVAL_CHANGED", changed=True)
    assert not (observations / "collect" / "result.json").exists()
    print("R20_LINUX_ROLE_DENIAL_PASS: UID, groups, PID, changed operation approval")

    for scenario, reason in (("timeout", "CHILD_TIMEOUT"),
                             ("overflow", "R20_CHILD_OUTPUT_INVALID")):
        ledger, launcher = reset(scenario)
        common = {"ordinal": 1, "at": AT, "approval_ref": ref}
        control.CHILD_TIMEOUT = 5
        with control._lock("scheduler.lock"):
            launcher.record({**common, "kind": "reserve", "mode": "probe"})
            launcher.record({**common, "kind": "collect"})
            try:
                launcher.invoke(1, "probe", "collect")
            except control.diagnostics.Failure as exc:
                assert exc.details["reason"] == reason, exc.details
            else:
                raise AssertionError("expected bounded failure")
        check_observation("collect", collector, pids[-1])
        assert ledger.state().phase == "COLLECT"
        assert ledger.state().reserved_requests == 2
        assert control._read_record(slot_path) == control.DISABLED
        with control._lock("control.lock"):
            pass
        print(f"R20_LINUX_{scenario.upper()}_PASS: killed/reaped, pending preserved")


def main():
    if (sys.platform != "linux" or os.getuid() != 0 or os.geteuid() != 0
            or sys.argv[1:] != ["--isolated-ci"]
            or os.environ.get("RUNNER_ENVIRONMENT") != "github-hosted"):
        raise SystemExit("Requires explicit isolated GitHub-hosted Linux runner")
    for name in NAMES:
        for lookup in (pwd.getpwnam, grp.getgrnam):
            try:
                lookup(name)
            except KeyError:
                continue
            raise SystemExit("Test identity already exists; refusing to modify it")
    created = []
    try:
        for name in NAMES:
            subprocess.run(["useradd", "--system", "--user-group", "--no-create-home",
                            "--shell", "/usr/sbin/nologin", name], check=True)
            created.append(name)
        with tempfile.TemporaryDirectory(prefix="r20-", dir="/run") as directory:
            root = Path(directory)
            root.chmod(0o755)
            smoke(root, tuple(pwd.getpwnam(name) for name in NAMES))
    finally:
        for name in reversed(created):
            subprocess.run(["userdel", name], check=True)
    print("R20_LINUX_IPC_SMOKE_PASS")


if __name__ == "__main__":
    main()
