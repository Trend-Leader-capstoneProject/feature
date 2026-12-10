"""Independent role review tests, no network/DB/operational authorization."""

from datetime import datetime, timedelta, timezone
from unittest.mock import Mock

import pytest

from app.trend_collection.searchapi_client import (
    SearchApiClient,
    SearchApiClientError,
)
from app.trend_collection.searchapi_explore import (
    ExploreError,
    parameters,
)
from app.trend_collection.searchapi_explore_adapter import (
    ExploreReviewAdapter,
    SubjectEvidence,
    game_evidence,
    game_lookup_query,
)

NOW = datetime(2026, 11, 30, tzinfo=timezone.utc)


def response(items):
    return {
        "search_metadata": {"status": "Success"},
        "search_parameters": parameters("IT_DIGITAL"),
        "related_topics": {"top": [], "rising": [
            {"id": f"/m/{i}", "title": f"Phone {i}", "type": "Smartphone",
             "position": i, "value": "+100%", "extracted_value": 100}
            for i in items
        ]},
    }


def evidence(topic, root):
    return SubjectEvidence(
        topic.topic_id, topic.title, topic.kind, root, "모바일·스마트폰",
        "fixture:" + topic.topic_id, "a" * 64,
    )


def test_independent_requery_removes_disappeared_and_uses_fresh_evidence():
    first = Mock(return_value=response(range(1, 9)))
    collect = ExploreReviewAdapter("IT_DIGITAL", fetch=first, resolve=evidence)
    preview = collect.collect(NOW)
    assert len(preview.items) == 5
    second = Mock(return_value=response([2, 3, 6]))
    verify = ExploreReviewAdapter("IT_DIGITAL", fetch=second, resolve=evidence)
    result = verify.verify(preview, NOW + timedelta(minutes=1))
    assert [i.topic.topic_id for i in result.items] == ["/m/2", "/m/3"]
    first.assert_called_once()
    second.assert_called_once()
    with pytest.raises(ExploreError, match="EXPLORE_ROLE_BUDGET"):
        verify.verify(preview, NOW)


def test_no_evidence_and_budget():
    resolve = Mock(return_value=None)
    adapter = ExploreReviewAdapter(
        "IT_DIGITAL", fetch=lambda: response(range(1, 10)), resolve=resolve,
    )
    assert not adapter.collect(NOW).items
    assert resolve.call_count == 6


def test_expired_preview_fails_before_request():
    collect = ExploreReviewAdapter(
        "IT_DIGITAL", fetch=lambda: response([1]), resolve=evidence,
    )
    fetch = Mock()
    verify = ExploreReviewAdapter("IT_DIGITAL", fetch=fetch, resolve=evidence)
    with pytest.raises(ExploreError, match="EXPLORE_PREVIEW_INVALID"):
        verify.verify(collect.collect(NOW), NOW + timedelta(minutes=11))
    fetch.assert_not_called()


def test_explore_transport_disallows_legacy_and_other_category():
    opener = Mock()
    client = SearchApiClient("fixture", opener=opener, explore_root="GAME")
    with pytest.raises(SearchApiClientError, match="SEARCHAPI_ENGINE_NOT_ALLOWED"):
        client.trending_now()
    with pytest.raises(SearchApiClientError, match="SEARCHAPI_ENGINE_NOT_ALLOWED"):
        client._get(**parameters("FOOD"))
    opener.open.assert_not_called()
    with pytest.raises(SearchApiClientError, match="SEARCHAPI_ENGINE_NOT_ALLOWED"):
        SearchApiClient("fixture", opener=opener).explore_topics()
    opener.open.assert_not_called()


def test_game_binding_missing_is_not_eligible():
    assert game_evidence(None, [], expected_id=1) is None
    with pytest.raises(ExploreError, match="EXPLORE_GAME_BINDING_INVALID"):
        game_lookup_query(True)
    assert game_lookup_query(123).endswith("where id = (123); limit 1;")


def test_top_scan_skips_nonmatching_rows_and_reserves_attempts():
    data = response(range(1, 10))
    data["related_topics"]["top"] = [
        {"id": "/m/no", "title": "Not Tech", "type": "Soccer club",
         "position": 1, "value": "100", "extracted_value": 100},
        {"id": "/m/no2", "title": "Meaning", "type": "Topic",
         "position": 2, "value": "99", "extracted_value": 99},
        *[
            {"id": f"/m/t{i}", "title": f"Phone T{i}", "type": "Smartphone",
             "position": i + 3, "value": "98", "extracted_value": 98}
            for i in range(3)
        ],
    ]
    resolve = Mock(side_effect=lambda topic, root: (
        evidence(topic, root) if topic.group == "top" else None
    ))
    adapter = ExploreReviewAdapter(
        "IT_DIGITAL", fetch=lambda: data, resolve=resolve,
    )
    selected = adapter.collect(NOW)
    assert len(selected.items) == 2
    assert all(item.topic.group == "top" for item in selected.items)
    assert resolve.call_count == 8


