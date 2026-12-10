"""Follow-up contract tests: no provider, operational DB, or real approval."""

from contextlib import contextmanager
from copy import deepcopy
from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from unittest.mock import Mock

import pytest

from app.trend_collection.explore_followup_budget import (
    FOLLOWUP_SCOPE,
    ISSUANCE_NAME,
    WSL_COOLDOWN_FLOOR,
    bounds,
    issuance,
    reservation_name,
    validate_issuance,
)
from app.trend_collection.publication_policy import _digest
from app.trend_collection.searchapi_explore_snapshot import field_batch_id
from app.trend_collection.supply_adapter import SupplyBlocked
from scripts import (
    explore_supply_control as control,
    run_auto_supply as base,
    run_explore_supply as runner,
)

NOW = datetime.fromtimestamp(WSL_COOLDOWN_FLOOR, UTC)
STAMP = int(NOW.timestamp())


def raw():
    return {
        "enabled": True, "profile_id": base.PROFILE,
        "policy_version": base.VERSION,
        "sources": [{
            "source_id": base.EXPLORE_SOURCE_ID, "scope": FOLLOWUP_SCOPE,
            "rights": dict(base.RIGHTS), "rights_ref": "fixture-search",
            "evidence_rights_ref": "fixture-wiki", "game_rights_ref": "fixture-game",
        }],
        "environment": "lightsail", "collector_uid": 101, "writer_uid": 102,
        "port": 3306, "database": "trend_leader",
        "current_user": "trend_auto_writer@host",
        "journal_id": "a" * 32, "journal_device": 1, "journal_inode": 2,
        "approved_at": (NOW - timedelta(hours=1)).isoformat(),
        "valid_until": (NOW + timedelta(days=2)).isoformat(),
        "approved_by": "fixture-operator", "g5_ref": "fixture-g5",
        "g6_ref": "fixture-g6",
        "followup_budget": {
            "budget_id": "b" * 32, "start_ordinal": 4, "max_ordinal": 6,
            "requests_per_cycle": 6, "wsl_not_before": STAMP,
            "wsl_terminal_ref": "fixture-terminal-4-24",
        },
    }


def profile():
    return base.parse_profile(raw(), NOW, explore=True)


def previous():
    return {"pending": False, "not_before": STAMP, "rate_failures": 0}


def state():
    return control.followup_state(profile(), previous(), STAMP)


def test_old_profile_schema_and_scope_remain_exact():
    old = raw()
    del old["followup_budget"]
    old["environment"] = "local"
    old["sources"][0]["scope"] = base.EXPLORE_SCOPE
    parsed = base.parse_profile(old, NOW, explore=True)
    assert type(parsed) is base.ApprovedProfile
    assert "followup_budget" not in asdict(parsed)
    assert bounds(parsed) == (0, 4)
    with pytest.raises(SupplyBlocked):
        base.parse_profile(raw(), NOW)
    old["sources"][0]["scope"] = FOLLOWUP_SCOPE
    with pytest.raises(SupplyBlocked):
        base.parse_profile(old, NOW, explore=True)
    old = raw()
    old["sources"][0]["scope"] = base.EXPLORE_SCOPE
    with pytest.raises(SupplyBlocked):
        base.parse_profile(old, NOW, explore=True)


@pytest.mark.parametrize("change", [
    {"start_ordinal": 0}, {"max_ordinal": 7}, {"max_ordinal": True},
    {"requests_per_cycle": 7}, {"budget_id": "invalid"},
    {"wsl_not_before": STAMP - 1}, {"wsl_terminal_ref": "TODO"},
    {"extra": 1},
])
def test_budget_exact_fixed_contract(change):
    value = raw()
    value["followup_budget"].update(change)
    with pytest.raises(SupplyBlocked):
        base.parse_profile(value, NOW, explore=True)


@pytest.mark.parametrize("change", [
    {"environment": "local"},
    {"valid_until": "2026-12-16T00:00:00+00:00"},
    {"valid_until": NOW.isoformat()},
])
def test_target_and_expiration(change):
    with pytest.raises(SupplyBlocked):
        base.parse_profile({**raw(), **change}, NOW, explore=True)


def slot(ordinal=5, root="IT_DIGITAL", role="collect"):
    return {
        "ordinal": ordinal, "root": root, "role": role,
        "issued_at": NOW.isoformat(),
        "expires_at": (NOW + timedelta(minutes=10)).isoformat(),
        "approval_digest": _digest(asdict(profile())), "launcher_pid": 1234,
    }


