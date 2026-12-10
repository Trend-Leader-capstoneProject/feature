"""Reservation + Collector/Writer orchestration with synthetic role processes."""

from datetime import datetime, timedelta, timezone

import pytest

from app.trend_collection.r20_supply_budget import (
    BudgetAnchor,
    BudgetBlocked,
    BudgetLedger,
)
from app.trend_collection.r20_supply_cycle import (
    CycleBlocked,
    RateHold,
    apply_verified,
    run_cycle,
)
from app.trend_collection.searchapi_interest_batch_v2 import collect_batch, verify_batch

ANCHOR = BudgetAnchor("a" * 64, "isolated", "b" * 32, 100)
APPROVAL = "c" * 64
NOW = datetime(2026, 12, 6, 12, tzinfo=timezone.utc)


def row(query, category="beauty_and_fashion"):
    return {"query": query, "categories": [category], "is_active": True,
            "start_date": NOW.isoformat()}


class Client:
    def __init__(self, rows):
        self.rows = rows

    def trending_now(self):
        return {"search_parameters": {"engine": "google_trends_trending_now",
                                      "geo": "KR", "time": "past_24_hours"},
                "trends": list(self.rows)}


def collect(*rows, **options):
    return collect_batch(Client(rows), {}, clock=lambda: NOW, **options)


def verify(preview, *rows, **options):
    return verify_batch(Client(rows), preview, {}, clock=lambda: NOW, **options)


def cycle(ledger, at, mode):
    preview = collect(row("가온 운동화")).preview
    key = preview["candidates"][0]["case_key"]
    return run_cycle(
        ledger, mode=mode, approval_ref=APPROVAL, clock=lambda: at,
        check_current=lambda: None, invoke_collect=lambda *_: preview,
        invoke_write=lambda *_: ((key, "VERIFIED_REVIEW"),),
    )


@pytest.fixture
def ledger(tmp_path):
    path = tmp_path / "ledger"
    path.mkdir(mode=0o700)
    result = BudgetLedger(path, ANCHOR)
    result.initialize()
    return result


def run(ledger, collect_role, write_role, mode="probe", check=lambda: None):
    now = max(100, ledger.state().not_before)
    return run_cycle(ledger, mode=mode, approval_ref=APPROVAL,
                     clock=lambda: now, check_current=check,
                     invoke_collect=collect_role, invoke_write=write_role)


def test_roles_claimed_before_invocation(ledger):
    preview = collect(row("가온 운동화")).preview
    key = preview["candidates"][0]["case_key"]
    calls = []

    def collector(ordinal, mode, handled):
        assert ledger.state().phase == "COLLECT"
        assert ledger.state().reserved_requests == 2
        assert (ordinal, mode, handled) == (1, "probe", frozenset())
        calls.append("collect")
        return preview

    def writer(ordinal, mode, claim):
        assert ledger.state().phase == "WRITE"
        assert (ordinal, mode, claim) == (1, "probe", preview)
        calls.append("write")
        return ((key, "VERIFIED_REVIEW"),)

    result = run(ledger, collector, writer)
    assert calls == ["collect", "write"]
    assert result.state.probe_complete
    assert result.state.handled == ()


def test_empty_and_rate_reserve_without_writer(ledger):
    def forbidden(*args):
        pytest.fail("writer must not run")

    result = run(ledger, lambda *_: None, forbidden)
    assert result.state.reserved_requests == 2 and result.state.phase == "IDLE"
    assert result.status == "EMPTY" and not result.state.probe_complete
    next_result = run(ledger, lambda *_: None, forbidden)
    assert next_result.state.ordinal == 2 and next_result.state.reserved_requests == 4


def test_probe_no_confirmation_is_confirmed_no_match(ledger):
    preview = collect(row("가온 운동화")).preview
    key = preview["candidates"][0]["case_key"]
    result = run(ledger, lambda *_: preview,
                 lambda *_: ((key, "NOT_CONFIRMED"),))
    assert result.status == "NO_MATCH" and result.state.phase == "IDLE"
    assert not result.state.probe_complete


