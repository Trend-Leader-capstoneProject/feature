"""Hybrid classification and independent verification with fake clients."""

import json
import sys
from contextlib import nullcontext
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from app.trend_collection.freshness_policy import validate_snapshot_freshness
from app.trend_collection.searchapi_discovery import TrendingLead
from app.trend_collection.searchapi_interest import (
    CONTEXTUAL_SCOPE,
    ContextualInterestSnapshot,
    SearchInterestAdapter,
)
from app.trend_collection.searchapi_interest_classifier import classify
from app.trend_collection.supply_adapter import SupplyBlocked
from scripts import auto_supply_control as control, run_auto_supply as supply
from scripts.auto_supply_control import INTEREST_SOURCE_ID, next_state

NOW = datetime(2026, 11, 28, 5, tzinfo=timezone.utc)
TOPICS = {"작품2": ("ENTERTAINMENT", "드라마")}


def item(query, hint, *, active=True):
    return {
        "query": query, "start_date": "2026-11-28T03:00:00Z",
        "is_active": active, "categories": [hint],
    }


def adapter(items, *, hybrid=True, topics=TOPICS, contextual=False):
    client = Mock()
    client.trending_now.return_value = {
        "search_parameters": {
            "engine": "google_trends_trending_now", "geo": "KR",
            "time": "past_24_hours",
        },
        "trends": items,
    }
    return SearchInterestAdapter(
        client, topics=topics, hybrid=hybrid, clock=lambda: NOW,
        contextual=contextual,
    ), client


@pytest.mark.parametrize("query,hint,expected", [
    ("작품2", "entertainment", ("ENTERTAINMENT", "드라마")),
    ("스웨이드 재킷", "beauty_and_fashion", ("FASHION", "의류")),
    ("신제품 립틴트", "beauty_and_fashion", ("BEAUTY", "메이크업")),
    ("패션 브랜드 향수 협업", "beauty_and_fashion", ("BEAUTY", "향수")),
    ("뷰티 신제품", "beauty_and_fashion", ("BEAUTY", "기타")),
    ("신제품 초콜릿 디저트", "food_and_drink", ("FOOD", "기타")),
    ("영화 향수", "entertainment", ("ENTERTAINMENT", "영화")),
    ("신작 웹툰", "entertainment", ("ENTERTAINMENT", "웹툰·애니메이션")),
])
def test_independent_hybrid(query, hint, expected):
    collector, cc = adapter([item(query, hint)])
    writer, wc = adapter([item(query, hint)])
    preview = json.loads(json.dumps(collector.collect_preview()))
    snapshot = writer.verify(preview, NOW + timedelta(seconds=1))
    assert (snapshot.parent_code, snapshot.child_name) == expected
    cc.trending_now.assert_called_once()
    wc.trending_now.assert_called_once()
    cc.related_news.assert_not_called()
    wc.related_news.assert_not_called()
    wc.official_search.assert_not_called()


@pytest.mark.parametrize("query,hint", [
    ("고향에 대한 향수", "beauty_and_fashion"),
    ("유명인 향수 사생활 논란", "beauty_and_fashion"),
    ("미확인 브랜드", "beauty_and_fashion"),
    ("향수 재킷", "beauty_and_fashion"),
    ("음식 향수", "beauty_and_fashion"),
    ("신제품 러닝화", "entertainment"),
    ("신작 웹툰", "games"),
])
def test_unconfirmed_candidates_excluded(query, hint):
    collector, _ = adapter([item(query, hint)])
    assert collector.collect_preview() is None


@pytest.mark.parametrize("query", [
    "100일의 거짓말", "1박 2일", "욕망의 덫", "어벤져스: 둠스데이",
    "고향에 대한 향수", "미등록 작품 영화",
])
def test_unknown_subject_requires_evidence_not_publication(query):
    lead = TrendingLead(query, NOW, "", frozenset({"ENTERTAINMENT"}))
    decision = classify(lead, {})
    assert decision.needs_evidence
    assert decision.reason_code == "NO_MATCHING_RULE"
    assert not decision.eligible
    assert decision.parent_code is None
    assert decision.child_name is None
    collector, client = adapter([item(query, "entertainment")], topics={})
    assert collector.collect_preview() is None
    assert collector.diagnostics["NO_MATCHING_RULE"] == 1
    client.official_search.assert_not_called()


