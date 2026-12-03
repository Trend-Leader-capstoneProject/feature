"""Staging selection and independent evidence verification; no live I/O."""

import json
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock

import pytest

from app.trend_collection.freshness_policy import validate_snapshot_freshness
from app.trend_collection.interest_evidence import (
    EvidenceBinding,
    EvidenceMatch,
    EvidenceRequest,
    pending_index,
)
from app.trend_collection.searchapi_discovery import TrendingLead
from app.trend_collection.searchapi_interest import (
    EVIDENCE_SCOPE,
    EvidenceInterestSnapshot,
    SearchInterestAdapter,
)
from app.trend_collection.searchapi_interest_classifier import classify
from app.trend_collection.supply_adapter import SupplyBlocked

NOW = datetime(2026, 11, 29, 5, tzinfo=timezone.utc)
PAIRS = (
    ("BEAUTY", "향수"),
    ("ENTERTAINMENT", "드라마"),
    ("FASHION", "신발"),
    ("FOOD", "식품·음료"),
)
BINDING = EvidenceBinding("synthetic-provider", "fixture-1", PAIRS)
QUERY = "미등록 작품"
MATCH = EvidenceMatch(QUERY, "ENTERTAINMENT", "드라마", "a" * 64)


def item(query, hint="entertainment", *, active=True):
    return {
        "query": query, "start_date": "2026-11-29T03:00:00Z",
        "categories": [hint], "is_active": active,
    }


def adapter(items, *, match=None, binding=BINDING):
    client = Mock()
    client.trending_now.return_value = {
        "search_parameters": {
            "engine": "google_trends_trending_now", "geo": "KR",
            "time": "past_24_hours",
        },
        "trends": items,
    }
    resolver = Mock(binding=binding)
    resolver.resolve.return_value = match
    return SearchInterestAdapter(
        client, topics={}, hybrid=True, contextual=True,
        evidence_resolver=resolver, clock=lambda: NOW,
    ), client, resolver


@pytest.mark.parametrize("opportunity,expected", [
    (1, None), (2, None), (3, 0), (4, None), (5, None),
    (6, 1), (9, 2), (12, 0),
])
def test_selection_reserved_source_opportunity(opportunity, expected):
    assert pending_index(opportunity, direct=True, count=3) == expected


@pytest.mark.parametrize("opportunity", [0, -1, True, 1.0, None])
def test_invalid_opportunity_before_network(opportunity):
    collector, client, resolver = adapter([item(QUERY)])
    with pytest.raises(SupplyBlocked, match="INVALID_INTEREST_OPPORTUNITY"):
        collector.collect_preview(opportunity=opportunity)
    client.trending_now.assert_not_called()
    resolver.resolve.assert_not_called()


def test_direct_cursor_preserved_without_extra_resolution():
    items = [
        item("신작 웹툰"), item("신제품 러닝화", "beauty_and_fashion"), item(QUERY),
    ]
    collector, client, resolver = adapter(items, match=MATCH)
    first = collector.collect_preview(opportunity=1)
    second = collector.collect_preview(
        opportunity=2, after_case_key=first["case_key"],
    )
    assert first["query"] == "신작 웹툰"
    assert second["query"] == "신제품 러닝화"
    assert first["classification_evidence"] is None
    assert client.trending_now.call_count == 2
    resolver.resolve.assert_not_called()


def test_clean_miss_falls_back_once_and_keeps_batch_one():
    items = [item("신작 웹툰"), item(QUERY), item("다른 작품")]
    collector, client, resolver = adapter(items)
    preview = collector.collect_preview(opportunity=3)
    assert preview["query"] == "신작 웹툰"
    assert collector.diagnostics["EVIDENCE_MISS"] == 1
    resolver.resolve.assert_called_once_with(
        EvidenceRequest(QUERY, (("ENTERTAINMENT", "드라마"),)),
    )
    client.trending_now.assert_called_once()


def test_pending_only_does_not_wait_for_reserved_opportunity():
    collector, _, resolver = adapter([item(QUERY)], match=MATCH)
    assert collector.collect_preview(opportunity=1)["query"] == QUERY
    resolver.resolve.assert_called_once()


