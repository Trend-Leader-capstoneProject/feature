"""Explore A/B scheduler tests with synthetic children and durable state spy."""

from copy import deepcopy
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import Mock

import pytest

from scripts import explore_supply_control as control

NOW = 1796032800
PATH = Path("/fixture/explore-state.json")


class Profile:
    journal_id = "a" * 32
    target = "fixture"

    def validate_time(self, now):
        assert isinstance(now, datetime)
        assert now.tzinfo == UTC


def state():
    return control.initial_state(
        Profile(), {"pending": False, "not_before": NOW}, NOW,
    )


def recorder():
    writes = []

    def persist(path, value):
        assert path == PATH
        writes.append(deepcopy(value))

    return writes, persist


def empty(profile, ordinal, root, role, preview=None):
    return 0, {"status": "NO_ELIGIBLE_CANDIDATE"}


def test_alternation_and_twelve_hour_cooldown():
    writes, persist = recorder()
    invoke = Mock(side_effect=empty)
    result = control.cycle(
        Profile(), PATH, state(), invoke=invoke, clock=lambda: NOW, persist=persist,
    )
    assert result["status"] == "COMPLETED"
    assert [call.args[2] for call in invoke.call_args_list] == [
        "IT_DIGITAL", "GAME", "ENTERTAINMENT",
    ]
    assert writes[0]["pending"] is True
    assert writes[-1]["next_group"] == 1
    assert writes[-1]["not_before"] == NOW + 12 * 3600
    assert not writes[-1]["pending"]
    final = writes[-1]
    invoke.reset_mock()
    result = control.cycle(
        Profile(), PATH, final, invoke=invoke,
        clock=lambda: NOW + 12 * 3600 - 1, persist=persist,
    )
    assert result["reason"] == "EXPLORE_COOLDOWN"
    invoke.assert_not_called()
    result = control.cycle(
        Profile(), PATH, final, invoke=invoke,
        clock=lambda: NOW + 12 * 3600, persist=persist,
    )
    assert result["status"] == "COMPLETED"
    assert [call.args[2] for call in invoke.call_args_list] == [
        "FOOD", "FASHION", "BEAUTY",
    ]
    assert writes[-1]["ordinal"] == 2
    assert writes[-1]["next_group"] == 0


def test_rate_limit_stops_remaining_roots():
    writes, persist = recorder()
    invoke = Mock(return_value=(2, {
        "status": "HOLD", "reason": "RATE_LIMITED",
        "retry_not_before": NOW + 20 * 3600,
    }))
    result = control.cycle(
        Profile(), PATH, state(), invoke=invoke, clock=lambda: NOW, persist=persist,
    )
    invoke.assert_called_once()
    assert result["reason"] == "RATE_LIMITED"
    assert writes[-1]["not_before"] == NOW + 20 * 3600
    assert writes[-1]["next_group"] == 1
    assert not writes[-1]["pending"]


def test_unknown_writer_blocks_restart_even_other_root():
    writes, persist = recorder()

    def invoke(profile, ordinal, root, role, preview=None):
        if root == "IT_DIGITAL":
            return empty(profile, ordinal, root, role)
        if role == "collect":
            return 0, {"status": "REVIEW", "preview": {
                "root": root, "slot": ordinal, "items": [{}],
            }}
        return 2, {"status": "HOLD", "reason": "COMMIT_UNKNOWN"}

    with pytest.raises(RuntimeError, match="EXPLORE_CHILD_OUTCOME_UNKNOWN"):
        control.cycle(
            Profile(), PATH, state(), invoke=invoke,
            clock=lambda: NOW, persist=persist,
        )
    assert writes[-1]["pending"]
    assert writes[-1]["outcomes"][0]["root"] == "IT_DIGITAL"
    retry = Mock()
    result = control.cycle(
        Profile(), PATH, writes[-1], invoke=retry,
        clock=lambda: NOW + 86400, persist=persist,
    )
    assert result["reason"] == "EXPLORE_INVESTIGATION_REQUIRED"
    retry.assert_not_called()


def test_partial_success_advances_without_replay():
    writes, persist = recorder()

    def invoke(profile, ordinal, root, role, preview=None):
        if role == "collect":
            return 0, {"status": "REVIEW", "preview": {
                "root": root, "slot": ordinal, "items": [{}],
            }}
        if root == "GAME":
            return 2, {"status": "HOLD", "reason": "ROLLED_BACK"}
        return 0, {"status": "COMMITTED", "inserted": 1,
                   "refreshed": 0, "skipped": 0}

    result = control.cycle(
        Profile(), PATH, state(), invoke=invoke, clock=lambda: NOW, persist=persist,
    )
    assert result["status"] == "PARTIAL"
    assert [row["status"] for row in writes[-1]["outcomes"]] == [
        "COMMITTED", "ROLLED_BACK", "COMMITTED",
    ]
    assert writes[-1]["next_group"] == 1
    assert not writes[-1]["pending"]