@pytest.mark.parametrize("query,hint,reason", [
    ("사생활 논란", "ENTERTAINMENT", "TOPIC_ELIGIBILITY_UNCONFIRMED"),
    ("신제품 러닝화", "ENTERTAINMENT", "CATEGORY_CONFLICT"),
    ("신작 웹툰", "GAME", "OUT_OF_SCOPE"),
])
def test_policy_rejection_is_not_evidence_pending(query, hint, reason):
    decision = classify(TrendingLead(query, NOW, "", frozenset({hint})), {})
    assert decision.method == "REJECTED"
    assert decision.reason_code == reason
    assert not decision.needs_evidence
    assert not decision.eligible


def test_filter_before_limit_and_rotate():
    inactive = [item(f"비활성{i}", "entertainment", active=False) for i in range(21)]
    items = inactive + [
        item("신제품 러닝화", "beauty_and_fashion"),
        item("립틴트", "beauty_and_fashion"),
    ]
    collector, _ = adapter(items)
    first = collector.collect_preview()
    assert first["query"] == "신제품 러닝화"
    second = collector.collect_preview(after_case_key=first["case_key"])
    assert second["query"] == "립틴트"
    assert collector.diagnostics["eligible"] == 2


def test_writer_rejects_forged_classification_and_changed_policy():
    items = [item("립틴트", "beauty_and_fashion")]
    collector, _ = adapter(items)
    preview = collector.collect_preview()
    writer, _ = adapter(items)
    forged = {
        **preview,
        "classification": {**preview["classification"], "child_name": "기타"},
    }
    with pytest.raises(SupplyBlocked):
        writer.verify(forged, NOW)
    changed, client = adapter(
        items, topics={**TOPICS, "립틴트": ("BEAUTY", "메이크업")},
    )
    with pytest.raises(SupplyBlocked):
        changed.verify(preview, NOW)
    client.trending_now.assert_not_called()


def test_cursor_only_advances_on_confirmed_terminal_result():
    old = {"pending": False, "not_before": 0, "rate_failures": 0,
           "interest_last_case_key": "a" * 64}
    kwargs = {"writer": True, "source_id": INTEREST_SOURCE_ID, "case_key": "b" * 64}
    assert next_state(
        {"status": "HOLD"}, 10, old, **kwargs,
    )["interest_last_case_key"] == "a" * 64
    assert next_state(
        {"status": "SKIP_EXISTING_RELEASE"}, 10, old, **kwargs,
    )["interest_last_case_key"] == "b" * 64


def test_unclassified_candidates_do_not_hide_later_eligible_subjects():
    items = [item(f"미확인{i}", "entertainment") for i in range(25)]
    collector, _ = adapter(items + [item("신작 웹툰", "entertainment")])
    assert collector.collect_preview()["query"] == "신작 웹툰"
    assert collector.diagnostics["NO_MATCHING_RULE"] == 25
    assert collector.diagnostics["raw_total"] == 26


def test_cycle_preserves_diagnostics_and_never_passes_them_to_writer(monkeypatch):
    source = SimpleNamespace(
        source_id=INTEREST_SOURCE_ID, scope=control.INTEREST_HYBRID_SCOPE,
    )
    profile = SimpleNamespace(
        sources=(source,), source=lambda _: source, collector_uid=101, writer_uid=102,
    )
    state = {"pending": False, "not_before": 0, "rate_failures": 0}
    key = "a" * 64
    preview = {"case_key": key}
    child = Mock(side_effect=[
        (0, {"source_id": INTEREST_SOURCE_ID, "preview": preview,
             "diagnostics": {"eligible": 1, "private string": 1}}),
        (0, {"status": "COMMITTED", "candidate_identity": f"searchapi-interest:{key}"}),
    ])
    save = Mock()
    monkeypatch.setattr(control, "atomic_json", save)
    result = control.cycle(profile, None, state, child=child, clock=lambda: 10)
    assert result["diagnostics"] == {"eligible": 1}
    assert child.call_args_list[1].args[2] == {
        "source_id": INTEREST_SOURCE_ID, "preview": preview,
    }
    assert save.call_args.args[1]["interest_last_case_key"] == key