def test_operational_error_is_not_a_clean_miss():
    collector, _, resolver = adapter([item("신작 웹툰"), item(QUERY)])
    resolver.resolve.side_effect = SupplyBlocked("FIXTURE_RATE_LIMIT")
    with pytest.raises(SupplyBlocked, match="FIXTURE_RATE_LIMIT"):
        collector.collect_preview(opportunity=3)
    resolver.resolve.assert_called_once()


@pytest.mark.parametrize("query,hint,pair", [
    (QUERY, "entertainment", ("ENTERTAINMENT", "드라마")),
    ("샤넬 향수", "beauty_and_fashion", ("BEAUTY", "향수")),
    ("미등록 식품명", "food_and_drink", ("FOOD", "식품·음료")),
    ("미등록 신발명", "beauty_and_fashion", ("FASHION", "신발")),
])
def test_independent_evidence_across_roots_stays_unpublished(query, hint, pair):
    result = EvidenceMatch(query, *pair, "a" * 64)
    items = [item(query, hint), item("신작 웹툰")]
    collector, cc, cr = adapter(items, match=result)
    writer, wc, wr = adapter(items, match=result)
    preview = json.loads(json.dumps(collector.collect_preview(opportunity=3)))
    assert preview["scope"] == EVIDENCE_SCOPE
    assert preview["classification"]["method"] == "SOURCE_EVIDENCE"
    snapshot = writer.verify(preview, NOW + timedelta(seconds=1))
    assert type(snapshot) is EvidenceInterestSnapshot
    assert (snapshot.parent_code, snapshot.child_name) == pair
    assert snapshot.classification_evidence == result
    assert snapshot.thumbnail_url is None
    for client in (cc, wc):
        client.trending_now.assert_called_once()
        client.official_search.assert_not_called()
        client.related_news.assert_not_called()
    assert cr.resolve.call_count == wr.resolve.call_count == 1
    with pytest.raises(SupplyBlocked, match="SNAPSHOT_TYPE_NOT_SUPPORTED"):
        validate_snapshot_freshness(None, snapshot, NOW)


@pytest.mark.parametrize("result", [
    replace(MATCH, query="다른 작품"),
    replace(MATCH, parent_code="FOOD", child_name="식품·음료"),
    replace(MATCH, child_name="기타"),
    replace(MATCH, evidence_ref="invalid"),
    {"query": QUERY},
])
def test_invalid_evidence_is_not_a_clean_miss(result):
    collector, _, resolver = adapter([item("신작 웹툰"), item(QUERY)], match=result)
    with pytest.raises(SupplyBlocked, match="EVIDENCE_RESULT_INVALID"):
        collector.collect_preview(opportunity=3)
    resolver.resolve.assert_called_once()


@pytest.mark.parametrize("result", [None, replace(MATCH, evidence_ref="b" * 64)])
def test_writer_rejects_missing_or_changed_evidence(result):
    collector, _, _ = adapter([item(QUERY)], match=MATCH)
    writer, _, resolver = adapter([item(QUERY)], match=result)
    with pytest.raises(SupplyBlocked, match="INTEREST_CLASSIFICATION_UNCONFIRMED"):
        writer.verify(collector.collect_preview(opportunity=1), NOW)
    resolver.resolve.assert_called_once()


def test_writer_does_not_use_forged_query_or_provider_policy():
    collector, _, _ = adapter([item(QUERY)], match=MATCH)
    preview = collector.collect_preview(opportunity=1)
    writer, client, resolver = adapter(
        [item(QUERY)], match=MATCH,
        binding=replace(BINDING, policy_version="fixture-2"),
    )
    with pytest.raises(SupplyBlocked, match="INTEREST_PREVIEW_INVALID"):
        writer.verify(preview, NOW)
    client.trending_now.assert_not_called()
    resolver.resolve.assert_not_called()
    writer, client, resolver = adapter([item(QUERY)], match=MATCH)
    preview["classification_evidence"]["query"] = "다른 작품"
    with pytest.raises(SupplyBlocked, match="INTEREST_PREVIEW_INVALID"):
        writer.verify(preview, NOW)
    client.trending_now.assert_not_called()
    resolver.resolve.assert_not_called()


