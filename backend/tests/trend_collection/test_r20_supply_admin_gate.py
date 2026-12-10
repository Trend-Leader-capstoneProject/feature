"""R20 operation gate: isolated files and mocked host/provider boundaries."""

import json
from contextlib import contextmanager
from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from hashlib import sha256

import pytest

from app.trend_collection.searchapi_interest_candidate_v2 import _digest
from scripts import (
    r20_supply_admin_gate as gate,
    r20_supply_control as control,
    r20_supply_issuance as issuance,
    r20_supply_transition as transition,
    run_auto_supply as base,
)

NOW = datetime(2026, 12, 7, 12, tzinfo=UTC)
AT = int(NOW.timestamp())


@pytest.fixture
def prepared(tmp_path, monkeypatch):
    raw = {
        "enabled": True, "profile_id": base.PROFILE,
        "policy_version": base.VERSION, "environment": "lightsail",
        "collector_uid": 1001, "writer_uid": 1002, "port": 3309,
        "database": "isolated", "current_user": "trend_auto_writer@localhost",
        "journal_id": "a" * 32, "journal_device": 1, "journal_inode": 2,
        "approved_by": "isolated admin", "g5_ref": "isolated g5",
        "g6_ref": "isolated g6",
        "approved_at": (NOW - timedelta(hours=1)).isoformat(),
        "valid_until": (NOW + timedelta(days=1)).isoformat(),
        "sources": [{
            "source_id": base.INTEREST_SOURCE_ID, "scope": base.R20_SCOPE,
            "rights": base.RIGHTS, "rights_ref": "isolated rights",
        }],
        "r20_budget_id": "b" * 64, "r20_mode": "probe",
    }
    profile = base.parse_profile(raw, NOW, r20=True)
    retired = transition.RetiredPredecessor(
        profile.target, profile.journal_id, 5, 6, 6, AT - 60,
    )
    control_dir = tmp_path / "control"
    control_dir.mkdir()
    runtime = tmp_path / "runtime"
    backend = runtime / "backend"
    backend.mkdir(parents=True)

    def write(name, value):
        (control_dir / name).write_text(json.dumps(value), encoding="utf-8")

    files = {}
    for key in sorted(gate.REQUIRED_FILES):
        path = backend / key
        path.parent.mkdir(parents=True, exist_ok=True)
        data = key.encode()
        path.write_bytes(data)
        files[key] = sha256(data).hexdigest()
    manifest = {"version": 1, "revision": "c" * 40, "files": files}
    write(gate.MANIFEST_NAME, manifest)
    write(transition.NEXT_APPROVAL_NAME, raw)
    write(transition.TRANSITION_NAME, {"wsl_terminal_ref": "isolated WSL"})
    write("approval.json", {"enabled": False})
    auth = {
        "version": 1, "action": "initialize", "ordinal": 0, "mode": "probe",
        "approval_ref": _digest(asdict(profile)),
        "reviewed_at": NOW.isoformat(),
        "valid_until": (NOW + timedelta(hours=1)).isoformat(),
        "approval_evidence_ref": "explicit isolated approval",
        "dashboard_ref": "isolated dashboard observation",
        "credits_remaining": 30,
        "rights_ref": profile.source(None).rights_ref,
        "wsl_terminal_ref": "isolated WSL",
        "runtime_manifest_ref": _digest(manifest),
        "runtime_review_ref": "isolated deployment review",
        "grant_review_ref": "isolated grants review",
    }
    write(gate.AUTH_NAME, auth)
    monkeypatch.setattr(base, "CONTROL", control_dir)
    monkeypatch.setattr(control.legacy, "RUNTIME", runtime)
    monkeypatch.setattr(base, "_root_directory", lambda path: None)
    monkeypatch.setattr(base, "_root_file", lambda path: path.open("rb"))
    monkeypatch.setattr(base, "now_utc", lambda: NOW)
    monkeypatch.setattr(control.time, "time", lambda: AT)
    monkeypatch.setattr(control, "_require_admin", lambda: None)
    monkeypatch.setattr(transition, "check_before_switch", lambda: retired)
    monkeypatch.setattr(transition, "check_transition", lambda _: retired)
    active = []

    @contextmanager
    def lock(name):
        assert name not in active
        active.append(name)
        try:
            yield
        finally:
            assert active.pop() == name

    monkeypatch.setattr(control, "_lock", lock)
    return profile, retired, auth, write, raw, backend, active


def validate(prepared, raw):
    profile, retired, *_ = prepared
    return gate.validate_authorization(
        raw, profile, retired, action="initialize", ordinal=0,
        last_clock=0, now=NOW, wsl_ref="isolated WSL",
    )