def test_rate_limit_keeps_deadline(ledger):
    result = run(ledger, lambda *_: RateHold(90000), lambda *_: None)
    assert result.state.phase == "IDLE" and result.state.not_before == 90000


def test_partial_write_stops_and_retains_handled(ledger):
    cycle(ledger, 100, "probe")
    rows = (row("가온 운동화"), row("가온 초콜릿", "food_and_drink"))
    preview = collect(*rows).preview
    keys = tuple(item["case_key"] for item in preview["candidates"])
    result = run(ledger, lambda *_: preview,
                 lambda *_: ((keys[0], "COMMITTED"), (keys[1], "HOLD")),
                 "supply")
    assert result.state.phase == "HOLD" and result.state.handled == (keys[0],)


def test_success_keys_pass_to_next_collector(ledger):
    cycle(ledger, 100, "probe")
    preview = collect(row("가온 운동화")).preview
    key = preview["candidates"][0]["case_key"]
    run(ledger, lambda *_: preview,
        lambda *_: ((key, "SKIP_EXISTING_RELEASE"),), "supply")

    def collector(ordinal, mode, handled):
        assert handled == frozenset({key})
        return None

    assert run(ledger, collector, lambda *_: None, "supply").state.ordinal == 3


def test_unexpected_role_failure_leaves_pending(ledger):
    def broken(*args):
        raise RuntimeError("unexpected")

    with pytest.raises(RuntimeError):
        run(ledger, broken, lambda *_: None)
    assert ledger.state().phase == "COLLECT"
    with pytest.raises(BudgetBlocked):
        run(ledger, broken, broken)


@pytest.mark.parametrize("status", ["COMMITTED", "SKIP_EXISTING_RELEASE"])
def test_probe_rejects_publication_result(ledger, status):
    preview = collect(row("가온 운동화")).preview
    key = preview["candidates"][0]["case_key"]
    with pytest.raises(CycleBlocked):
        run(ledger, lambda *_: preview, lambda *_: ((key, status),))
    assert ledger.state().phase == "WRITE"


def test_writer_stops_at_failed_transaction_and_never_writes_probe():
    rows = (row("가온 운동화"), row("가온 초콜릿", "food_and_drink"),
            row("가온 SSD", "technology"))
    verified = verify(collect(*rows).preview, *rows)
    calls = []

    def write_one(item, preview_at, observed):
        assert preview_at == observed == NOW.isoformat()
        calls.append(item.case_key)
        return "COMMITTED" if len(calls) == 1 else "HOLD"

    outcomes = apply_verified(verified, mode="probe", check_current=lambda: None,
                              write_one=write_one, clock=lambda: NOW)
    assert not calls and len(outcomes) == 3
    outcomes = apply_verified(verified, mode="supply", check_current=lambda: None,
                              write_one=write_one, clock=lambda: NOW)
    assert [status for _, status in outcomes] == ["COMMITTED", "HOLD"]
    assert len(calls) == 2


def test_k2_result_cannot_write():
    item = row("가온 운동화")
    verified = verify(collect(item, keyword_trial=True).preview,
                      item, keyword_trial=True)
    with pytest.raises(CycleBlocked, match="TRIAL_PUBLICATION_BLOCKED"):
        apply_verified(verified, mode="supply", check_current=lambda: None,
                       write_one=lambda *_: pytest.fail("write forbidden"),
                       clock=lambda: NOW)


def test_original_preview_expiry_stops_later_candidate():
    rows = (row("가온 운동화"), row("가온 초콜릿", "food_and_drink"))
    verified = verify(collect(*rows).preview, *rows)
    calls = []
    times = iter([NOW, NOW + timedelta(minutes=10, seconds=1)])

    def write_one(item, preview_at, observed):
        calls.append(item.case_key)
        return "COMMITTED"

    result = apply_verified(verified, mode="supply", check_current=lambda: None,
                            write_one=write_one, clock=lambda: next(times))
    assert len(calls) == 1
    assert [status for _, status in result] == ["COMMITTED", "HOLD"]