@pytest.mark.parametrize("ordinal,root,allowed", [
    (4, "IT_DIGITAL", False), (5, "IT_DIGITAL", True),
    (5, "FOOD", False), (6, "FOOD", True), (6, "GAME", False),
    (7, "IT_DIGITAL", False), (True, "IT_DIGITAL", False),
])
def test_slot_bounds_and_group(ordinal, root, allowed):
    value = slot(ordinal, root)
    if allowed:
        assert runner.parse_slot(value, profile(), "collect", NOW).ordinal == ordinal
    else:
        with pytest.raises(SupplyBlocked):
            runner.parse_slot(value, profile(), "collect", NOW)


@pytest.mark.parametrize("change", [
    {"budget_id": "c" * 32}, {"approval_digest": "0" * 64},
    {"journal_id": "c" * 32}, {"target": "local"}, {"ordinal": 3},
    {"ordinal": 7}, {"next_group": 1}, {"pending": True},
    {"not_before": STAMP - 1}, {"version": 1},
])
def test_state_binding_and_baseline(change):
    with pytest.raises(RuntimeError):
        control.validate_state({**state(), **change}, profile())


def test_two_cycles_reserve_before_each_call_and_exhaust(tmp_path):
    writes = []

    def persist(path, value):
        writes.append(deepcopy(value))

    def invoke(p, ordinal, root, role, preview=None):
        assert writes[-1]["ordinal"] == ordinal
        assert writes[-1]["pending"]
        if role == "collect":
            return 0, {"status": "REVIEW", "preview": {
                "root": root, "slot": ordinal, "items": [{}],
            }}
        return 0, {"status": "COMMITTED", "inserted": 1,
                   "refreshed": 0, "skipped": 0}

    child = Mock(side_effect=invoke)
    path = tmp_path / "state"
    first = control.cycle(
        profile(), path, state(), invoke=child, persist=persist, clock=lambda: STAMP,
    )
    assert first["reserved_requests"] == 30
    assert first["remaining_cycles"] == 1
    assert child.call_count == 6
    current = writes[-1]
    child.reset_mock()
    early = control.cycle(
        profile(), path, current, invoke=child, persist=persist,
        clock=lambda: STAMP + control.INTERVAL - 1,
    )
    assert early["reason"] == "EXPLORE_COOLDOWN"
    child.assert_not_called()
    second = control.cycle(
        profile(), path, current, invoke=child, persist=persist,
        clock=lambda: STAMP + control.INTERVAL,
    )
    assert second["reserved_requests"] == 36
    assert second["remaining_cycles"] == 0
    assert child.call_count == 6
    assert {call.args[2] for call in child.call_args_list} == {
        "FOOD", "FASHION", "BEAUTY",
    }
    child.reset_mock()
    final = control.cycle(
        profile(), path, writes[-1], invoke=child, persist=persist,
        clock=lambda: STAMP + 2 * control.INTERVAL,
    )
    assert final["reason"] == "EXPLORE_BUDGET_EXHAUSTED"
    child.assert_not_called()


def test_empty_rate_unknown_and_failed_persistence_never_refund(tmp_path):
    writes = []
    path = tmp_path / "state"

    def persist(path, value):
        writes.append(deepcopy(value))

    child = Mock(return_value=(0, {"status": "NO_ELIGIBLE_CANDIDATE"}))
    result = control.cycle(
        profile(), path, state(), invoke=child, persist=persist, clock=lambda: STAMP,
    )
    assert result["reserved_requests"] == 30
    assert child.call_count == 3
    child = Mock(return_value=(2, {
        "status": "HOLD", "reason": "RATE_LIMITED",
        "retry_not_before": STAMP + 20 * 3600,
    }))
    result = control.cycle(
        profile(), path, state(), invoke=child, persist=persist, clock=lambda: STAMP,
    )
    assert result["reserved_requests"] == 30
    assert writes[-1]["not_before"] == STAMP + 20 * 3600
    child.assert_called_once()
    child = Mock(return_value=(2, {"status": "HOLD", "reason": "COMMIT_UNKNOWN"}))
    with pytest.raises(RuntimeError, match="EXPLORE_CHILD_OUTCOME_UNKNOWN"):
        control.cycle(
            profile(), path, state(), invoke=child, persist=persist,
            clock=lambda: STAMP,
        )
    assert writes[-1]["ordinal"] == 5 and writes[-1]["pending"]
    child.reset_mock()
    result = control.cycle(
        profile(), path, writes[-1], invoke=child, persist=persist,
        clock=lambda: STAMP + control.INTERVAL,
    )
    assert result["reason"] == "EXPLORE_INVESTIGATION_REQUIRED"
    child.assert_not_called()
    with pytest.raises(OSError):
        control.cycle(
            profile(), path, state(), invoke=child,
            persist=Mock(side_effect=OSError), clock=lambda: STAMP,
        )
    child.assert_not_called()