def test_credit_floor_preserves_r20_slot_six_and_demo(prepared):
    _, _, auth, *_ = prepared
    assert validate(prepared, auth) == 30
    with pytest.raises(gate.AdminBlocked, match="CREDIT_RESERVE"):
        validate(prepared, {**auth, "credits_remaining": 29})


@pytest.mark.parametrize("key,value", [
    ("action", "run"), ("ordinal", 1), ("mode", "supply"),
    ("approval_ref", "d" * 64), ("rights_ref", "wrong rights"),
    ("wsl_terminal_ref", "wrong WSL"), ("grant_review_ref", "PASS"),
    ("runtime_manifest_ref", "not a digest"), ("credits_remaining", True),
    ("reviewed_at", (NOW + timedelta(seconds=1)).isoformat()),
    ("valid_until", NOW.isoformat()),
])
def test_bad_approval_blocks(prepared, key, value):
    _, _, auth, *_ = prepared
    with pytest.raises(gate.AdminBlocked):
        validate(prepared, {**auth, key: value})


def test_manifest_matches_exact_files(prepared):
    _, _, auth, *_ = prepared
    assert gate.verify_runtime(auth["runtime_manifest_ref"]) == "c" * 40


@pytest.mark.parametrize("damage", ["extra", "missing", "changed", "digest"])
def test_runtime_damage_blocks(prepared, damage):
    _, _, auth, _, _, backend, _ = prepared
    path = backend / "scripts/r20_supply_control.py"
    ref = auth["runtime_manifest_ref"]
    if damage == "extra":
        (backend / "unexpected.py").write_text("unexpected")
    elif damage == "missing":
        path.unlink()
    elif damage == "changed":
        path.write_text("changed")
    else:
        ref = "e" * 64
    with pytest.raises(gate.AdminBlocked):
        gate.verify_runtime(ref)


def test_check_is_read_only_and_init_does_not_activate(prepared):
    _, _, _, _, _, _, active = prepared
    before = {p.name: p.read_bytes() for p in base.CONTROL.iterdir()}
    result = control.check()
    assert result == {
        "status": "ELIGIBLE_NO_REQUESTS", "action": "initialize", "ordinal": 0,
        "required_credits": 30, "activation_authorized": False,
        "execution_performed": False,
    }
    assert {p.name: p.read_bytes() for p in base.CONTROL.iterdir()} == before
    ledger = control.initialize_budget()
    assert ledger.state().reserved_requests == 0
    assert (base.CONTROL / "approval.json").read_bytes() == before["approval.json"]
    assert transition._read(base.CONTROL / control.roles.SLOT_NAME) == control.DISABLED
    assert not active
    with pytest.raises(issuance.IssuanceBlocked):
        control.initialize_budget()


def test_init_denied_before_artifact_creation(prepared):
    _, _, auth, write, *_ = prepared
    write(gate.AUTH_NAME, {**auth, "credits_remaining": 29})
    with pytest.raises(gate.AdminBlocked, match="CREDIT_RESERVE"):
        control.initialize_budget()
    for name in (issuance.ISSUANCE_NAME, issuance.SEAL_NAME, issuance.LEDGER_NAME):
        assert not (base.CONTROL / name).exists()


def stage_run(prepared):
    profile, _, auth, write, raw, *_ = prepared
    ledger = control.initialize_budget()
    write("approval.json", raw)
    run_auth = {**auth, "action": "run", "ordinal": 1,
                "approval_evidence_ref": "separate probe execution approval"}
    write(gate.AUTH_NAME, run_auth)
    return profile, ledger, run_auth


def test_run_rejects_initialization_approval_before_reserving(prepared):
    profile, _, auth, write, *_ = prepared
    _, ledger, _ = stage_run(prepared)
    write(gate.AUTH_NAME, auth)
    with pytest.raises(gate.AdminBlocked):
        control.run_reserved_cycle()
    assert ledger.state().reserved_requests == 0
    assert profile.r20_mode == "probe"


def test_run_reopens_one_ledger_and_reserves_one_cycle(prepared, monkeypatch):
    _, _, _, _, _, _, active = prepared
    _, ledger, _ = stage_run(prepared)
    calls = []
    original = type(ledger).record

    def record(self, event):
        assert active == ["scheduler.lock", "control.lock"]
        return original(self, event)

    def invoke(self, ordinal, mode, role, **kwargs):
        assert active == ["scheduler.lock"]
        assert self.ledger.state().reserved_requests == 2
        assert (ordinal, mode, role) == (1, "probe", "collect")
        calls.append(role)
        return None

    monkeypatch.setattr(type(ledger), "record", record)
    monkeypatch.setattr(control.RoleLauncher, "invoke", invoke)
    result, _ = control.run_reserved_cycle()
    assert result.status == "EMPTY" and result.state.phase == "IDLE"
    assert ledger.state().reserved_requests == 2
    assert calls == ["collect"]
    with pytest.raises(control.diagnostics.Failure, match="R20_COOLDOWN_ACTIVE"):
        control.run_reserved_cycle()
    assert calls == ["collect"]


