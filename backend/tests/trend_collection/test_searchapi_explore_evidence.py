"""Bounded exact external-ID and game eligibility tests; synthetic only."""

from unittest.mock import Mock
from urllib.parse import parse_qs

import pytest

from app.trend_collection.igdb_client import IgdbClient, IgdbClientError
from app.trend_collection.searchapi_explore import Topic
from app.trend_collection.searchapi_explore_evidence import (
    ExploreEvidenceResolver,
    game_slug_query,
)
from app.trend_collection.supply_adapter import SupplyBlocked
from app.trend_collection.wikidata_client import ExploreWikidataClient


def external(prop, value):
    return {
        "rank": "normal",
        "mainsnak": {
            "property": prop, "datatype": "external-id", "snaktype": "value",
            "datavalue": {"type": "string", "value": value},
        },
    }


def item_claim(prop, value):
    return {
        "rank": "normal",
        "mainsnak": {
            "property": prop, "datatype": "wikibase-item", "snaktype": "value",
            "datavalue": {
                "type": "wikibase-entityid",
                "value": {"id": value, "entity-type": "item"},
            },
        },
    }


def entity(title, qid, prop, ident, **claims):
    return {
        "id": qid, "type": "item",
        "labels": {"en": {"language": "en", "value": title}},
        "claims": {prop: [external(prop, ident)], **claims},
    }


def resolver(root, payload, igdb=None):
    client = Mock()
    client.find_topic.return_value = payload
    return ExploreEvidenceResolver(
        root, wikidata_factory=lambda: client, igdb_query=igdb,
    ), client


def test_reverse_id_uses_two_bounded_requests_and_no_title_lookup():
    client = ExploreWikidataClient("fixture@example.com")
    client._request = Mock(side_effect=[
        {"query": {
            "searchinfo": {"totalhits": 1},
            "search": [{"ns": 0, "title": "Q42"}],
        }},
        {"entities": {"Q42": {"id": "Q42", "type": "item"}}},
    ])
    assert client.find_topic("/g/test")["id"] == "Q42"
    first, second = client._request.call_args_list
    assert parse_qs(first.args[0])["srsearch"] == ["haswbstatement:P2671=/g/test"]
    assert parse_qs(second.args[0])["ids"] == ["Q42"]
    with pytest.raises(SupplyBlocked, match="WIKIDATA_REQUEST_BUDGET"):
        client.find_topic("/m/test")
    assert client._request.call_count == 2


def test_ambiguous_reverse_lookup_does_not_fetch_detail():
    client = ExploreWikidataClient("fixture@example.com")
    client._request = Mock(return_value={"query": {
        "searchinfo": {"totalhits": 2},
        "search": [{"ns": 0, "title": "Q1"}, {"ns": 0, "title": "Q2"}],
    }})
    assert client.find_topic("/m/test") is None
    client._request.assert_called_once()


def test_class_and_identity_binding_and_clean_mismatch():
    topic = Topic("/m/example", "Fixture Coat", "Garment", "rising", 1, 20)
    data = entity(
        topic.title, "Q123", "P646", topic.topic_id,
        P279=[item_claim("P279", "Q11460")],
    )
    good, client = resolver("FASHION", data)
    result = good.resolve(topic, "FASHION")
    assert result.entity_key == "wikidata:Q123"
    assert result.child == "의류"
    client.find_topic.assert_called_once_with(topic.topic_id)
    data["claims"]["P646"] = [external("P646", "/m/other")]
    bad, _ = resolver("FASHION", data)
    assert bad.resolve(topic, "FASHION") is None


def test_human_and_cross_root_claims_blocked():
    topic = Topic("/m/example", "Fixture Coat", "Garment", "rising", 1, 20)
    for classes in (["Q5"], ["Q11460", "Q746549"]):
        data = entity(
            topic.title, "Q123", "P646", topic.topic_id,
            P31=[item_claim("P31", value) for value in classes],
        )
        adapter, _ = resolver("FASHION", data)
        assert adapter.resolve(topic, "FASHION") is None


def game():
    return {
        "id": 123, "name": "Fixture Quest",
        "url": "https://www.igdb.com/games/fixture-quest",
        "game_type": {"type": "Main Game"},
        "platforms": [{"id": 6, "name": "PC (Microsoft Windows)"}],
        "themes": [{"id": 1, "name": "Action"}],
        "age_ratings": [
            {"organization": {"id": 5, "name": "GRAC"},
             "rating_category": {"id": 24, "rating": "12+"}},
        ],
    }


def test_game_slug_binding_and_existing_age_gate():
    topic = Topic("/g/example", "Fixture Quest", "Video game", "rising", 1, 20)
    data = entity(
        topic.title, "Q123", "P2671", topic.topic_id,
        P31=[item_claim("P31", "Q7889")],
        P5794=[external("P5794", "fixture-quest")],
    )
    row = game()
    lookup = Mock(return_value=[row])
    adapter, _ = resolver("GAME", data, lookup)
    result = adapter.resolve(topic, "GAME")
    assert result.entity_key == "igdb:123"
    assert result.child == "PC 게임"
    lookup.assert_called_once_with("games", game_slug_query("fixture-quest"))
    row["age_ratings"] = []
    adapter, _ = resolver("GAME", data, lookup)
    assert adapter.resolve(topic, "GAME") is None
    row = game()
    row["url"] = "https://www.igdb.com/games/other"
    adapter, _ = resolver("GAME", data, Mock(return_value=[row]))
    assert adapter.resolve(topic, "GAME") is None


def test_slug_query_scope_and_injection_block():
    with pytest.raises(SupplyBlocked, match="EXPLORE_GAME_SLUG_INVALID"):
        game_slug_query('bad"; fields *;')
    query = game_slug_query("fixture-quest")
    legacy = IgdbClient("fixture", "fixture", opener=Mock())
    with pytest.raises(IgdbClientError, match="IGDB_QUERY_NOT_ALLOWED"):
        legacy.query("games", query)
    explore = IgdbClient("fixture", "fixture", explore_only=True, opener=Mock())
    with pytest.raises(IgdbClientError, match="IGDB_QUERY_NOT_ALLOWED"):
        explore.query("games", "fields *;")


def test_numeric_game_id_qualifier_is_rechecked():
    topic = Topic("/g/example", "Fixture Quest", "Video game", "rising", 1, 20)
    claim = external("P5794", "fixture-quest")
    claim["qualifiers"] = {"P9043": [external("P9043", "123")["mainsnak"]]}
    data = entity(
        topic.title, "Q123", "P2671", topic.topic_id,
        P31=[item_claim("P31", "Q7889")],
        P5794=[claim],
    )
    adapter, _ = resolver("GAME", data, Mock(return_value=[game()]))
    assert adapter.resolve(topic, "GAME").entity_key == "igdb:123"
    claim["qualifiers"]["P9043"] = [external("P9043", "124")["mainsnak"]]
    adapter, _ = resolver("GAME", data, Mock(return_value=[game()]))
    assert adapter.resolve(topic, "GAME") is None
