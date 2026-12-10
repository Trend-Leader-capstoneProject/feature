"""R20 launcher: durable role claim and child PID binding, no live requests."""

import json
import os
import subprocess
from contextlib import contextmanager
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from app.trend_collection.r20_supply_budget import (
    BudgetAnchor,
    BudgetBlocked,
    BudgetLedger,
)
from app.trend_collection.searchapi_interest_candidate_v2 import _digest
from scripts import (
    r20_supply_control as control,
    run_auto_supply as base,
    run_r20_supply as child_cli,
)

NOW = datetime(2026, 12, 7, tzinfo=timezone.utc)
AT = int(NOW.timestamp())


def empty_report(*, probe=False):
    summary = {
        "raw_total": 0, "duplicate_groups": 0, "selected_count": 0,
        "pending_evidence_total": 0, "pending_proposed_total": 0,
        "outcomes": {}, "keyword_statuses": {},
        "scope_reasons": {}, "direct_reasons": {}, "direct_methods": {},
        "assessed_by_hint": {}, "multi_tag_total": 0,
        "eligible_by_root": dict.fromkeys(control.ipc.ROOT_ORDER, 0),
    }
    report = {"k1": summary, "k2": summary}
    if probe:
        report["pending_evidence"] = []
    return report


def profile():
    return base.R20Profile(
        sources=(), environment="lightsail", collector_uid=1001, writer_uid=1002,
        port=3309, database="isolated", current_user="trend_auto_writer@localhost",
        journal_id="a" * 32, journal_device=1, journal_inode=2,
        approved_at=(NOW - timedelta(hours=1)).isoformat(),
        valid_until=(NOW + timedelta(hours=1)).isoformat(), approved_by="test",
        g5_ref="test", g6_ref="test", r20_budget_id="b" * 64, r20_mode="probe",
    )


@pytest.fixture
def prepared(tmp_path, monkeypatch):
    approved = profile()
    path = tmp_path / control.LEDGER_NAME
    path.mkdir(mode=0o700)
    ledger = BudgetLedger(path, BudgetAnchor(
        approved.r20_budget_id, approved.target, approved.journal_id, AT,
    ))
    ledger.initialize()
    ref = _digest(asdict(approved))
    ledger.record({"kind": "reserve", "at": AT, "ordinal": 1,
                   "approval_ref": ref, "mode": "probe"})
    ledger.record({"kind": "collect", "at": AT, "ordinal": 1,
                   "approval_ref": ref})
    auth = {"action": "run", "ordinal": 1, "mode": "probe",
            "approval_ref": ref, "reviewed_at": NOW.isoformat(),
            "valid_until": (NOW + timedelta(minutes=5)).isoformat(),
            "runtime_manifest_ref": "c" * 64}
    launcher = control.RoleLauncher(approved, ledger, (auth, 1, 0))
    active = set()
    records = []

    @contextmanager
    def lock(name):
        assert name not in active
        active.add(name)
        try:
            yield
        finally:
            active.remove(name)

    def atomic(path, value, mode):
        assert "control.lock" in active and mode == 0o644
        records.append(value)

    monkeypatch.setattr(control, "_require_admin", lambda: None)
    monkeypatch.setattr(control, "_lock", lock)
    monkeypatch.setattr(control.RoleLauncher, "_check_locked", lambda self: None)
    monkeypatch.setattr(control.gate, "verify_runtime", lambda ref: None)
    monkeypatch.setattr(base, "CONTROL", tmp_path)
    monkeypatch.setattr(base, "now_utc", lambda: NOW)
    monkeypatch.setattr(control.legacy, "atomic_json", atomic)
    import pwd

    monkeypatch.setattr(pwd, "getpwuid", lambda uid: SimpleNamespace(
        pw_name="trend-collector" if uid == 1001 else "trend-writer",
        pw_gid=uid,
    ))
    return launcher, active, records