def test_run_check_does_not_reserve(prepared):
    _, ledger, _ = stage_run(prepared)
    result = control.check()
    assert result["action"] == "run" and result["ordinal"] == 1
    assert result["execution_performed"] is False
    assert ledger.state().reserved_requests == 0


def test_operation_change_before_role_blocks(prepared):
    profile, ledger, auth = stage_run(prepared)
    launcher = control.RoleLauncher(profile, ledger, (auth, 1, 0))
    launcher._check_locked()
    prepared[3](gate.AUTH_NAME, {**auth, "dashboard_ref": "changed observation"})
    with pytest.raises(gate.AdminBlocked, match="APPROVAL_CHANGED"):
        launcher._check_locked()
    assert ledger.state().reserved_requests == 0


def test_expired_or_old_evidence_cannot_authorize_next_cycle(prepared):
    profile, retired, auth, *_ = prepared
    raw = {**auth, "action": "run", "ordinal": 1}
    with pytest.raises(gate.AdminBlocked, match="OUTSIDE_VALIDITY"):
        gate.validate_authorization(
            raw, profile, retired, action="run", ordinal=1,
            last_clock=AT + 1, now=NOW, wsl_ref="isolated WSL",
        )


def test_run_failure_reports_observed_pending_without_retry(prepared, monkeypatch):
    _, ledger, _ = stage_run(prepared)

    def invoke(self, ordinal, mode, role, **kwargs):
        raise control.diagnostics.Failure({
            "stage": "ROLE_EXECUTION", "reason": "CHILD_TIMEOUT", "role": role,
        })

    monkeypatch.setattr(control.RoleLauncher, "invoke", invoke)
    with pytest.raises(control.diagnostics.Failure) as exc:
        control.run_reserved_cycle()
    output = control.diagnostics.failure_output(exc.value, "ADMIN_PREFLIGHT")
    assert output["reason"] == "CHILD_TIMEOUT"
    assert output["role"] == "collect" and output["reservation_pending"] is True
    assert output["reserved_requests"] == 2 and output["retry_authorized"] is False
    assert ledger.state().phase == "COLLECT"
    with pytest.raises(control.diagnostics.Failure, match="R20_RUN_PENDING"):
        control.run_reserved_cycle()


def test_known_finish_persists_after_revocation(prepared):
    profile, ledger, auth = stage_run(prepared)
    launcher = control.RoleLauncher(profile, ledger, (auth, 1, 0))
    common = {"ordinal": 1, "at": AT, "approval_ref": _digest(asdict(profile))}
    launcher.record({**common, "kind": "reserve", "mode": "probe"})
    launcher.record({**common, "kind": "collect"})
    prepared[3]("approval.json", {"enabled": False})
    state = launcher.record({
        **common, "kind": "finish", "status": "EMPTY",
        "retry_not_before": None, "handled": [],
    })
    assert state.phase == "IDLE" and state.reserved_requests == 2


def test_later_probe_requires_new_ordinal_approval(prepared, monkeypatch):
    _, ledger, auth = stage_run(prepared)
    calls = []
    key = "d" * 64

    def invoke(self, ordinal, mode, role, **kwargs):
        calls.append((ordinal, mode, role))
        assert mode == "probe"
        if ordinal == 1:
            assert role == "collect"
            return None
        if role == "collect":
            return {"scope": base.R20_SCOPE, "candidates": [{"case_key": key}]}
        return ((key, "VERIFIED_REVIEW"),)

    monkeypatch.setattr(control.RoleLauncher, "invoke", invoke)
    result, _ = control.run_reserved_cycle()
    assert result.status == "EMPTY"
    now = NOW + timedelta(hours=6)
    monkeypatch.setattr(base, "now_utc", lambda: now)
    monkeypatch.setattr(control.time, "time", lambda: int(now.timestamp()))
    with pytest.raises(gate.AdminBlocked, match="BINDING_MISMATCH"):
        control.run_reserved_cycle()
    prepared[3](gate.AUTH_NAME, {
        **auth, "ordinal": 2, "reviewed_at": now.isoformat(),
        "valid_until": (now + timedelta(hours=1)).isoformat(),
        "approval_evidence_ref": "explicit second probe approval",
        "credits_remaining": 28,
    })
    assert control.check()["required_credits"] == 28
    result, _ = control.run_reserved_cycle()
    assert result.status == "PROBE_COMPLETE"
    assert ledger.state().ordinal == 2 and ledger.state().reserved_requests == 4
    assert ledger.state().next_mode == "supply"
    assert calls == [(1, "probe", "collect"), (2, "probe", "collect"),
                     (2, "probe", "write")]