def test_writer_rechecks_active_observation_before_evidence():
    collector, _, _ = adapter([item(QUERY)], match=MATCH)
    writer, _, resolver = adapter([item(QUERY, active=False)], match=MATCH)
    with pytest.raises(SupplyBlocked, match="INTEREST_OBSERVATION_UNCONFIRMED"):
        writer.verify(collector.collect_preview(opportunity=1), NOW)
    resolver.resolve.assert_not_called()


def test_rejected_out_of_scope_and_unsupported_never_reach_resolver():
    binding = replace(BINDING, category_pairs=(("ENTERTAINMENT", "드라마"),))
    collector, _, resolver = adapter([
        item("사생활 논란"), item(QUERY, active=False),
        item("샤넬 향수", "beauty_and_fashion"), item("미등록", "games"),
    ], binding=binding)
    assert collector.collect_preview(opportunity=3) is None
    resolver.resolve.assert_not_called()


def test_legacy_rejects_new_scope_before_network():
    collector, _, _ = adapter([item(QUERY)], match=MATCH)
    client = Mock()
    writer = SearchInterestAdapter(client, topics={}, hybrid=True)
    with pytest.raises(SupplyBlocked, match="INTEREST_PREVIEW_INVALID"):
        writer.verify(collector.collect_preview(opportunity=1), NOW)
    client.trending_now.assert_not_called()


def test_unambiguous_perfume_type_is_contextual_but_homonym_is_not():
    hints = frozenset({"BEAUTY", "FASHION"})
    lead = TrendingLead("샤넬 오드퍼퓸", NOW, "", hints)
    assert classify(lead, {}).needs_evidence
    decision = classify(lead, {}, contextual=True)
    assert (decision.parent_code, decision.child_name) == ("BEAUTY", "향수")
    for query in ("샤넬 향수", "고향에 대한 향수"):
        lead = TrendingLead(query, NOW, "", hints)
        assert classify(lead, {}, contextual=True).needs_evidence


def test_wikidata_real_resolver_staging_round_trip():
    from app.trend_collection.wikidata_resolver import WikidataResolver

    query = "욕망의 덫"
    payload = {"entities": {"Q140423087": {
        "id": "Q140423087", "type": "item",
        "sitelinks": {"kowiki": {"site": "kowiki", "title": query}},
        "claims": {"P31": [{
            "rank": "normal", "mainsnak": {
                "property": "P31", "datatype": "wikibase-item", "snaktype": "value",
                "datavalue": {"type": "wikibase-entityid", "value": {
                    "entity-type": "item", "id": "Q5398426",
                }},
            },
        }]},
    }}}
    collector, cc, _ = adapter([item(query)])
    writer, wc, _ = adapter([item(query)])
    clients = [Mock(), Mock()]
    for client in clients:
        client.get_entity.return_value = payload
    collector = SearchInterestAdapter(
        cc, topics={}, hybrid=True, contextual=True,
        evidence_resolver=WikidataResolver(clients[0]), clock=lambda: NOW,
    )
    writer = SearchInterestAdapter(
        wc, topics={}, hybrid=True, contextual=True,
        evidence_resolver=WikidataResolver(clients[1]), clock=lambda: NOW,
    )
    preview = json.loads(json.dumps(collector.collect_preview(opportunity=1)))
    snapshot = writer.verify(preview, NOW)
    assert type(snapshot) is EvidenceInterestSnapshot
    assert (snapshot.parent_code, snapshot.child_name) == ("ENTERTAINMENT", "기타")
    for client in clients:
        client.get_entity.assert_called_once_with(query)
    with pytest.raises(SupplyBlocked, match="SNAPSHOT_TYPE_NOT_SUPPORTED"):
        validate_snapshot_freshness(None, snapshot, NOW)


def test_other_provider_cannot_bind_other_category():
    binding = replace(BINDING, category_pairs=(("ENTERTAINMENT", "기타"),))
    with pytest.raises(SupplyBlocked, match="EVIDENCE_BINDING_INVALID"):
        adapter([item(QUERY)], binding=binding)