def test_issuance_one_time_and_missing_state_holds(tmp_path, monkeypatch):
    monkeypatch.setattr(base, "CONTROL", tmp_path)
    monkeypatch.setattr(
        control, "_read_record", lambda path: base._json(path.read_bytes()),
    )
    monkeypatch.setattr(control, "_check_journal", Mock())
    path = tmp_path / control.STATE_NAME
    control._initialize_followup(profile(), path, previous(), STAMP)
    marker = tmp_path / ISSUANCE_NAME
    original = marker.read_bytes()
    control._verify_issuance(profile())
    assert control._read_record(path)["ordinal"] == 4
    path.unlink()
    with pytest.raises(RuntimeError, match="EXPLORE_FOLLOWUP_INITIALIZE_BLOCKED"):
        control._initialize_followup(profile(), path, previous(), STAMP)
    assert marker.read_bytes() == original
    assert not path.exists()


def test_issuance_digest_and_anchor_mismatch():
    p = profile()
    digest = _digest(asdict(p))
    value = issuance(p, digest)
    validate_issuance(value, p, digest)
    for change in (
        {"journal_inode": 3}, {"approval_digest": "0" * 64},
        {"budget_id": "c" * 32}, {"version": True},
    ):
        with pytest.raises(SupplyBlocked):
            validate_issuance({**value, **change}, p, digest)


def test_followup_inherits_later_cooldown_and_initial_path_blocked():
    later = {**previous(), "not_before": STAMP + 3600}
    assert control.followup_state(profile(), later, STAMP)["not_before"] == (
        STAMP + 3600
    )
    with pytest.raises(RuntimeError):
        control.initial_state(profile(), previous(), STAMP)
    with pytest.raises(RuntimeError):
        control.followup_state(profile(), {**previous(), "pending": True}, STAMP)


def setup_local(tmp_path, monkeypatch):
    monkeypatch.setattr(base, "CONTROL", tmp_path)
    monkeypatch.setattr(
        control, "_read_record", lambda path: base._json(path.read_bytes()),
    )
    monkeypatch.setattr(control, "_check_journal", Mock())
    path = tmp_path / control.STATE_NAME
    control._initialize_followup(profile(), path, previous(), STAMP)
    return path


def test_durable_reservation_detects_state_rollback_even_when_empty(
    tmp_path, monkeypatch,
):
    path = setup_local(tmp_path, monkeypatch)
    original = path.read_bytes()

    def persist(path, value):
        control._followup_persist(profile(), path, value)

    def invoke(p, ordinal, root, role, preview=None):
        assert (tmp_path / reservation_name(ordinal)).is_file()
        assert control._read_record(path)["pending"]
        return 0, {"status": "NO_ELIGIBLE_CANDIDATE"}

    control.cycle(
        profile(), path, state(), invoke=invoke, persist=persist,
        clock=lambda: STAMP,
    )
    assert control._read_record(path)["ordinal"] == 5
    # Simulate restoration of a valid but older state file.
    path.write_bytes(original)
    with pytest.raises(RuntimeError, match="EXPLORE_FOLLOWUP_RESERVATION_AHEAD"):
        control._verify_reservations(profile(), 4)
    child = Mock()
    with pytest.raises(RuntimeError, match="EXPLORE_FOLLOWUP_RESERVATION_AHEAD"):
        control.cycle(
            profile(), path, state(), invoke=child, persist=persist,
            clock=lambda: STAMP,
        )
    child.assert_not_called()


def test_reservation_survives_failed_state_replace(tmp_path, monkeypatch):
    path = setup_local(tmp_path, monkeypatch)
    monkeypatch.setattr(control.legacy, "atomic_json", Mock(side_effect=OSError))
    child = Mock()
    with pytest.raises(OSError):
        control.cycle(
            profile(), path, state(), invoke=child, clock=lambda: STAMP,
            persist=lambda p, v: control._followup_persist(profile(), p, v),
        )
    assert (tmp_path / reservation_name(5)).is_file()
    assert control._read_record(path)["ordinal"] == 4
    child.assert_not_called()