def test_no_candidate_logs_counts_without_writer(monkeypatch):
    source = SimpleNamespace(
        source_id=INTEREST_SOURCE_ID, scope=control.INTEREST_HYBRID_SCOPE,
    )
    profile = SimpleNamespace(
        sources=(source,), source=lambda _: source, collector_uid=101, writer_uid=102,
    )
    state = {"pending": False, "not_before": 0, "rate_failures": 0}
    child = Mock(return_value=(0, {
        "source_id": INTEREST_SOURCE_ID, "status": "NO_ELIGIBLE_CANDIDATE",
        "diagnostics": {"eligible": 0, "NO_MATCHING_RULE": 3},
    }))
    monkeypatch.setattr(control, "atomic_json", Mock())
    result = control.cycle(profile, None, state, child=child, clock=lambda: 10)
    assert result == {
        "status": "SKIP_NO_CANDIDATE", "source_id": INTEREST_SOURCE_ID,
        "diagnostics": {"eligible": 0, "NO_MATCHING_RULE": 3},
    }
    child.assert_called_once()


@pytest.mark.parametrize("case_key", [None, "a" * 64])
def test_hybrid_cli_forwards_only_supplied_case_cursor(
    monkeypatch, capsys, case_key,
):
    source = supply.ApprovedSource(
        INTEREST_SOURCE_ID, control.INTEREST_HYBRID_SCOPE, "test-only",
    )
    profile = Mock()
    profile.source.return_value = source
    monkeypatch.setattr(
        supply, "approved_cycle", lambda role: nullcontext(profile),
    )
    envelope = {
        "source_id": INTEREST_SOURCE_ID, "status": "NO_ELIGIBLE_CANDIDATE",
    }
    collector = Mock(return_value=envelope)
    monkeypatch.setattr(supply, "collect_envelope", collector)
    argv = ["run_auto_supply", "collect", "--source-id", INTEREST_SOURCE_ID]
    expected = {"after_game_id": None}
    if case_key is not None:
        argv.extend(["--after-case-key", case_key])
        expected["after_case_key"] = case_key
    monkeypatch.setattr(sys, "argv", argv)

    assert supply.main() == 0
    assert json.loads(capsys.readouterr().out) == envelope
    collector.assert_called_once_with(source, **expected)
    profile.validate_time.assert_called_once()


@pytest.mark.parametrize("query,root,child", [
    ("나이키 러닝화", "FASHION", "신발"),
    ("아디다스 백팩", "FASHION", "가방"),
    ("롬앤 립틴트", "BEAUTY", "메이크업"),
    ("이니스프리 선크림", "BEAUTY", "스킨케어"),
    ("미등록 브랜드 초콜릿", "FOOD", "식품·음료"),
])
def test_contextual_positive(query, root, child):
    lead = TrendingLead(query, NOW, "", frozenset({root}))
    assert classify(lead, {}).needs_evidence
    decision = classify(lead, {}, contextual=True)
    assert decision.eligible
    assert (decision.parent_code, decision.child_name) == (root, child)
    assert decision.method == "RULE_CONTEXTUAL"
    assert decision.rule_ids == (f"{root}:{child}",)


@pytest.mark.parametrize("query,root", [
    ("고향에 대한 향수", "BEAUTY"),
    ("샤넬 향수", "BEAUTY"),
    ("신라면 신제품", "FOOD"),
    ("미등록 작품 영화", "ENTERTAINMENT"),
    ("1박 2일", "ENTERTAINMENT"),
    ("100일의 거짓말", "ENTERTAINMENT"),
    ("나이키러닝화", "FASHION"),
    ("나이키 신상 모델 러닝화", "FASHION"),
    ("러닝화 나이키", "FASHION"),
    ("영화제 러닝화", "FASHION"),
    ("나이키 러닝화 립틴트", "FASHION"),
    ("가짜 러닝화", "FASHION"),
    ("러닝화 사건", "FASHION"),
    ("나이키 러닝화", "BEAUTY"),
    ("나이키 러닝화", "GAME"),
    ("1234 러닝화", "FASHION"),
    ("나이키-? 러닝화", "FASHION"),
    ("아토피 선크림", "BEAUTY"),
])
def test_contextual_negative(query, root):
    lead = TrendingLead(query, NOW, "", frozenset({root}))
    assert not classify(lead, {}, contextual=True).eligible


