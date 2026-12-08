"""R20-B real parser integration with synthetic provider payloads."""

from datetime import datetime, timedelta, timezone

import pytest

from app.trend_collection.searchapi_discovery import (
    SearchApiDiscoveryError,
    parse_trending_now,
)
from app.trend_collection.searchapi_interest_review_v2 import (
    MAX_ROWS,
    review_payload,
)

NOW = datetime(2026, 12, 6, 12, tzinfo=timezone.utc)
PARAMS = {
    "engine": "google_trends_trending_now",
    "geo": "KR",
    "time": "past_24_hours",
}


def row(query, category="beauty_and_fashion", **changes):
    return {
        "query": query, "start_date": NOW.isoformat(), "is_active": True,
        "categories": [category], "news_token": "secret-token-example",
        **changes,
    }


def payload(*rows, **params):
    return {"search_parameters": {**PARAMS, **params}, "trends": list(rows)}


def review(*rows, trial=False):
    return review_payload(payload(*rows), {}, now=NOW, keyword_trial=trial)


def test_five_roots_and_legacy_contract():
    data = payload(
        row("가온 러닝화"), row("가온 립틴트"),
        row("가온 초콜릿", "food_and_drink"),
        row("가온 드라마", "entertainment"),
        row("RTX 5090 그래픽카드", "technology"),
        row("가온 게임", "games"),
    )
    legacy = parse_trending_now(data, now=NOW, interest_only=True)
    assert len(legacy) == 4
    result = review_payload(data, {}, now=NOW)
    assert len(result.selected) == 5
    assert {c.parent_code for c in result.selected} == {
        "FOOD", "FASHION", "BEAUTY", "ENTERTAINMENT", "IT_DIGITAL",
    }
    assert dict(result.outcomes) == {"OUT_OF_SCOPE": 1, "REVIEW": 5}
    assert parse_trending_now(data, now=NOW, interest_only=True) == legacy
    assert "secret-token-example" not in repr(result)


def test_scan_past_legacy_candidate_cap():
    rows = [row(f"가온 {i}") for i in range(30)]
    rows.append(row("RTX 5090 그래픽카드", "technology"))
    data = payload(*rows)
    assert len(parse_trending_now(data, now=NOW)) == 20
    result = review_payload(data, {}, now=NOW)
    assert len(result.selected) == 1
    assert result.selected[0].parent_code == "IT_DIGITAL"
    assert result.raw_total == 31
    assert dict(result.outcomes)["DIRECT_NOT_ELIGIBLE"] == 30


@pytest.mark.parametrize("duplicate", [
    row("가온 러닝화"), row("가온  러닝화"),
    row("가온 러닝화", "games"), row("가온 러닝화", is_active=False),
    row("가온 러닝화", start_date="invalid"),
])
def test_duplicate_never_first_wins(duplicate):
    first = row("가온 러닝화")
    for rows in ((first, duplicate), (duplicate, first)):
        result = review(*rows, row("나래 운동화"))
        assert len(result.selected) == 1
        assert result.selected[0].query == "나래 운동화"
        assert result.duplicate_groups == 1
        assert dict(result.outcomes)["DUPLICATE_QUERY"] >= 1
        assert sum(dict(result.outcomes).values()) == 3


def test_ascii_case_duplicate():
    result = review(row("RTX 5090 그래픽카드", "technology"),
                    row("rtx 5090 그래픽카드", "technology"))
    assert result.selected == ()
    assert dict(result.outcomes) == {"DUPLICATE_QUERY": 2}


def test_keyword_trial_reuses_same_row_and_never_promotes():
    rows = (
        row("가온 러닝화", keywords=["가온 러닝화 리콜"]),
        row("나래 운동화", keywords=["나래 운동화 추천"]),
        row("가온", "entertainment", keywords=["가온 드라마"]),
    )
    k1, k2 = review(*rows), review(*rows, trial=True)
    assert k1.selected[0].query == "나래 운동화"
    assert k2.selected[0].query == "나래 운동화"
    assert k1.policy_ref != k2.policy_ref
    assert dict(k1.outcomes)["KEYWORD_CONFLICT"] == 1
    assert dict(k2.outcomes)["KEYWORD_CONFLICT"] == 1
    assert dict(k2.keyword_statuses)["PROPOSED"] == 1
    assert dict(k2.outcomes)["DIRECT_NOT_ELIGIBLE"] == 1


def test_all_review_candidates_available_for_writer_intersection():
    result = review(row("가온 러닝화"), row("나래 운동화"))
    assert len(result.selected) == 1
    assert len(result.candidates) == 2
    assert result.selected[0] == result.candidates[0]


def test_ended_future_stale_and_malformed_records():
    ended = row("가온 스마트폰", "technology", end_date=NOW.isoformat())
    ended.pop("is_active")
    stale = row("나래 스마트폰", "technology",
                start_date=(NOW - timedelta(hours=25)).isoformat())
    future = row("다온 스마트폰", "technology",
                 start_date=(NOW + timedelta(minutes=1)).isoformat())
    result = review(ended, stale, future, row("가온 코트", is_active=1), None)
    assert result.selected == ()
    assert dict(result.outcomes) == {
        "INACTIVE_TREND": 1, "STALE_TREND": 2, "INVALID_RECORD": 2,
    }


def test_unknown_or_mixed_out_of_scope_categories():
    result = review(row("가온 운동화", categories=["beauty_and_fashion", "games"]),
                    row("나래 운동화", "unknown"))
    assert result.selected == ()
    assert dict(result.outcomes) == {"OUT_OF_SCOPE": 2}
    assert dict(result.scope_reasons) == {
        "MIXED_ROOT_SCOPE": 1, "UNMAPPED_ONLY": 1,
    }
    assert result.multi_tag_total == 1


def test_missing_optional_fields_do_not_prevent_direct_review():
    item = row("가온 운동화")
    item.pop("news_token")
    result = review(item)
    assert len(result.selected) == 1
    assert dict(result.keyword_statuses) == {"UNAVAILABLE": 1}


@pytest.mark.parametrize("data", [None, {}, {"trends": []},
                                  payload(geo="US"), payload(time="past_4_hours")])
def test_invalid_envelope_holds_whole_batch(data):
    with pytest.raises(SearchApiDiscoveryError):
        review_payload(data, {}, now=NOW)


def test_over_limit_never_truncates():
    with pytest.raises(SearchApiDiscoveryError, match="V2_ROW_LIMIT"):
        review(*([row("가온 운동화")] * (MAX_ROWS + 1)))


def test_empty_batch():
    result = review()
    assert result.raw_total == 0
    assert result.selected == result.candidates == ()
    assert result.outcomes == ()


def test_aggregate_reasons_keep_unknown_distinct_from_excluded_roots():
    result = review(
        row("가온", "entertainment"),
        row("나래 운동화"),
        row("다온", "games"),
        row("라온", categories=["technology", "unknown"]),
    )
    assert dict(result.scope_reasons) == {
        "EXCLUDED_ROOT_ONLY": 1, "MIXED_MAPPED_UNMAPPED": 1,
    }
    assert dict(result.direct_reasons) == {"ELIGIBLE": 1, "NO_TYPE_CONTEXT": 1}
    assert dict(result.direct_methods) == {"CONTEXT_MATCHED": 1, "NEEDS_EVIDENCE": 1}
    assert dict(result.assessed_by_hint) == {"ENTERTAINMENT": 1, "MULTI_ROOT": 1}
    assert result.multi_tag_total == 1