def test_journal_collision_and_unresolved_are_checked(monkeypatch):
    conn = Mock()
    journal = Mock()

    @contextmanager
    def locked():
        yield conn

    journal._locked = locked
    monkeypatch.setattr(base, "OperationalJournal", lambda p: journal)
    conn.execute.return_value.fetchone.return_value = (1,)
    with pytest.raises(RuntimeError, match="EXPLORE_FOLLOWUP_JOURNAL_UNRESOLVED"):
        control._check_journal(profile(), 4, initializing=True)
    conn.reset_mock()
    conn.execute.return_value.fetchone.side_effect = [None, (1,)]
    with pytest.raises(RuntimeError, match="EXPLORE_FOLLOWUP_JOURNAL_COLLISION"):
        control._check_journal(profile(), 4, initializing=True)
    ids = conn.execute.call_args.args[1]
    assert field_batch_id("IT_DIGITAL", 1) in ids
    assert field_batch_id("FOOD", 6) in ids
    # Old profiles did not enforce group parity at slot parsing.
    assert field_batch_id("FOOD", 5) in ids
    assert field_batch_id("GAME", 6) in ids
    assert len(ids) == 36


def test_issue_requires_reserved_current_state_and_disabled_slot(
    tmp_path, monkeypatch,
):
    path = setup_local(tmp_path, monkeypatch)

    @contextmanager
    def lock():
        yield

    monkeypatch.setattr(control, "_control_lock", lock)
    monkeypatch.setattr(base, "_read_explore_profile", profile)
    monkeypatch.setattr(base, "now_utc", lambda: NOW)
    with pytest.raises(RuntimeError, match="EXPLORE_FOLLOWUP_SLOT_NOT_RESERVED"):
        control._issue(profile(), 5, "IT_DIGITAL", "collect")
    reserved = {**state(), "ordinal": 5, "pending": True}
    control._followup_persist(profile(), path, reserved)
    control._issue(profile(), 5, "IT_DIGITAL", "collect")
    with pytest.raises(RuntimeError, match="EXPLORE_FOLLOWUP_SLOT_NOT_RESERVED"):
        control._issue(profile(), 5, "IT_DIGITAL", "collect")


def test_old_profile_cannot_run_after_followup_marker(tmp_path, monkeypatch):
    setup_local(tmp_path, monkeypatch)
    value = raw()
    del value["followup_budget"]
    value["sources"][0]["scope"] = base.EXPLORE_SCOPE
    old = base.parse_profile(value, NOW, explore=True)
    with pytest.raises(RuntimeError, match="EXPLORE_FOLLOWUP_ALREADY_ISSUED"):
        control._verify_issuance(old)


@pytest.mark.parametrize("seconds,allowed", [(269, False), (270, True)])
def test_followup_window_matches_slot_lifetime_before_reservation(
    tmp_path, seconds, allowed,
):
    value = raw()
    value["valid_until"] = (NOW + timedelta(seconds=seconds)).isoformat()
    p = base.parse_profile(value, NOW, explore=True)
    current = control.followup_state(p, previous(), STAMP)
    persist = Mock()
    child = Mock(return_value=(0, {"status": "NO_ELIGIBLE_CANDIDATE"}))
    result = control.cycle(
        p, tmp_path / "state", current, invoke=child,
        persist=persist, clock=lambda: STAMP,
    )
    if allowed:
        assert result["status"] == "COMPLETED"
        assert child.call_count == 3
        persist.assert_called()
    else:
        assert result["reason"] == "EXPLORE_APPROVAL_TOO_SHORT"
        persist.assert_not_called()
        child.assert_not_called()


def test_followup_initialize_rejects_insufficient_window_before_issuance(
    tmp_path, monkeypatch,
):
    value = raw()
    value["valid_until"] = (NOW + timedelta(seconds=269)).isoformat()
    p = base.parse_profile(value, NOW, explore=True)
    monkeypatch.setattr(base, "CONTROL", tmp_path)
    journal = Mock()
    monkeypatch.setattr(control, "_check_journal", journal)
    with pytest.raises(RuntimeError, match="EXPLORE_FOLLOWUP_WINDOW_TOO_SHORT"):
        control._initialize_followup(
            p, tmp_path / control.STATE_NAME, previous(), STAMP,
        )
    journal.assert_not_called()
    assert not list(tmp_path.iterdir())