@pytest.mark.parametrize("query,root,topics", [
    ("신제품 러닝화", "FASHION", {}),
    ("영화 향수", "ENTERTAINMENT", {}),
    ("작품2", "ENTERTAINMENT", {"작품2": ("ENTERTAINMENT", "드라마")}),
    ("러닝화 사건", "FASHION", {}),
    ("신제품 러닝화", "ENTERTAINMENT", {}),
    ("향수 재킷", "FASHION", {}),
])
def test_existing_result_preserved(query, root, topics):
    lead = TrendingLead(query, NOW, "", frozenset({root}))
    old = classify(lead, topics)
    assert classify(lead, topics, contextual=True) == old


def test_contextual_independent_writer_staging_only():
    items = [item("나이키 러닝화", "beauty_and_fashion")]
    collector, cc = adapter(items, contextual=True)
    writer, wc = adapter(items, contextual=True)
    preview = json.loads(json.dumps(collector.collect_preview()))
    assert preview["scope"] == CONTEXTUAL_SCOPE
    assert preview["classification"]["method"] == "RULE_CONTEXTUAL"
    snapshot = writer.verify(preview, NOW + timedelta(seconds=1))
    assert type(snapshot) is ContextualInterestSnapshot
    assert (snapshot.parent_code, snapshot.child_name) == ("FASHION", "신발")
    assert snapshot.thumbnail_url is None
    cc.trending_now.assert_called_once()
    wc.trending_now.assert_called_once()
    for client in (cc, wc):
        client.official_search.assert_not_called()
        client.related_news.assert_not_called()
    with pytest.raises(SupplyBlocked, match="SNAPSHOT_TYPE_NOT_SUPPORTED"):
        validate_snapshot_freshness(None, snapshot, NOW + timedelta(seconds=1))
    legacy, lc = adapter(items)
    assert legacy.collect_preview() is None
    lc.reset_mock()
    with pytest.raises(SupplyBlocked, match="INTEREST_PREVIEW_INVALID"):
        legacy.verify(preview, NOW)
    lc.trending_now.assert_not_called()


def test_contextual_version_and_scope_cannot_be_replayed():
    items = [item("신제품 러닝화", "beauty_and_fashion")]
    legacy, _ = adapter(items)
    contextual, client = adapter(items, contextual=True)
    old = legacy.collect_preview()
    new = contextual.collect_preview()
    assert old["classification"] == new["classification"]
    assert old["case_key"] == new["case_key"]
    assert old["classification_policy_ref"] != new["classification_policy_ref"]
    client.reset_mock()
    with pytest.raises(SupplyBlocked, match="INTEREST_PREVIEW_INVALID"):
        contextual.verify(old, NOW)
    forged = {
        **new, "classification_policy_ref": old["classification_policy_ref"],
    }
    with pytest.raises(SupplyBlocked, match="INTEREST_PREVIEW_INVALID"):
        contextual.verify(forged, NOW)
    client.trending_now.assert_not_called()


@pytest.mark.parametrize("changed_item", [
    item("나이키 러닝화", "beauty_and_fashion", active=False),
    item("나이키 러닝화", "entertainment"),
])
def test_contextual_writer_rechecks_observation(changed_item):
    collector, _ = adapter(
        [item("나이키 러닝화", "beauty_and_fashion")], contextual=True,
    )
    writer, _ = adapter([changed_item], contextual=True)
    with pytest.raises(SupplyBlocked, match="INTEREST_OBSERVATION_UNCONFIRMED"):
        writer.verify(collector.collect_preview(), NOW)


def test_contextual_writer_rejects_forged_classification():
    items = [item("나이키 러닝화", "beauty_and_fashion")]
    collector, _ = adapter(items, contextual=True)
    writer, _ = adapter(items, contextual=True)
    preview = collector.collect_preview()
    preview["classification"]["child_name"] = "가방"
    with pytest.raises(SupplyBlocked, match="INTEREST_OBSERVATION_UNCONFIRMED"):
        writer.verify(preview, NOW)


def test_contextual_cannot_activate_legacy_catalog_mode():
    with pytest.raises(SupplyBlocked, match="CONTEXTUAL_SCOPE_INVALID"):
        adapter([], hybrid=False, contextual=True)
