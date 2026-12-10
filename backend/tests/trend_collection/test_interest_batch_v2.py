"""R20-C independent, nonpublishing Collector/Writer review contracts."""

from copy import deepcopy
from datetime import datetime, timedelta, timezone

import pytest

from app.trend_collection.searchapi_discovery import SearchApiDiscoveryError
from app.trend_collection.searchapi_interest_batch_v2 import (
    BatchBlocked,
    collect_batch,
    verify_batch,
)
from app.trend_collection.searchapi_interest_review_v2 import MAX_PENDING_SAMPLE

NOW = datetime(2026, 12, 6, 12, tzinfo=timezone.utc)


def row(query, category="beauty_and_fashion", **overrides):
    return {
        "query": query, "categories": [category], "is_active": True,
        "start_date": NOW.isoformat(), "news_token": "secret-token",
        **overrides,
    }


def payload(*rows):
    return {"search_parameters": {"engine": "google_trends_trending_now",
                                  "geo": "KR", "time": "past_24_hours"},
            "trends": list(rows)}


class Client:
    def __init__(self, data):
        self.data = data
        self.calls = 0

    def trending_now(self):
        self.calls += 1
        if isinstance(self.data, Exception):
            raise self.data
        return deepcopy(self.data)


def clock():
    return NOW


def collect(*rows, **options):
    client = Client(payload(*rows))
    result = collect_batch(client, {}, clock=clock, **options)
    assert client.calls == 1
    return result


def verify(preview, *rows, **options):
    client = Client(payload(*rows))
    result = verify_batch(client, preview, {}, clock=clock, **options)
    assert client.calls == 1
    return result


def test_five_roots_and_one_request_per_role():
    rows = (row("가온 러닝화"), row("가온 립틴트"),
            row("가온 초콜릿", "food_and_drink"),
            row("가온 드라마", "entertainment"),
            row("가온 SSD", "technology"))
    collector = Client(payload(*rows))
    writer = Client(payload(*rows))
    batch = collect_batch(collector, {}, clock=clock)
    result = verify_batch(writer, batch.preview, {}, clock=clock)
    assert collector.calls == writer.calls == 1
    assert len(result.verified) == 5
    assert all(status == "VERIFIED_REVIEW" for _, status in result.outcomes)
    assert "secret-token" not in repr(batch)
    assert "가온 러닝화" not in repr(batch)
    assert "가온 러닝화" not in repr(result)
    assert all(not hasattr(item, "proposed_status") for item in result.verified)


def test_writer_checks_all_current_candidates_not_just_selected():
    batch = collect(row("가온 러닝화"))
    result = verify(batch.preview, row("나래 운동화"), row("가온 러닝화"))
    assert result.comparison.direct.selected[0].query == "나래 운동화"
    assert [item.query for item in result.verified] == ["가온 러닝화"]


@pytest.mark.parametrize("replacement", [
    row("나래 운동화"), row("가온 러닝화", is_active=False),
    row("가온 러닝화", start_date=(NOW - timedelta(minutes=1)).isoformat()),
    row("가온 러닝화", "food_and_drink"),
])
def test_unmatched_candidate_excluded_without_replacement(replacement):
    batch = collect(row("가온 러닝화"), row("가온 초콜릿", "food_and_drink"))
    result = verify(batch.preview, replacement, row("가온 초콜릿", "food_and_drink"))
    assert [item.query for item in result.verified] == ["가온 초콜릿"]
    assert [status for _, status in result.outcomes] == [
        "VERIFIED_REVIEW", "NOT_CONFIRMED",
    ]


def test_duplicate_writer_observation_is_not_verified():
    batch = collect(row("가온 러닝화"))
    result = verify(batch.preview, row("가온 러닝화"), row("가온  러닝화"))
    assert result.verified == ()
    assert result.outcomes[0][1] == "NOT_CONFIRMED"


def test_k2_conflict_and_no_promotion_same_response():
    rows = (row("가온 러닝화", keywords=["가온 러닝화 리콜"]),
            row("가온", "entertainment", keywords=["가온 드라마"]))
    batch = collect(*rows)
    assert batch.comparison.direct.selected == ()
    assert batch.comparison.contextual.selected == ()
    assert batch.preview is None
    trial = collect(row("가온 러닝화"), keyword_trial=True)
    result = verify(trial.preview, *rows, keyword_trial=True)
    assert result.verified == ()
    assert result.outcomes[0][1] == "NOT_CONFIRMED"


def test_pending_evidence_is_bounded_and_proposals_first():
    rows = [row(f"가온{i}", "entertainment")
            for i in range(MAX_PENDING_SAMPLE + 2)]
    rows += [row("나래", "entertainment", keywords=["나래 드라마"]),
             row("1박 2일", "entertainment",
                 keywords=["1박 2일 예능", "1박 2일 여행"]),
             row("가온 사건", "entertainment"),
             row("비활성", "entertainment", is_active=False)]
    batch = collect(*rows)
    assert batch.preview is None
    report = batch.comparison.contextual
    assert report.pending_evidence_total == MAX_PENDING_SAMPLE + 3
    assert report.pending_proposed_total == 1
    assert len(report.pending_evidence) == MAX_PENDING_SAMPLE
    first = report.pending_evidence[0]
    assert first.query == "나래"
    assert first.proposed_pair == ("ENTERTAINMENT", "드라마")
    assert "나래" not in repr(report)
    assert "나래 드라마" not in repr(first)


