"""R20-A1 direct query contracts; no provider requests or DB access."""

from datetime import datetime, timezone

import pytest

from app.trend_collection.searchapi_discovery import TrendingLead
from app.trend_collection.searchapi_interest_classifier import classify
from app.trend_collection.searchapi_interest_contextual_v2 import classify_v2

NOW = datetime(2026, 12, 6, tzinfo=timezone.utc)


def lead(query, *roots):
    return TrendingLead(query, NOW, "", frozenset(roots))


@pytest.mark.parametrize(
    ("query", "root", "child"),
    [
        ("신상 운동화", "FASHION", "신발"),
        ("뉴발란스 운동화", "FASHION", "신발"),
        ("나이키 에어맥스 러닝화", "FASHION", "신발"),
        ("나이키 러닝화 추천", "FASHION", "신발"),
        ("나이키 브랜드 러닝화", "FASHION", "신발"),
        ("대한제과 초콜릿", "FOOD", "식품·음료"),
        ("코트니 러닝화", "FASHION", "신발"),
        ("샤넬 오드퍼퓸", "BEAUTY", "향수"),
        ("가온 드라마", "ENTERTAINMENT", "드라마"),
        ("RTX 5090 그래픽카드", "IT_DIGITAL", "PC·하드웨어"),
        ("갤럭시 S24+ 스마트폰", "IT_DIGITAL", "모바일·스마트폰"),
        ("가온 AI 모델", "IT_DIGITAL", "인공지능"),
        ("가온 프레임워크", "IT_DIGITAL", "소프트웨어·앱"),
        ("가온 SSD 가격", "IT_DIGITAL", "PC·하드웨어"),
    ],
)
def test_direct_context(query, root, child):
    result = classify_v2(lead(query, root), {})
    assert result.eligible
    assert (result.parent_code, result.child_name) == (root, child)


@pytest.mark.parametrize(
    ("query", "root", "method"),
    [
        ("어벤져스: 둠스데이", "ENTERTAINMENT", "NEEDS_EVIDENCE"),
        ("100일의 거짓말", "ENTERTAINMENT", "NEEDS_EVIDENCE"),
        ("1박 2일", "ENTERTAINMENT", "NEEDS_EVIDENCE"),
        ("욕망의 덫", "ENTERTAINMENT", "NEEDS_EVIDENCE"),
        ("샤넬 향수", "BEAUTY", "NEEDS_EVIDENCE"),
        ("가온 화장품", "BEAUTY", "NEEDS_EVIDENCE"),
        ("가온 앱", "IT_DIGITAL", "NEEDS_EVIDENCE"),
        ("AI", "IT_DIGITAL", "NEEDS_EVIDENCE"),
        ("가온 러닝화 리콜", "FASHION", "POLICY_REJECTED"),
        ("가온 선크림 부작용", "BEAUTY", "POLICY_REJECTED"),
        ("살인사건 드라마", "ENTERTAINMENT", "POLICY_REJECTED"),
        ("가온 러닝화 초콜릿", "FASHION", "AMBIGUOUS_CONTEXT"),
        ("가온 러닝화 백팩", "FASHION", "AMBIGUOUS_CONTEXT"),
        ("여행 러닝화", "FASHION", "AMBIGUOUS_CONTEXT"),
        ("가온 러닝화 비교", "FASHION", "AMBIGUOUS_CONTEXT"),
        ("가온 러닝화 여행", "FASHION", "AMBIGUOUS_CONTEXT"),
        ("가온 러닝화", "FOOD", "AMBIGUOUS_CONTEXT"),
        ("가온 러닝화", "GAME", "REJECTED"),
        ("12345 러닝화", "FASHION", "NEEDS_EVIDENCE"),
        ("가온 / 러닝화", "FASHION", "NEEDS_EVIDENCE"),
        ("가 나 다 라 마 바 러닝화", "FASHION", "NEEDS_EVIDENCE"),
    ],
)
def test_no_unfounded_promotion(query, root, method):
    result = classify_v2(lead(query, root), {})
    assert result.method == method
    assert not result.eligible
    assert result.parent_code is None and result.child_name is None


def test_combined_provider_hint_requires_unique_type():
    result = classify_v2(lead("가온 립틴트", "FASHION", "BEAUTY"), {})
    assert (result.parent_code, result.child_name) == ("BEAUTY", "메이크업")


def test_catalog_only_exact_and_safe():
    topics = {"가온": ("ENTERTAINMENT", "드라마")}
    assert classify_v2(lead("가온", "ENTERTAINMENT"), topics).eligible
    assert not classify_v2(lead("가온2", "ENTERTAINMENT"), topics).eligible
    assert not classify_v2(lead("가온", "FOOD"), topics).eligible
    blocked = {"가온 사건": ("ENTERTAINMENT", "드라마")}
    assert not classify_v2(
        lead("가온 사건", "ENTERTAINMENT"), blocked,
    ).eligible


def test_legacy_policy_unchanged():
    item = lead("뉴발란스 운동화", "FASHION")
    assert classify(item, {}, contextual=True).needs_evidence
    assert classify_v2(item, {}).eligible
    item = lead("RTX 5090 그래픽카드", "IT_DIGITAL")
    assert not classify(item, {}, contextual=True).eligible
    assert classify_v2(item, {}).eligible


@pytest.mark.parametrize("query, root, child", [
    ("가온 그래픽 카드", "IT_DIGITAL", "PC·하드웨어"),
    ("가온 수분 크림", "BEAUTY", "스킨케어"),
    ("가온 오드 퍼퓸", "BEAUTY", "향수"),
    ("가온 네일 아트", "BEAUTY", "네일"),
])
def test_verified_type_spacing(query, root, child):
    result = classify_v2(lead(query, root), {})
    assert (result.parent_code, result.child_name) == (root, child)


def test_normalized_catalog_is_exact_and_collision_safe():
    topics = {"Gaon Title": ("ENTERTAINMENT", "드라마")}
    item = lead("GAON  TITLE", "ENTERTAINMENT")
    assert classify_v2(item, topics).method == "CATALOG_NORMALIZED"
    assert not classify_v2(lead("Gaon Titles", "ENTERTAINMENT"), topics).eligible
    assert not classify_v2(lead("Gaon Title", "FOOD"), topics).eligible
    same = {**topics, "gaon title": ("ENTERTAINMENT", "드라마")}
    assert classify_v2(item, same).eligible
    conflict = {**topics, "gaon title": ("ENTERTAINMENT", "영화")}
    assert not classify_v2(item, conflict).eligible
    assert not classify_v2(lead("Gaon Title", "ENTERTAINMENT"), conflict).eligible