def test_slot_binds_operation_and_caps_expiry(prepared):
    launcher, _, _ = prepared
    approved = launcher.profile
    auth = launcher.authorization[0]
    pid = os.getpid() + 1
    slot = control._slot(approved, 1, "collect", pid, NOW, None, (),
                         authorization=auth)
    assert slot["operation_ref"] == _digest(auth)
    assert slot["expires_at"] == auth["valid_until"]
    control.roles.validate_operation_binding(auth, approved, slot, NOW)
    with pytest.raises(base.SupplyBlocked, match="APPROVAL_CHANGED"):
        control.roles.validate_operation_binding(
            {**auth, "dashboard_ref": "changed"}, approved, slot, NOW,
        )
    with pytest.raises(base.SupplyBlocked, match="OUTSIDE_VALIDITY"):
        control.roles.validate_operation_binding(
            auth, approved, slot, NOW + timedelta(minutes=5),
        )
    with pytest.raises(RuntimeError, match="OPERATION_APPROVAL_TOO_SHORT"):
        control._slot(approved, 1, "collect", pid, NOW + timedelta(minutes=4),
                      None, (), authorization=auth)


def test_runtime_change_blocks_before_launch(prepared, monkeypatch):
    launcher, _, records = prepared

    def verify(ref):
        assert ref == "c" * 64
        raise control.gate.AdminBlocked("R20_RUNTIME_CONTENT_MISMATCH")

    monkeypatch.setattr(control.gate, "verify_runtime", verify)
    monkeypatch.setattr(control.subprocess, "Popen",
                        lambda *a, **k: pytest.fail("no process"))
    with pytest.raises(control.diagnostics.Failure, match="CONTENT_MISMATCH"):
        launcher.invoke(1, "probe", "collect")
    assert not records
    assert launcher.ledger.state().phase == "COLLECT"
    assert launcher.ledger.state().reserved_requests == 2


def test_cleanup_failure_preserves_prior_timeout(prepared, monkeypatch):
    launcher, _, records = prepared
    child = SimpleNamespace(pid=os.getpid() + 1)
    monkeypatch.setattr(control.subprocess, "Popen", lambda *a, **k: child)

    def timeout(*args, **kwargs):
        raise subprocess.TimeoutExpired("secret command", 120)

    def cleanup(*args):
        raise OSError("secret path")

    monkeypatch.setattr(control.ipc, "exchange", timeout)
    monkeypatch.setattr(control.ipc, "reap", cleanup)
    with pytest.raises(control.diagnostics.Failure) as exc:
        launcher.invoke(1, "probe", "collect")
    assert exc.value.details == {
        "stage": "ROLE_CLEANUP", "role": "collect",
        "reason": "CHILD_CLEANUP_FAILED", "prior_reason": "CHILD_TIMEOUT",
    }
    assert records[-1] == control.DISABLED
    assert launcher.ledger.state().phase == "COLLECT"
    assert launcher.ledger.state().reserved_requests == 2


def test_durable_claim_requires_live_instance_and_exact_role(prepared):
    launcher, _, _ = prepared
    ledger = launcher.ledger
    ref = _digest(asdict(launcher.profile))
    args = dict(ordinal=1, role="collect", approval_ref=ref,
                preview_ref=None, handled=frozenset())
    ledger.assert_role_claim(**args)
    ledger.claim_role_launch(**args)
    with pytest.raises(BudgetBlocked, match="R20_ROLE_LAUNCH_ALREADY_CONSUMED"):
        ledger.claim_role_launch(**args)
    with pytest.raises(BudgetBlocked):
        BudgetLedger(ledger.path, ledger.anchor).assert_role_claim(**args)
    for override in ({"role": "write"}, {"preview_ref": "a" * 64},
                     {"approval_ref": "c" * 64}, {"ordinal": 2}):
        with pytest.raises(BudgetBlocked):
            ledger.assert_role_claim(**{**args, **override})