def test_legacy_pending_and_clock_rollback_block():
    with pytest.raises(RuntimeError, match="LEGACY_INVESTIGATION_REQUIRED"):
        control.initial_state(Profile(), {"pending": True}, NOW)
    invoke = Mock()
    with pytest.raises(RuntimeError, match="EXPLORE_CLOCK_ROLLBACK"):
        control.cycle(Profile(), PATH, state(), invoke=invoke, clock=lambda: NOW - 1)
    invoke.assert_not_called()


@pytest.mark.parametrize("change", [
    {"ordinal": True}, {"journal_id": "other"}, {"next_group": 2},
    {"rate_failures": 3}, {"target": "other"},
])
def test_state_schema_rejects_invalid(change):
    with pytest.raises(RuntimeError, match="EXPLORE_STATE_INVALID"):
        control.validate_state({**state(), **change}, Profile())


@pytest.mark.parametrize("deadline,prior", [(None, 0), (NOW + 60, 2)])
def test_untrusted_rate_deadline_or_third_failure_holds(deadline, prior):
    writes, persist = recorder()
    invoke = Mock(return_value=(2, {
        "status": "HOLD", "reason": "RATE_LIMITED",
        "retry_not_before": deadline,
    }))
    result = control.cycle(
        Profile(), PATH, {**state(), "rate_failures": prior}, invoke=invoke,
        clock=lambda: NOW, persist=persist,
    )
    assert result["reason"] == "RATE_LIMITED"
    assert writes[-1]["pending"]
    assert writes[-1]["next_group"] == 0
    invoke.assert_called_once()


def test_elapsed_valid_rate_deadline_respects_normal_cooldown():
    writes, persist = recorder()
    invoke = Mock(return_value=(2, {
        "status": "HOLD", "reason": "RATE_LIMITED", "retry_not_before": NOW - 1,
    }))
    control.cycle(
        Profile(), PATH, state(), invoke=invoke, clock=lambda: NOW, persist=persist,
    )
    assert not writes[-1]["pending"]
    assert writes[-1]["not_before"] == NOW + 12 * 3600


def test_four_cycle_reservation_survives_restart_and_blocks_fifth():
    writes, persist = recorder()

    def invoke(profile, ordinal, root, role, preview=None):
        assert writes[-1]["ordinal"] == ordinal
        assert writes[-1]["pending"]
        if role == "collect":
            return 0, {"status": "REVIEW", "preview": {
                "root": root, "slot": ordinal, "items": [{}],
            }}
        return 0, {"status": "COMMITTED", "inserted": 1,
                   "refreshed": 0, "skipped": 0}

    child = Mock(side_effect=invoke)
    current = state()
    for ordinal in range(1, 5):
        result = control.cycle(
            Profile(), PATH, current, invoke=child,
            clock=lambda: NOW + (ordinal - 1) * control.INTERVAL,
            persist=persist,
        )
        assert result["status"] == "COMPLETED"
        assert result["reserved_requests"] == ordinal * 6
        assert result["remaining_cycles"] == 4 - ordinal
        current = deepcopy(writes[-1])
    assert child.call_count == 24
    child.reset_mock()
    result = control.cycle(
        Profile(), PATH, current, invoke=child,
        clock=lambda: NOW + 4 * control.INTERVAL, persist=persist,
    )
    assert result == {
        "status": "HOLD", "reason": "EXPLORE_BUDGET_EXHAUSTED",
        "reserved_requests": 24, "remaining_cycles": 0,
    }
    child.assert_not_called()


def test_empty_cycles_still_reserve_budget():
    writes, persist = recorder()
    current = state()
    for index in range(4):
        result = control.cycle(
            Profile(), PATH, current, invoke=empty,
            clock=lambda: NOW + index * control.INTERVAL, persist=persist,
        )
        assert result["reserved_requests"] == (index + 1) * 6
        current = deepcopy(writes[-1])
    assert current["ordinal"] == 4


def test_budget_reservation_failure_precedes_external_requests():
    invoke = Mock()
    persist = Mock(side_effect=OSError("fixture persistence failure"))
    with pytest.raises(OSError):
        control.cycle(
            Profile(), PATH, state(), invoke=invoke,
            clock=lambda: NOW, persist=persist,
        )
    invoke.assert_not_called()


def test_out_of_budget_state_rejected():
    with pytest.raises(RuntimeError, match="EXPLORE_STATE_INVALID"):
        control.validate_state({**state(), "ordinal": 5}, Profile())