@pytest.mark.parametrize("field,value", [
    ("scope", "OTHER"), ("policy_ref", "x" * 64),
    ("observed_at_utc", "invalid"), ("candidates", []),
    ("candidates", [None]), ("candidates", "bad"),
])
def test_invalid_envelope_no_writer_request(field, value):
    preview = collect(row("가온 러닝화")).preview
    preview[field] = value
    writer = Client(payload())
    with pytest.raises(BatchBlocked):
        verify_batch(writer, preview, {}, clock=clock)
    assert writer.calls == 0


@pytest.mark.parametrize("field,value", [
    ("case_key", "a" * 64), ("normalized_title", "wrong"),
    ("policy_ref", "a" * 64), ("specificity", True),
    ("parent_code", "GAME"), ("child_name", "not-category"),
    ("observation_ref", "wrong"), ("started_at_utc", "bad"),
])
def test_malformed_claim_no_writer_request(field, value):
    preview = collect(row("가온 러닝화")).preview
    preview["candidates"][0][field] = value
    writer = Client(payload())
    with pytest.raises(BatchBlocked):
        verify_batch(writer, preview, {}, clock=clock)
    assert writer.calls == 0


def test_well_formed_claim_tampering_not_confirmed():
    preview = collect(row("가온 러닝화")).preview
    preview["candidates"][0]["observation_ref"] = "a" * 64
    result = verify(preview, row("가온 러닝화"))
    assert result.verified == ()
    assert result.outcomes[0][1] == "NOT_CONFIRMED"


@pytest.mark.parametrize("kind", ["duplicate", "order", "six"])
def test_batch_shape_no_writer_request(kind):
    preview = collect(row("가온 러닝화"), row("가온 초콜릿", "food_and_drink")).preview
    claims = preview["candidates"]
    preview["candidates"] = {
        "duplicate": [claims[0], claims[0]],
        "order": claims[::-1], "six": claims * 3,
    }[kind]
    writer = Client(payload())
    with pytest.raises(BatchBlocked):
        verify_batch(writer, preview, {}, clock=clock)
    assert writer.calls == 0


def test_policy_catalog_and_trial_mismatch_no_request():
    preview = collect(row("가온 러닝화")).preview
    writer = Client(payload())
    with pytest.raises(BatchBlocked, match="BATCH_POLICY_MISMATCH"):
        verify_batch(writer, preview, {}, clock=clock, keyword_trial=True)
    with pytest.raises(BatchBlocked, match="BATCH_POLICY_MISMATCH"):
        verify_batch(writer, preview, {"나래": ("FOOD", "한식")}, clock=clock)
    assert writer.calls == 0


def test_expiry_before_and_after_request():
    preview = collect(row("가온 러닝화")).preview
    writer = Client(payload(row("가온 러닝화")))
    expired = NOW + timedelta(minutes=10, seconds=1)
    with pytest.raises(BatchBlocked, match="PREVIEW_EXPIRED"):
        verify_batch(writer, preview, {}, clock=lambda: expired)
    assert writer.calls == 0
    times = iter([NOW, expired])
    with pytest.raises(BatchBlocked, match="PREVIEW_EXPIRED"):
        verify_batch(writer, preview, {}, clock=lambda: next(times))
    assert writer.calls == 1


def test_invalid_provider_response_and_transport_error_propagate():
    preview = collect(row("가온 러닝화")).preview
    for data, error in [(None, SearchApiDiscoveryError),
                        (RuntimeError("transport"), RuntimeError)]:
        writer = Client(data)
        with pytest.raises(error):
            verify_batch(writer, preview, {}, clock=clock)
        assert writer.calls == 1


def test_clock_reversal_holds():
    client = Client(payload(row("가온 러닝화")))
    times = iter([NOW, NOW - timedelta(seconds=1)])
    with pytest.raises(BatchBlocked, match="CLOCK_REVERSED"):
        collect_batch(client, {}, clock=lambda: next(times))
    assert client.calls == 1


def test_handled_keys_rotate_without_extra_requests():
    first = collect(row("가온 러닝화"), row("나래 운동화"))
    key = first.preview["candidates"][0]["case_key"]
    later = collect(row("가온 러닝화"), row("나래 운동화"),
                    handled=frozenset({key}))
    assert later.preview["candidates"][0]["query"] == "나래 운동화"
    result = verify(later.preview, row("가온 러닝화"), row("나래 운동화"))
    assert [item.query for item in result.verified] == ["나래 운동화"]
    assert collect(row("가온 러닝화"), handled=frozenset({key})).preview is None


@pytest.mark.parametrize("keys", [frozenset({"bad"}), {"a" * 64},
                                  frozenset(f"{i:064x}" for i in range(26))])
def test_invalid_handled_keys_no_request(keys):
    client = Client(payload(row("가온 운동화")))
    with pytest.raises(BatchBlocked, match="INVALID_HANDLED_KEYS"):
        collect_batch(client, {}, clock=clock, handled=keys)
    assert client.calls == 0
