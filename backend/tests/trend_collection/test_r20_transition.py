"""R20 retirement evidence and local unit checks, no operational changes."""

from copy import deepcopy
from dataclasses import asdict
from datetime import datetime, timedelta, timezone

import pytest

from app.trend_collection.explore_followup_budget import (
    FOLLOWUP_SCOPE,
    issuance,
    reservation,
)
from app.trend_collection.publication_policy import _digest
from app.trend_collection.searchapi_interest_review_v2 import SCOPE
from scripts import r20_supply_transition as transition, run_auto_supply as base

NOW = datetime(2026, 12, 7, 12, tzinfo=timezone.utc)
AT = int(NOW.timestamp())


@pytest.fixture
def evidence():
    common = {
        "enabled": True, "profile_id": base.PROFILE, "policy_version": base.VERSION,
        "environment": "lightsail", "collector_uid": 1001, "writer_uid": 1002,
        "port": 3309, "database": "isolated", "current_user": "trend_auto_writer@local",
        "journal_id": "a" * 32, "journal_device": 1, "journal_inode": 2,
        "approved_by": "isolated admin", "g5_ref": "isolated g5",
        "g6_ref": "isolated g6",
        "valid_until": (NOW + timedelta(days=1)).isoformat(),
    }
    old = {
        **common, "approved_at": (NOW - timedelta(days=2)).isoformat(),
        "sources": [{"source_id": base.EXPLORE_SOURCE_ID, "scope": FOLLOWUP_SCOPE,
                     "rights": base.RIGHTS, "rights_ref": "isolated rights",
                     "evidence_rights_ref": "isolated evidence rights",
                     "game_rights_ref": "isolated game rights"}],
        "followup_budget": {
            "budget_id": "b" * 32, "start_ordinal": 4, "max_ordinal": 6,
            "requests_per_cycle": 6, "wsl_not_before": AT - 48 * 3600,
            "wsl_terminal_ref": "isolated WSL retirement record",
        },
    }
    historical = base.parse_profile(old, NOW, explore=True)
    current = base.parse_profile({
        **common, "approved_at": (NOW - timedelta(minutes=30)).isoformat(),
        "sources": [{"source_id": base.INTEREST_SOURCE_ID, "scope": SCOPE,
                     "rights": base.RIGHTS, "rights_ref": "isolated rights"}],
        "r20_budget_id": "c" * 64, "r20_mode": "probe",
    }, NOW, r20=True)
    digest = _digest(asdict(historical))
    previous = {"pending": False, "not_before": AT - 3600, "rate_failures": 0}
    state = {
        "version": 2, "journal_id": historical.journal_id,
        "target": historical.target, "budget_id": historical.followup_budget.budget_id,
        "approval_digest": digest, "ordinal": 5, "next_group": 1, "pending": False,
        "not_before": AT - 60, "last_clock": AT - 12 * 3600 - 60,
        "rate_failures": 1,
        "outcomes": [{"root": "IT_DIGITAL", "status": "RATE", "inserted": 0,
                      "refreshed": 0, "skipped": 0}],
    }
    record = {
        "version": 1, "previous_approval": {**old, "enabled": False},
        "legacy_state_ref": _digest(previous), "explore_state_ref": _digest(state),
        "retired_at": AT - 3600, "retirement_ref": "isolated retirement record",
        "wsl_terminal_ref": old["followup_budget"]["wsl_terminal_ref"],
        "supplier_not_before": transition.SUPPLIER_COOLDOWN_FLOOR,
        "budget_id": current.r20_budget_id,
    }
    return dict(record=record, profile=current, previous=previous, state=state,
                issuance=issuance(historical, digest),
                reservations={5: reservation(historical, digest, 5)}, now=NOW)


def test_retirement_preserves_slot_six(evidence):
    before = deepcopy(evidence)
    result = transition.validate_retirement(**evidence)
    assert result.ordinal == 5
    assert result.reserved_requests == result.unspent_requests == 6
    assert result.not_before == AT - 60
    assert evidence == before


@pytest.mark.parametrize("field", ["legacy", "explore", "approval", "wsl",
                                  "budget", "reservation", "state_ref", "time"])
def test_retirement_mismatch_blocks(evidence, field):
    record = evidence["record"]
    if field == "legacy":
        evidence["previous"]["pending"] = True
        record["legacy_state_ref"] = _digest(evidence["previous"])
    elif field == "explore":
        evidence["state"]["pending"] = True
    elif field == "approval":
        record["previous_approval"]["enabled"] = True
    elif field == "wsl":
        record["wsl_terminal_ref"] = "different retirement"
    elif field == "budget":
        record["budget_id"] = "e" * 64
    elif field == "reservation":
        evidence["reservations"][6] = evidence["reservations"][5]
    elif field == "state_ref":
        record["explore_state_ref"] = "e" * 64
    elif field == "time":
        record["supplier_not_before"] = 0
    with pytest.raises(RuntimeError):
        transition.validate_retirement(**evidence)


def test_cooldown_extension_blocks_even_if_state_matches(evidence):
    previous = evidence["previous"]
    previous["not_before"] = AT + 60
    evidence["record"]["legacy_state_ref"] = _digest(previous)
    with pytest.raises(transition.TransitionBlocked, match="PREDECESSOR_COOLDOWN"):
        transition.validate_retirement(**evidence)


@pytest.mark.parametrize("active", ["timer", "service", "pid", None])
def test_actual_unit_state_contract(monkeypatch, active):
    def props(unit, keys):
        if unit.endswith(".timer"):
            return {"LoadState": "loaded", "ActiveState": (
                "active" if active == "timer" else "inactive"),
                "UnitFileState": "disabled"}
        return {"LoadState": "loaded", "ActiveState": (
            "active" if active == "service" else "failed"),
            "MainPID": "123" if active == "pid" else "0", "ControlPID": "0"}

    monkeypatch.setattr(transition, "_unit_properties", props)
    if active is None:
        transition.check_quiescent_units()
    else:
        with pytest.raises(transition.TransitionBlocked):
            transition.check_quiescent_units()


@pytest.mark.parametrize("changed", [False, True])
def test_before_switch_binds_actual_revoked_approval(monkeypatch, evidence, changed):
    record = evidence["record"]
    active = deepcopy(record["previous_approval"])
    if changed:
        active["enabled"] = True
    files = {
        transition.TRANSITION_NAME: record, "approval.json": active,
        transition.NEXT_APPROVAL_NAME: {"staged": True},
    }
    monkeypatch.setattr(transition, "_read", lambda path: files[path.name])
    monkeypatch.setattr(base, "parse_profile", lambda *a, **k: evidence["profile"])
    calls = []

    def check(profile):
        calls.append(profile)
        return "verified predecessor"

    monkeypatch.setattr(transition, "check_transition", check)
    if changed:
        with pytest.raises(transition.TransitionBlocked):
            transition.check_before_switch()
        assert not calls
    else:
        assert transition.check_before_switch() == "verified predecessor"
        assert calls == [evidence["profile"]]
