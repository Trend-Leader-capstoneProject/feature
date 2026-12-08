"""R20-A3 review-only candidate policy and selection."""

from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

from app.trend_collection.searchapi_discovery import TrendingLead
from app.trend_collection.searchapi_interest_candidate_v2 import (
    assess_candidate,
    policy_ref,
    select_candidates,
)

NOW = datetime(2026, 12, 6, 12, tzinfo=timezone.utc)
CATEGORIES = {
    "FOOD": "food_and_drink",
    "FASHION": "beauty_and_fashion",
    "BEAUTY": "beauty_and_fashion",
    "ENTERTAINMENT": "entertainment",
    "IT_DIGITAL": "technology",
}


def assess(query, root="FASHION", *, keywords=None, trial=False, topics=None,
           started=NOW, active=True, override=None):
    categories = [CATEGORIES[root]]
    roots = {root}
    if root in {"FASHION", "BEAUTY"}:
        roots = {"FASHION", "BEAUTY"}
    lead = TrendingLead(query, started, "", frozenset(roots), active)
    record = {
        "query": query, "start_date": started.isoformat(),
        "is_active": active, "categories": categories,
    }
    if keywords is not None:
        record["keywords"] = keywords
    record.update(override or {})
    return assess_candidate(lead, record, topics or {}, now=NOW,
                            keyword_trial=trial)


def test_policy_fingerprint_is_deterministic_and_mode_specific():
    a = {"가온": ("ENTERTAINMENT", "드라마"), "나래": ("FOOD", "한식")}
    assert policy_ref(a) == policy_ref(dict(reversed(list(a.items()))))
    assert policy_ref(a) != policy_ref({})
    assert policy_ref(a) != policy_ref(a, keyword_trial=True)
    assert len(policy_ref(a)) == 64


def test_direct_and_trial_are_separate():
    kwargs = {"keywords": ["가온 러닝화 리콜"]}
    direct = assess("가온 러닝화", **kwargs)
    trial = assess("가온 러닝화", trial=True, **kwargs)
    assert direct.candidate is None and direct.reason == "KEYWORD_CONFLICT"
    assert direct.keywords.status == "POLICY_CONFLICT"
    assert trial.candidate is None and trial.reason == "KEYWORD_CONFLICT"
    assert direct.policy_ref != trial.policy_ref
    with pytest.raises(ValueError, match="MIXED_POLICY"):
        select_candidates([direct, trial])


@pytest.mark.parametrize("trial", [False, True])
def test_keyword_proposal_cannot_promote(trial):
    result = assess("가온", "ENTERTAINMENT", trial=trial,
                    keywords=["가온 드라마"])
    assert result.keywords.proposed_pair == ("ENTERTAINMENT", "드라마")
    assert result.candidate is None
    assert result.reason == "DIRECT_NOT_ELIGIBLE"


@pytest.mark.parametrize("keywords", [None, [], "bad", ["가온 러닝화 가격"]])
def test_optional_context_does_not_block_or_change_claim(keywords):
    base = assess("가온 러닝화", trial=True)
    actual = assess("가온 러닝화", trial=True, keywords=keywords)
    assert base.candidate == actual.candidate
    assert actual.candidate is not None


@pytest.mark.parametrize("override", [
    {"query": "다른 검색어"}, {"is_active": 1},
    {"categories": ["food_and_drink"]}, {"categories": ["unknown"]},
    {"start_date": "2026-12-06T00:00:00"},
])
def test_wrong_record_not_selectable(override):
    result = assess("가온 러닝화", override=override)
    assert result.candidate is None
    assert result.reason == "UNBOUND"


@pytest.mark.parametrize("age", [timedelta(seconds=-1), timedelta(hours=25)])
def test_invalid_observation_age(age):
    assert assess("가온 러닝화", started=NOW - age).candidate is None


def test_inactive_not_selectable():
    assert assess("가온 러닝화", active=False).candidate is None


def test_quality_and_stable_provider_order_per_root():
    rows = [assess("운동화"), assess("신상 운동화"),
            assess("가온 운동화"), assess("나래 러닝화"),
            assess("초콜릿", "FOOD"), assess("가온 립틴트", "BEAUTY"),
            assess("가온 드라마", "ENTERTAINMENT"),
            assess("RTX 5090 그래픽카드", "IT_DIGITAL")]
    chosen = select_candidates(rows)
    assert len(chosen) == 5
    assert {c.parent_code for c in chosen} == set(CATEGORIES)
    assert next(c for c in chosen if c.parent_code == "FASHION").query == (
        "가온 운동화"
    )
    assert [r.candidate.specificity for r in rows[:3]] == [2, 1, 0]
    assert select_candidates(rows[0:2])[0].query == "신상 운동화"
    assert select_candidates(rows[0:1])[0].query == "운동화"


def test_normalized_duplicate_withheld_not_first_wins():
    rows = [assess("RTX 5090 그래픽카드", "IT_DIGITAL"),
            assess("rtx 5090 그래픽카드", "IT_DIGITAL"),
            assess("가온 SSD", "IT_DIGITAL")]
    assert select_candidates(rows)[0].query == "가온 SSD"
    assert select_candidates(rows[:2]) == ()


def test_recomputed_claim_binds_observation_and_policy():
    first = assess("가온 러닝화")
    again = assess("가온 러닝화")
    assert first.candidate == again.candidate
    assert first.candidate != assess(
        "가온 러닝화", started=NOW - timedelta(minutes=1),
    ).candidate
    assert first.candidate != assess(
        "가온 러닝화", topics={"나래": ("FOOD", "한식")},
    ).candidate
    assert first.candidate != replace(first.candidate, child_name="가방")


def test_no_entity_or_publication_authority():
    result = assess("가온 러닝화")
    assert result.candidate is not None
    assert not hasattr(result.candidate, "entity_id")
    assert not hasattr(result.candidate, "proposed_status")


def test_clear_linked_category_conflict_blocks_k1():
    result = assess("가온 러닝화", keywords=["가온 러닝화 백팩"])
    assert result.keywords.reason == "LINKED_CATEGORY_CONFLICT"
    assert result.candidate is None and result.reason == "KEYWORD_CONFLICT"


def test_ambiguous_context_remains_k2_diagnostic():
    kwargs = {"keywords": ["가온 러닝화 비교"]}
    direct = assess("가온 러닝화", **kwargs)
    trial = assess("가온 러닝화", trial=True, **kwargs)
    assert direct.keywords.reason == "LINKED_AMBIGUOUS_CONTEXT"
    assert direct.candidate is not None
    assert trial.candidate is None and trial.reason == "KEYWORD_CONFLICT"


@pytest.mark.parametrize("other", [
    "가온 러닝화 비교",
    "가온 러닝화 가온 러닝화",
])
def test_clear_conflict_not_hidden_by_separate_ambiguous_keyword(other):
    result = assess("가온 러닝화", keywords=[other, "가온 러닝화 백팩"])
    assert result.keywords.reason == "LINKED_CATEGORY_CONFLICT"
    assert result.candidate is None and result.reason == "KEYWORD_CONFLICT"


def test_ambiguous_comparison_alone_is_not_clear_category_conflict():
    kwargs = {"keywords": ["가온 러닝화 백팩 비교"]}
    direct = assess("가온 러닝화", **kwargs)
    trial = assess("가온 러닝화", trial=True, **kwargs)
    assert direct.keywords.reason == "LINKED_AMBIGUOUS_CONTEXT"
    assert direct.candidate is not None
    assert trial.candidate is None and trial.reason == "KEYWORD_CONFLICT"
