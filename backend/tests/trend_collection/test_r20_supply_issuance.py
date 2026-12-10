"""R20 issuance: real temporary files, mocked predecessor/host boundary."""

import json
from contextlib import contextmanager
from dataclasses import asdict, replace
from datetime import UTC, datetime, timedelta

import pytest

from app.trend_collection.r20_supply_budget import BudgetLedger
from app.trend_collection.searchapi_interest_candidate_v2 import _digest
from scripts import (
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
    files = {
        transition.NEXT_APPROVAL_NAME: raw,
        transition.TRANSITION_NAME: {"retired": "synthetic predecessor"},
        "approval.json": {"enabled": False},
    }
    for name, value in files.items():
        (tmp_path / name).write_text(json.dumps(value))
    monkeypatch.setattr(base, "CONTROL", tmp_path)
    monkeypatch.setattr(base, "now_utc", lambda: NOW)
    monkeypatch.setattr(transition, "_read", lambda path: base._json(
        path.read_bytes(),
    ))
    monkeypatch.setattr(transition, "check_before_switch", lambda: retired)
    return profile, retired, tmp_path


def test_issue_preserves_predecessor_and_staged_approval(prepared):
    profile, retired, path = prepared
    before = {p.name: p.read_bytes() for p in path.iterdir()}
    ledger = issuance.issue_locked()
    assert ledger.state().reserved_requests == 0
    assert ledger.anchor.not_before == AT
    assert ledger.probe_approval_ref() is None
    assert (path / issuance.ISSUANCE_NAME).is_file()
    assert (path / issuance.SEAL_NAME).is_file()
    assert all((path / name).read_bytes() == data
               for name, data in before.items())
    assert not (path / control.roles.SLOT_NAME).exists()
    issuance.verify_issued(profile, ledger, retired)
    with pytest.raises(issuance.IssuanceBlocked, match="ALREADY_ISSUED"):
        issuance.issue_locked()


def test_partial_issue_is_never_retried(prepared, monkeypatch):
    profile, retired, path = prepared

    def interrupted(self):
        assert (path / issuance.ISSUANCE_NAME).is_file()
        raise OSError("synthetic interruption")

    monkeypatch.setattr(BudgetLedger, "initialize", interrupted)
    with pytest.raises(OSError):
        issuance.issue_locked()
    assert not (path / issuance.SEAL_NAME).exists()
    with pytest.raises(issuance.IssuanceBlocked, match="ALREADY_ISSUED"):
        issuance.issue_locked()
    marker = json.loads((path / issuance.ISSUANCE_NAME).read_text())
    assert marker["anchor"]["budget_id"] == profile.r20_budget_id
    assert marker["retired"] == asdict(retired)


@pytest.mark.parametrize("name", [issuance.ISSUANCE_NAME, issuance.SEAL_NAME,
                                  issuance.LEDGER_NAME, control.roles.SLOT_NAME])
def test_existing_artifact_prevents_issuance(prepared, name):
    _, _, path = prepared
    (path / name).write_text("{}")
    with pytest.raises(issuance.IssuanceBlocked, match="ALREADY_ISSUED"):
        issuance.issue_locked()


def test_predecessor_failure_creates_no_issuance(prepared, monkeypatch):
    _, _, path = prepared

    def blocked():
        raise transition.TransitionBlocked("synthetic pending predecessor")

    monkeypatch.setattr(transition, "check_before_switch", blocked)
    before = set(path.iterdir())
    with pytest.raises(transition.TransitionBlocked):
        issuance.issue_locked()
    assert set(path.iterdir()) == before


@pytest.mark.parametrize("damage", ["transition", "approval", "seal", "anchor"])
def test_changed_evidence_blocks_runtime(prepared, damage):
    profile, retired, path = prepared
    ledger = issuance.issue_locked()
    if damage == "transition":
        (path / transition.TRANSITION_NAME).write_text('{"changed":true}')
    elif damage == "approval":
        file = path / transition.NEXT_APPROVAL_NAME
        raw = json.loads(file.read_text())
        raw["g5_ref"] = "different approval"
        file.write_text(json.dumps(raw))
    elif damage == "seal":
        (path / issuance.SEAL_NAME).write_text("{}")
    else:
        file = ledger.path / "00.json"
        file.chmod(0o400)
    with pytest.raises(issuance.IssuanceBlocked):
        issuance.verify_issued(profile, ledger, retired)


@pytest.mark.parametrize("name", [issuance.ISSUANCE_NAME, issuance.SEAL_NAME])
def test_missing_issue_evidence_never_allows_role(prepared, name):
    profile, retired, path = prepared
    ledger = issuance.issue_locked()
    (path / name).unlink()
    with pytest.raises(FileNotFoundError):
        issuance.verify_issued(profile, ledger, retired)
    with pytest.raises(issuance.IssuanceBlocked, match="ALREADY_ISSUED"):
        issuance.issue_locked()


def test_fresh_ledger_cannot_replace_existing_issue(prepared):
    profile, retired, _ = prepared
    ledger = issuance.issue_locked()
    ledger.path.rename(ledger.path.with_name("retired-test-ledger"))
    ledger.path.mkdir(mode=0o700)
    ledger.initialize()
    with pytest.raises(issuance.IssuanceBlocked, match="SEAL_MISMATCH"):
        issuance.verify_issued(profile, ledger, retired)


def test_probe_approval_cannot_change(prepared):
    profile, retired, _ = prepared
    ledger = issuance.issue_locked()
    changed = replace(profile, g5_ref="different initial approval")
    with pytest.raises(issuance.IssuanceBlocked, match="BINDING_MISMATCH"):
        issuance.verify_issued(changed, ledger, retired)


def test_first_reservation_requires_issued_approval(prepared):
    profile, retired, _ = prepared
    ledger = issuance.issue_locked()
    ledger.record({"kind": "reserve", "ordinal": 1, "at": AT,
                   "mode": "probe", "approval_ref": "c" * 64})
    with pytest.raises(issuance.IssuanceBlocked, match="PROBE_MISMATCH"):
        issuance.verify_issued(profile, ledger, retired)


def test_supply_requires_completed_probe_and_same_anchor(prepared):
    profile, retired, _ = prepared
    ledger = issuance.issue_locked()
    supply = replace(profile, r20_mode="supply", g6_ref="separate supply approval")
    with pytest.raises(issuance.IssuanceBlocked, match="PROBE_NOT_COMPLETE"):
        issuance.verify_issued(supply, ledger, retired)
    common = {"ordinal": 1, "at": AT, "approval_ref": _digest(asdict(profile))}
    ledger.record({**common, "kind": "reserve", "mode": "probe"})
    ledger.record({**common, "kind": "collect"})
    ledger.record({**common, "kind": "write", "preview_ref": "d" * 64})
    ledger.record({**common, "kind": "finish", "status": "PROBE_COMPLETE",
                   "retry_not_before": None, "handled": []})
    issuance.verify_issued(supply, ledger, retired)
    for changed in (replace(supply, writer_uid=1003),
                    replace(supply, journal_inode=99),
                    replace(supply, r20_budget_id="e" * 64)):
        with pytest.raises(issuance.IssuanceBlocked, match="BINDING_MISMATCH"):
            issuance.verify_issued(changed, ledger, retired)


def test_admin_issue_holds_both_locks(prepared, monkeypatch):
    _, _, _ = prepared
    active = []

    @contextmanager
    def lock(name):
        active.append(name)
        try:
            yield
        finally:
            assert active.pop() == name

    def check():
        assert active == ["scheduler.lock", "control.lock"]
        return "issued"

    monkeypatch.setattr(control, "_require_admin", lambda: None)
    monkeypatch.setattr(control, "_lock", lock)
    monkeypatch.setattr(control, "_prepare_initialize_locked", check)
    monkeypatch.setattr(issuance, "issue_locked", check)
    monkeypatch.setattr(control.legacy, "atomic_json", lambda *a: None)
    assert control.initialize_budget() == "issued"
    assert not active


def test_launcher_checks_issue_before_request(prepared, monkeypatch):
    profile, retired, _ = prepared
    ledger = issuance.issue_locked()
    launcher = control.RoleLauncher(profile, ledger, ({}, 1, 0))
    monkeypatch.setattr(control.gate, "check_authorization", lambda *a, **k: None)
    monkeypatch.setattr(base, "_read_r20_profile", lambda: profile)
    monkeypatch.setattr(control, "_assert_disabled", lambda: None)
    monkeypatch.setattr(transition, "check_transition", lambda _: retired)
    launcher._check_locked()
    (base.CONTROL / issuance.SEAL_NAME).unlink()
    with pytest.raises(FileNotFoundError):
        launcher._check_locked()
    assert ledger.state().reserved_requests == 0


def test_existing_issue_seal_accepts_new_probe_after_empty(prepared):
    profile, retired, path = prepared
    ledger = issuance.issue_locked()
    common = {"ordinal": 1, "at": AT, "approval_ref": _digest(asdict(profile))}
    ledger.record({**common, "kind": "reserve", "mode": "probe"})
    ledger.record({**common, "kind": "collect"})
    state = ledger.record({**common, "kind": "finish", "status": "EMPTY",
                           "retry_not_before": None, "handled": []})
    before = {
        name: (path / name).read_bytes()
        for name in (issuance.ISSUANCE_NAME, issuance.SEAL_NAME,
                     transition.NEXT_APPROVAL_NAME, transition.TRANSITION_NAME)
    }
    old_markers = {file.name: file.read_bytes() for file in ledger.path.iterdir()}
    restored = issuance.open_issued(profile, retired)
    common = {**common, "ordinal": 2, "at": state.not_before}
    restored.record({**common, "kind": "reserve", "mode": "probe"})
    restored.record({**common, "kind": "collect"})
    restored.record({**common, "kind": "write", "preview_ref": "d" * 64})
    restored.record({**common, "kind": "finish", "status": "PROBE_COMPLETE",
                     "retry_not_before": None, "handled": []})
    issuance.verify_issued(profile, restored, retired)
    assert restored.state().probe_complete and restored.state().ordinal == 2
    assert all((path / name).read_bytes() == data for name, data in before.items())
    assert all((ledger.path / name).read_bytes() == data
               for name, data in old_markers.items())
