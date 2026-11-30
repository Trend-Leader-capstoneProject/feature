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
    assert resolve.call_count == 5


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