@pytest.mark.parametrize("rising_count", [0, 1, 2, 3, 4, 5])
def test_top_fills_remaining_slots_and_writer_revalidates(rising_count):
    data = response(range(1, rising_count + 1))
    data["related_topics"]["top"] = [
        {"id": f"/m/t{i}", "title": f"Phone T{i}", "type": "Smartphone",
         "position": i, "value": "100", "extracted_value": 100}
        for i in range(1, 9)
    ]
    collector_fetch = Mock(return_value=data)
    collector_resolve = Mock(side_effect=evidence)
    collector = ExploreReviewAdapter(
        "IT_DIGITAL", fetch=collector_fetch, resolve=collector_resolve,
    )
    preview = collector.collect(NOW)
    assert len(preview.items) == 5
    assert [item.topic.group for item in preview.items] == (
        ["rising"] * rising_count + ["top"] * (5 - rising_count)
    )
    collector_fetch.assert_called_once()
    assert collector_resolve.call_count == 5

    writer_fetch = Mock(return_value=data)
    writer_resolve = Mock(side_effect=evidence)
    writer = ExploreReviewAdapter(
        "IT_DIGITAL", fetch=writer_fetch, resolve=writer_resolve,
    )
    fresh = writer.verify(preview, NOW + timedelta(minutes=1))
    assert fresh.items == preview.items
    writer_fetch.assert_called_once()
    assert writer_resolve.call_count == 5


def test_concrete_candidates_use_existing_budget_before_broad_topics():
    data = response(range(2, 10))
    data["related_topics"]["rising"].insert(0, {
        "id": "/m/broad", "title": "Semiconductor", "type": "Topic",
        "position": 1, "value": "+100%", "extracted_value": 100,
    })
    resolve = Mock(return_value=None)
    adapter = ExploreReviewAdapter(
        "IT_DIGITAL", fetch=lambda: data, resolve=resolve,
    )
    assert not adapter.collect(NOW).items
    assert [call.args[0].topic_id for call in resolve.call_args_list] == [
        f"/m/{i}" for i in range(2, 8)
    ]
    assert adapter.diagnostics.evidence_attempted == 6


def test_game_series_does_not_consume_evidence_budget():
    data = {
        "search_metadata": {"status": "Success"},
        "search_parameters": parameters("GAME"),
        "related_topics": {"top": [], "rising": [
            {"id": "/m/series", "title": "Fixture Series",
             "type": "Video game series", "value": "+100%",
             "extracted_value": 100},
            {"id": "/m/game", "title": "Fixture Game",
             "type": "Video game", "value": "+100%",
             "extracted_value": 100},
        ]},
    }
    resolve = Mock(return_value=None)
    adapter = ExploreReviewAdapter("GAME", fetch=lambda: data, resolve=resolve)
    assert not adapter.collect(NOW).items
    resolve.assert_called_once()
    assert resolve.call_args.args[0].topic_id == "/m/game"
    assert adapter.diagnostics.classification_game_series == 1


def test_r15_collector_writer_priority_keeps_caps_and_fresh_rank():
    data = response(range(2, 8))
    data["related_topics"]["rising"].insert(0, {
        "id": "/m/broad", "title": "Semiconductor", "type": "Topic",
        "position": 1, "value": "+100%", "extracted_value": 100,
    })
    firm = data["related_topics"]["rising"][-1]
    firm.update({"id": "/m/firm", "title": "Fixture Firm",
                 "type": "Software company"})

    def resolve(topic, root):
        if topic.kind == "Software company":
            return SubjectEvidence(
                topic.topic_id, topic.title, topic.kind, root, "기타",
                "wikidata:Q123", "b" * 64,
            )
        return evidence(topic, root)

    collect_resolve = Mock(side_effect=resolve)
    collector = ExploreReviewAdapter(
        "IT_DIGITAL", fetch=lambda: data, resolve=collect_resolve,
    )
    preview = collector.collect(NOW)
    assert collect_resolve.call_args_list[0].args[0].topic_id == "/m/firm"
    assert collect_resolve.call_count == 5
    assert [item.topic.topic_id for item in preview.items] == [
        "/m/2", "/m/3", "/m/4", "/m/5", "/m/firm",
    ]
    firm["position"] = 1
    firm["value"] = "+200%"
    firm["extracted_value"] = 200
    writer_resolve = Mock(side_effect=resolve)
    writer = ExploreReviewAdapter(
        "IT_DIGITAL", fetch=lambda: data, resolve=writer_resolve,
    )
    fresh = writer.verify(preview, NOW + timedelta(minutes=1))
    assert writer_resolve.call_count == 5
    assert fresh.items[0].topic.topic_id == "/m/firm"
    assert fresh.items[0].topic.score == 200
    assert len(fresh.items) == 5
