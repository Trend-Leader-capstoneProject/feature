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


def test_empty_allows_only_new_approved_probe(ledger):
    with pytest.raises(BudgetBlocked):
        event(ledger, "reserve", 100, mode="supply")
    with pytest.raises(BudgetBlocked):
        ledger.initialize()
    with pytest.raises(BudgetBlocked):
        event(ledger, "reserve", 99, mode="probe")
    event(ledger, "reserve", 100, mode="probe")
    event(ledger, "collect", 100)
    event(ledger, "finish", 100, status="EMPTY", retry_not_before=None, handled=[])
    before = {p.name: p.read_bytes() for p in ledger.path.iterdir()}
    state = BudgetLedger(ledger.path, ANCHOR).state()
    assert state.phase == "IDLE" and state.next_mode == "probe"
    assert state.ordinal == 1 and state.reserved_requests == 2
    assert {p.name: p.read_bytes() for p in ledger.path.iterdir()} == before
    with pytest.raises(BudgetBlocked):
        event(ledger, "reserve", 100 + INTERVAL, mode="supply")
    with pytest.raises(BudgetBlocked):
        event(ledger, "reserve", state.not_before - 1, mode="probe")
    with pytest.raises(BudgetBlocked, match="PROBE_MISMATCH"):
        event(ledger, "reserve", state.not_before, mode="probe",
              approval_ref="e" * 64)
    state = cycle(ledger, state.not_before, "probe")
    assert state.ordinal == 2 and state.reserved_requests == 4
    assert state.probe_complete and state.next_mode == "supply"
    assert all((ledger.path / name).read_bytes() == data
               for name, data in before.items())
    with pytest.raises(BudgetBlocked):
        event(ledger, "reserve", state.not_before, mode="probe")
    for i in range(4):
        state = cycle(ledger, state.not_before, "supply", [f"{i:064x}"])
    assert state.ordinal == 6 and state.reserved_requests == 12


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


@pytest.mark.parametrize("status", ["EMPTY", "RATE_LIMITED", "NO_MATCH", "HOLD"])
def test_probe_finish_preserves_reservation_and_deadline(ledger, status):
    event(ledger, "reserve", 100, mode="probe")
    event(ledger, "collect", 100)
    if status in {"NO_MATCH", "HOLD"}:
        event(ledger, "write", 100, preview_ref="d" * 64)
    deadline = 100 + 2 * INTERVAL if status == "RATE_LIMITED" else None
    state = event(ledger, "finish", 100, status=status,
                  retry_not_before=deadline, handled=[])
    assert state.reserved_requests == 2 and not state.probe_complete
    assert state.phase == ("HOLD" if status == "HOLD" else "IDLE")
    assert state.not_before == (deadline or 100 + INTERVAL)
    if status == "HOLD":
        with pytest.raises(BudgetBlocked):
            event(ledger, "reserve", state.not_before, mode="probe")


def test_six_empty_cycles_exhaust_same_budget(ledger):
    for ordinal in range(1, 7):
        at = ledger.state().not_before
        event(ledger, "reserve", at, mode="probe")
        event(ledger, "collect", at)
        state = event(ledger, "finish", at, status="EMPTY",
                      retry_not_before=None, handled=[])
        assert state.ordinal == ordinal and state.reserved_requests == ordinal * 2
    with pytest.raises(BudgetBlocked):
        event(ledger, "reserve", state.not_before, mode="probe")