def test_writer_claim_binds_preview(prepared):
    launcher, _, _ = prepared
    ledger = launcher.ledger
    ref = _digest(asdict(launcher.profile))
    ledger.record({"kind": "write", "at": AT, "ordinal": 1,
                   "approval_ref": ref, "preview_ref": "e" * 64})
    args = dict(ordinal=1, role="write", approval_ref=ref,
                preview_ref="e" * 64, handled=frozenset())
    ledger.assert_role_claim(**args)
    assert ledger.state().preview_ref == "e" * 64
    with pytest.raises(BudgetBlocked):
        ledger.assert_role_claim(**{**args, "preview_ref": "f" * 64})


@pytest.mark.parametrize("failure", [False, True])
def test_issue_before_input_and_always_disable(prepared, monkeypatch, failure):
    launcher, active, records = prepared
    pid = os.getpid() + 1
    invocations = []

    class Process:
        returncode = None

        def __init__(self, command, **kwargs):
            assert "control.lock" in active
            assert launcher.ledger.state().phase == "COLLECT"
            assert not records
            assert command[-3:] == ["-m", "scripts.run_r20_supply", "collect"]
            assert kwargs["user"] == 1001 and kwargs["extra_groups"] == []
            self.pid = pid
            invocations.append(self)

    def exchange(child, data, *, limit, timeout):
        assert not active and limit == base.MAX_INPUT
        assert records[-1]["child_pid"] == pid
        assert json.loads(data) == {"mode": "probe", "preview": None}
        if failure:
            raise subprocess.TimeoutExpired("synthetic", timeout)
        child.returncode = 0
        return json.dumps({"status": "COLLECTED", "preview": None,
                           "report": empty_report(probe=True)}).encode()

    def reap(child):
        if child.returncode is None:
            child.returncode = -9

    monkeypatch.setattr(control.ipc, "exchange", exchange)
    monkeypatch.setattr(control.ipc, "reap", reap)
    monkeypatch.setattr(control.subprocess, "Popen", Process)
    if failure:
        with pytest.raises(control.diagnostics.Failure) as exc:
            launcher.invoke(1, "probe", "collect")
        assert exc.value.details == {
            "stage": "ROLE_EXECUTION", "reason": "CHILD_TIMEOUT", "role": "collect",
        }
        assert invocations[0].returncode == -9
    else:
        assert launcher.invoke(1, "probe", "collect") is None
    assert records[-1] == control.DISABLED
    assert launcher.ledger.state().phase == "COLLECT"
    with pytest.raises(RuntimeError, match="R20_ROLE_LAUNCH_BLOCKED"):
        launcher.invoke(1, "probe", "collect")
    assert len(invocations) == 1


@pytest.mark.parametrize("code,data,role", [
    (2, {"status": "HOLD"}, "write"),
    (0, {"status": "RATE_LIMITED", "retry_not_before": None}, "collect"),
    (0, {"status": "VERIFIED", "outcomes": [], "report": {}}, "collect"),
    (0, {"status": "COLLECTED", "preview": None, "report": {}}, "write"),
])
def test_unknown_child_output_holds(code, data, role):
    with pytest.raises(RuntimeError):
        control._decode(code, data, role, mode="probe")


def test_child_mode_mismatch_before_role(monkeypatch):
    monkeypatch.setattr(base, "_read_r20_profile", profile)
    monkeypatch.setattr(child_cli.roles, "collect_role",
                        lambda: pytest.fail("no role request"))
    with pytest.raises(base.SupplyBlocked, match="R20_CHILD_MODE_MISMATCH"):
        child_cli.dispatch("collect", {"mode": "supply", "preview": None})


def test_child_rejects_malformed_input_before_approval(monkeypatch):
    monkeypatch.setattr(base, "_read_r20_profile",
                        lambda: pytest.fail("no approval read"))
    with pytest.raises(base.SupplyBlocked):
        child_cli.dispatch("collect", {"preview": None})
