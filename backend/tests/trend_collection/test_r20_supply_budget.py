"""Durable reservations in isolated directories, no external requests."""

from pathlib import Path

import pytest

from app.trend_collection.r20_supply_budget import (
    INTERVAL,
    BudgetAnchor,
    BudgetBlocked,
    BudgetLedger,
)

ANCHOR = BudgetAnchor("a" * 64, "isolated", "b" * 32, 100)
APPROVAL = "c" * 64


@pytest.fixture
def ledger(tmp_path: Path):
    path = tmp_path / "ledger"
    path.mkdir(mode=0o700)
    result = BudgetLedger(path, ANCHOR)
    result.initialize()
    return result


def event(ledger, kind, at, **fields):
    state = ledger.state()
    return ledger.record({
        "kind": kind, "at": at, "approval_ref": APPROVAL,
        "ordinal": state.ordinal + int(kind == "reserve"), **fields,
    })


def cycle(ledger, at, mode, handled=()):
    event(ledger, "reserve", at, mode=mode)
    event(ledger, "collect", at)
    event(ledger, "write", at, preview_ref="d" * 64)
    return event(ledger, "finish", at,
                 status="PROBE_COMPLETE" if mode == "probe" else "COMPLETED",
                 retry_not_before=None, handled=list(handled))


def test_exact_budget_and_no_refund(ledger):
    state = cycle(ledger, 100, "probe")
    assert state.reserved_requests == 2
    for i in range(5):
        state = cycle(ledger, state.not_before, "supply", [f"{i:064x}"])
    assert state.ordinal == 6 and state.reserved_requests == 12
    assert len(state.handled) == 5
    with pytest.raises(BudgetBlocked):
        event(ledger, "reserve", state.not_before, mode="supply")
    assert len(list(ledger.path.iterdir())) == 25


def test_reserve_persists_before_roles_and_restart_blocks(ledger):
    event(ledger, "reserve", 100, mode="probe")
    restored = BudgetLedger(ledger.path, ANCHOR)
    assert restored.state().reserved_requests == 2
    with pytest.raises(BudgetBlocked):
        event(restored, "reserve", 100, mode="probe")
    with pytest.raises(BudgetBlocked, match="PENDING_RESTART_BLOCKED"):
        event(restored, "collect", 100)
    event(ledger, "collect", 100)
    with pytest.raises(BudgetBlocked):
        event(ledger, "collect", 100)
    event(ledger, "write", 100, preview_ref="d" * 64)
    with pytest.raises(BudgetBlocked):
        event(ledger, "write", 100, preview_ref="d" * 64)


def test_probe_cannot_be_reissued_or_supply_started_first(ledger):
    with pytest.raises(BudgetBlocked):
        event(ledger, "reserve", 100, mode="supply")
    with pytest.raises(BudgetBlocked):
        ledger.initialize()
    with pytest.raises(BudgetBlocked):
        event(ledger, "reserve", 99, mode="probe")
    event(ledger, "reserve", 100, mode="probe")
    event(ledger, "collect", 100)
    event(ledger, "finish", 100, status="EMPTY", retry_not_before=None, handled=[])
    assert ledger.state().phase == "HOLD"
    with pytest.raises(BudgetBlocked):
        event(ledger, "reserve", 100 + INTERVAL, mode="supply")


def test_cooldown_and_rate_limit(ledger):
    state = cycle(ledger, 100, "probe")
    with pytest.raises(BudgetBlocked):
        event(ledger, "reserve", state.not_before - 1, mode="supply")
    at = state.not_before
    event(ledger, "reserve", at, mode="supply")
    event(ledger, "collect", at)
    state = event(ledger, "finish", at, status="RATE_LIMITED",
                  retry_not_before=at + 2 * INTERVAL, handled=[])
    assert state.not_before == at + 2 * INTERVAL
    assert state.reserved_requests == 4


def test_global_hold_retains_partial_success(ledger):
    state = cycle(ledger, 100, "probe")
    at = state.not_before
    event(ledger, "reserve", at, mode="supply")
    event(ledger, "collect", at)
    event(ledger, "write", at, preview_ref="d" * 64)
    state = event(ledger, "finish", at, status="HOLD",
                  retry_not_before=None, handled=["e" * 64])
    assert state.phase == "HOLD" and state.handled == ("e" * 64,)
    assert state.reserved_requests == 4
    with pytest.raises(BudgetBlocked):
        event(ledger, "reserve", state.not_before, mode="supply")


def test_approval_and_role_mismatch(ledger):
    event(ledger, "reserve", 100, mode="probe")
    with pytest.raises(BudgetBlocked):
        event(ledger, "write", 100, preview_ref="d" * 64)
    with pytest.raises(BudgetBlocked):
        event(ledger, "collect", 100, approval_ref="e" * 64)
    with pytest.raises(BudgetBlocked):
        event(ledger, "collect", 99)
    assert ledger.state().phase == "RESERVED"


@pytest.mark.parametrize("damage", ["gap", "partial", "foreign", "unsafe"])
def test_corrupt_marker_holds(ledger, damage):
    event(ledger, "reserve", 100, mode="probe")
    marker = ledger.path / "01.json"
    if damage == "gap":
        marker.rename(ledger.path / "02.json")
    elif damage == "partial":
        marker.write_text("{")
    elif damage == "foreign":
        (ledger.path / "unknown").write_text("{}")
    else:
        marker.chmod(0o644)
    with pytest.raises(BudgetBlocked):
        ledger.state()


def test_anchor_mismatch(ledger):
    different = BudgetAnchor("f" * 64, "isolated", "b" * 32, 100)
    with pytest.raises(BudgetBlocked):
        BudgetLedger(ledger.path, different).state()
