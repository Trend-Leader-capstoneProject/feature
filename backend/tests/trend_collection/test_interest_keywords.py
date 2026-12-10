"""R20-A2 keyword context diagnostics, never publication authority."""

from datetime import datetime, timezone

import pytest

from app.trend_collection.searchapi_discovery import TrendingLead
from app.trend_collection.searchapi_interest_contextual_v2 import classify_v2
from app.trend_collection.searchapi_interest_keywords import (
    MAX_KEYWORDS,
    analyze_keywords,
    parse_keywords,
)

NOW = datetime(2026, 12, 6, tzinfo=timezone.utc)


def lead(query, *roots):
    return TrendingLead(query, NOW, "", frozenset(roots))


def record(item, **fields):
    return {
        "query": item.query,
        "start_date": NOW.isoformat(),
        "is_active": True,
        **fields,
    }


@pytest.mark.parametrize(
    ("payload", "status"),
    [
        ({}, "MISSING"),
        ({"keywords": []}, "EMPTY"),
        ({"keywords": None}, "INVALID"),
        ({"keywords": "가온"}, "INVALID"),
        ({"keywords": [True]}, "INVALID"),
        ({"keywords": ["가온", 1]}, "INVALID"),
        ({"keywords": [" "]}, "INVALID"),
        ({"keywords": ["가온\n드라마"]}, "INVALID"),
        ({"keywords": ["가온\u200b 드라마"]}, "INVALID"),
        ({"keywords": ["가" * 256]}, "OVER_LIMIT"),
        ({"keywords": ["가온"] * (MAX_KEYWORDS + 1)}, "OVER_LIMIT"),
    ],
)
def test_optional_field_is_all_or_nothing(payload, status):
    parsed = parse_keywords(payload)
    assert parsed.status == status
    assert parsed.values == ()
    item = lead("가온 러닝화", "FASHION")
    before = classify_v2(item, {})
    result = analyze_keywords(item, record(item, **payload), {})
    assert result.status == "UNAVAILABLE"
    assert result.input_status == status
    assert result.proposed_pair is None
    assert classify_v2(item, {}) == before
    assert before.eligible


def test_normalization_dedup_and_order_independence():
    item = lead("가온", "ENTERTAINMENT")
    values = ["가온  드라마", "가온 드라마", "드라마 가온", "가온"]
    parsed = parse_keywords({"keywords": values})
    assert parsed.status == "VALID"
    assert len(parsed.values) == 3
    first = analyze_keywords(item, record(item, keywords=values), {})
    second = analyze_keywords(item, record(item, keywords=values[::-1]), {})
    assert first == second
    assert first.status == "PROPOSED"
    assert first.proposed_pair == ("ENTERTAINMENT", "드라마")
    assert first.exact_count == 1
    assert first.support_count == 2
    assert not classify_v2(item, {}).eligible


@pytest.mark.parametrize(
    ("query", "roots", "keywords", "status", "pair"),
    [
        ("100일의 거짓말", ("ENTERTAINMENT",),
         ["100일의 거짓말 드라마", "100일의 거짓말 등장인물"],
         "PROPOSED", ("ENTERTAINMENT", "드라마")),
        ("1박 2일", ("ENTERTAINMENT",),
         ["1박 2일 예능", "1박 2일 국내 여행"], "CONFLICT", None),
        ("가온 화장품", ("FASHION", "BEAUTY"),
         ["가온 화장품 립틴트", "가온 화장품 립스틱"],
         "PROPOSED", ("BEAUTY", "메이크업")),
        ("가온", ("IT_DIGITAL",), ["가온 AI 모델"],
         "PROPOSED", ("IT_DIGITAL", "인공지능")),
        ("RTX 5090 그래픽카드", ("IT_DIGITAL",),
         ["rtx 5090 그래픽카드 가격"], "NO_TYPE_CONTEXT", None),
        ("가온 러닝화", ("FASHION",), ["가온 러닝화 운동화"],
         "CORROBORATED", ("FASHION", "신발")),
        ("가온 러닝화", ("FASHION",), ["가온 러닝화 백팩"],
         "CONFLICT", None),
        ("가온 러닝화", ("FASHION",), ["가온 러닝화 립틴트"],
         "CONFLICT", None),
        ("가온 러닝화", ("FASHION",), ["가온 러닝화 리콜"],
         "POLICY_CONFLICT", None),
        ("가온", ("ENTERTAINMENT",), ["가온 드라마 사건"],
         "POLICY_CONFLICT", None),
        ("가온", ("ENTERTAINMENT",), ["가온 드라마", "가온 영화"],
         "CONFLICT", None),
        ("가온", ("ENTERTAINMENT",), ["가온 드라마 다른작품"],
         "NO_TYPE_CONTEXT", None),
        ("가온", ("ENTERTAINMENT",), ["가온 드라마 가온"],
         "CONFLICT", None),
        ("가온", ("ENTERTAINMENT",),
         ["가온이 드라마", "다른작품 드라마"], "NO_TYPE_CONTEXT", None),
        ("가온", ("ENTERTAINMENT",), ["다른작품 가온 드라마"],
         "NO_TYPE_CONTEXT", None),
        ("가온", ("ENTERTAINMENT",), ["가온 등장인물", "가온 다시보기"],
         "NO_TYPE_CONTEXT", None),
        ("가온", ("BEAUTY",), ["가온 향수"], "NO_TYPE_CONTEXT", None),
        ("가온 러닝화", ("FASHION",), ["다른작품 사건"],
         "NO_TYPE_CONTEXT", None),
        ("가온 러닝화 리콜", ("FASHION",), ["가온 러닝화 리콜 운동화"],
         "DIRECT_BLOCKED", None),
        ("가온 러닝화 백팩", ("FASHION",), ["가온 러닝화 백팩 운동화"],
         "DIRECT_BLOCKED", None),
    ],
)
def test_context_diagnostics(query, roots, keywords, status, pair):
    item = lead(query, *roots)
    before = classify_v2(item, {})
    result = analyze_keywords(item, record(item, keywords=keywords), {})
    assert result.status == status
    assert result.proposed_pair == pair
    assert classify_v2(item, {}) == before
    assert not hasattr(result, "eligible")
    assert not hasattr(result, "entity_id")


@pytest.mark.parametrize(
    "override",
    [
        {"query": "다른 작품"},
        {"start_date": "2026-12-05T00:00:00+00:00"},
        {"start_date": "2026-12-06T00:00:00"},
        {"is_active": False},
        {"is_active": 1},
    ],
)
def test_record_binding(override):
    item = lead("가온", "ENTERTAINMENT")
    result = analyze_keywords(
        item, record(item, keywords=["가온 드라마"], **override), {},
    )
    assert result.status == "UNBOUND"
    assert result.proposed_pair is None


def test_no_raw_keyword_in_assessment_repr():
    item = lead("가온", "ENTERTAINMENT")
    result = analyze_keywords(
        item, record(item, keywords=["가온 드라마", "비공개예시문구"]), {},
    )
    assert "비공개예시문구" not in repr(result)
    assert "가온 드라마" not in repr(result)
    assert result.unrelated_count == 1
