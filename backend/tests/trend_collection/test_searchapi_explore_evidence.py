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
    assert parse_qs(second.args[0])["props"] == ["labels|aliases|claims"]
    assert "sitefilter" not in parse_qs(second.args[0])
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


@pytest.mark.parametrize("root,kind,cls,child", [
    ("IT_DIGITAL", "Semiconductor device", "Q175805", "PC·하드웨어"),
    ("ENTERTAINMENT", "TV program", "Q15416", "기타"),
    ("ENTERTAINMENT", "Film", "Q11424", "영화"),
    ("ENTERTAINMENT", "Album", "Q482994", "음악"),
    ("ENTERTAINMENT", "Song", "Q7366", "음악"),
    ("ENTERTAINMENT", "Webtoon", "Q7978994", "웹툰·애니메이션"),
    ("ENTERTAINMENT", "Anime television series", "Q63952888", "웹툰·애니메이션"),
    ("BEAUTY", "Skin care product", "Q117207471", "스킨케어"),
    ("BEAUTY", "Lipstick", "Q184191", "메이크업"),
    ("BEAUTY", "Hair care product", "Q50430027", "헤어"),
    ("BEAUTY", "Nail polish", "Q223807", "네일"),
])
def test_expanded_types_require_direct_matching_evidence(root, kind, cls, child):
    topic = Topic("/m/example", "Fixture Subject", kind, "top", 1, 100)
    data = entity(
        topic.title, "Q123", "P646", topic.topic_id,
        P31=[item_claim("P31", cls)],
    )
    good, client = resolver(root, data)
    assert good.resolve(topic, root).child == child
    client.find_topic.assert_called_once_with(topic.topic_id)
    data["claims"]["P31"].append(item_claim("P31", "Q5"))
    bad, _ = resolver(root, data)
    assert bad.resolve(topic, root) is None


@pytest.mark.parametrize("root,kind,industry", [
    ("IT_DIGITAL", "Consumer electronics company", "Q5358497"),
    ("BEAUTY", "Retail company", "Q12752882"),
    ("BEAUTY", "Cosmetics brand", "Q12752882"),
])
def test_specialist_requires_specific_industry(root, kind, industry):
    topic = Topic("/m/example", "Fixture Company", kind, "top", 1, 100)
    data = entity(
        topic.title, "Q123", "P646", topic.topic_id,
        P31=[item_claim("P31", "Q783794")],
        P452=[item_claim("P452", industry)],
    )
    good, _ = resolver(root, data)
    assert good.resolve(topic, root).child == "기타"
    for industries in ([], ["Q123456"], [industry, "Q123456"]):
        data["claims"]["P452"] = [
            item_claim("P452", value) for value in industries
        ]
        bad, _ = resolver(root, data)
        assert bad.resolve(topic, root) is None
    qualified = item_claim("P452", industry)
    qualified["qualifiers"] = {"P582": []}
    data["claims"]["P452"] = [qualified]
    bad, _ = resolver(root, data)
    assert bad.resolve(topic, root) is None


def test_generic_work_and_adult_genre_not_eligible():
    topic = Topic("/m/example", "Album", "Album", "top", 1, 100)
    adapter, client = resolver("ENTERTAINMENT", {})
    assert adapter.resolve(topic, "ENTERTAINMENT") is None
    client.find_topic.assert_not_called()

    film = Topic("/m/example", "Fixture Film", "Film", "top", 1, 100)
    data = entity(
        film.title, "Q123", "P646", film.topic_id,
        P31=[item_claim("P31", "Q11424")],
        P136=[item_claim("P136", "Q185529")],
    )
    bad, _ = resolver("ENTERTAINMENT", data)
    assert bad.resolve(film, "ENTERTAINMENT") is None


def test_semiconductor_exact_concept_not_a_generic_topic_bypass():
    topic = Topic("/m/example", "Semiconductor", "Topic", "rising", 1, 20)
    data = entity(topic.title, "Q11456", "P646", topic.topic_id)
    good, _ = resolver("IT_DIGITAL", data)
    assert good.resolve(topic, "IT_DIGITAL").child == "PC·하드웨어"
    data["id"] = "Q123"
    bad, _ = resolver("IT_DIGITAL", data)
    assert bad.resolve(topic, "IT_DIGITAL") is None

    unknown = Topic("/m/example", "Unclassified", "Topic", "rising", 1, 20)
    bad, client = resolver("IT_DIGITAL", data)
    assert bad.resolve(unknown, "IT_DIGITAL") is None
    client.find_topic.assert_not_called()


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


@pytest.mark.parametrize("root,title,kind,classes,child", [
    ("FOOD", "Sundubu-jjigae", "Dish",
     ["Q41415", "Q2095", "Q11559422", "Q1062483"], "한식"),
    ("FOOD", "Fixture Soup", "Dish", ["Q41415", "Q2095"], "기타"),
    ("FASHION", "Fixture Boot", "Shoe", ["Q161928"], "신발"),
    ("FASHION", "Fixture Coat", "Garment", ["Q4388799"], "의류"),
])
def test_known_direct_class_expansion(root, title, kind, classes, child):
    topic = Topic("/m/example", title, kind, "rising", 1, 20)
    data = entity(
        topic.title, "Q123", "P646", topic.topic_id,
        P279=[item_claim("P279", value) for value in classes],
    )
    good, client = resolver(root, data)
    assert good.resolve(topic, root).child == child
    if root == "FOOD":
        client.find_topic.assert_called_once_with(
            topic.topic_id, include_food_sitelinks=True,
        )
    else:
        client.find_topic.assert_called_once_with(topic.topic_id)
    for extra in ("Q123456789", "Q5"):
        data["claims"]["P279"] = [
            item_claim("P279", value) for value in [*classes, extra]
        ]
        bad, _ = resolver(root, data)
        assert bad.resolve(topic, root) is None


def test_portal_recovery_requires_direct_unqualified_specific_type():
    topic = Topic("/m/example", "Fixture Portal", "Web site", "top", 1, 100)
    data = entity(
        topic.title, "Q123", "P646", topic.topic_id,
        P31=[item_claim("P31", "Q186165")],
    )
    good, _ = resolver("IT_DIGITAL", data)
    assert good.resolve(topic, "IT_DIGITAL").child == "플랫폼·서비스"
    for classes in ([], ["Q35127"], ["Q186165", "Q5"],
                    ["Q186165", "Q123456"]):
        data["claims"]["P31"] = [
            item_claim("P31", value) for value in classes
        ]
        bad, _ = resolver("IT_DIGITAL", data)
        assert bad.resolve(topic, "IT_DIGITAL") is None
    qualified = item_claim("P31", "Q186165")
    qualified["qualifiers"] = {"P582": []}
    data["claims"]["P31"] = [qualified]
    bad, _ = resolver("IT_DIGITAL", data)
    assert bad.resolve(topic, "IT_DIGITAL") is None


def test_diagnostic_breakdowns_for_mapping_and_game_binding():
    topic = Topic("/m/example", "Fixture Coat", "Garment", "rising", 1, 20)
    data = entity(
        topic.title, "Q123", "P646", topic.topic_id,
        P279=[item_claim("P279", "Q123456789")],
    )
    adapter, _ = resolver("FASHION", data)
    assert adapter.resolve(topic, "FASHION") is None
    assert adapter.diagnostics.category_rejected == 1
    assert adapter.diagnostics.category_mapping_unknown == 1
    game_topic = Topic("/m/game", "Fixture Quest", "Video game", "top", 1, 100)
    game_data = entity(
        game_topic.title, "Q123", "P646", game_topic.topic_id,
        P31=[item_claim("P31", "Q7889")],
    )
    igdb = Mock()
    adapter, _ = resolver("GAME", game_data, igdb)
    assert adapter.resolve(game_topic, "GAME") is None
    assert adapter.diagnostics.game_policy_rejected == 1
    assert adapter.diagnostics.game_binding_rejected == 1
    igdb.assert_not_called()


def test_r14_food_detail_uses_same_two_requests():
    client = ExploreWikidataClient("fixture@example.com")
    client._request = Mock(side_effect=[
        {"query": {
            "searchinfo": {"totalhits": 1},
            "search": [{"ns": 0, "title": "Q42"}],
        }},
        {"entities": {"Q42": {"id": "Q42", "type": "item"}}},
    ])
    assert client.find_topic("/m/food", include_food_sitelinks=True)["id"] == "Q42"
    first, second = client._request.call_args_list
    assert parse_qs(first.args[0])["srsearch"] == ["haswbstatement:P646=/m/food"]
    params = parse_qs(second.args[0])
    assert params["props"] == ["labels|aliases|claims|sitelinks"]
    assert params["sitefilter"] == ["kowiki|enwiki"]
    assert params["maxlag"] == ["5"]
    with pytest.raises(SupplyBlocked, match="WIKIDATA_REQUEST_BUDGET"):
        client.find_topic("/m/other", include_food_sitelinks=True)
    assert client._request.call_count == 2


def r14_food_fixture():
    topic = Topic("/m/fixture", "Fixture-kimchi", "Food", "rising", 1, 20)
    data = entity(
        "fixturekimchi", "Q123", "P646", topic.topic_id,
        P279=[item_claim("P279", "Q141898")],
    )
    data["sitelinks"] = {
        "enwiki": {"site": "enwiki", "title": topic.title},
    }
    return topic, data


def test_r14_food_sitelink_and_direct_parent_proof():
    topic, data = r14_food_fixture()
    good, client = resolver("FOOD", data)
    matched = good.resolve(topic, "FOOD")
    assert matched.child == "기타"
    assert matched.entity_key == "wikidata:Q123"
    client.find_topic.assert_called_once_with(
        topic.topic_id, include_food_sitelinks=True,
    )
    data["labels"]["en"]["value"] = topic.title
    legacy_name, _ = resolver("FOOD", data)
    assert legacy_name.resolve(topic, "FOOD").digest != matched.digest


@pytest.mark.parametrize("case", [
    "missing", "wrong_site", "wrong_title", "malformed", "foreign_site",
    "wrong_id", "qualified_id", "unknown_class", "human", "cross_root",
    "qualified_parent", "instance_only", "class_itself",
])
def test_r14_food_sitelink_and_direct_parent_fail_closed(case):
    topic, data = r14_food_fixture()
    claims = data["claims"]
    if case == "missing":
        del data["sitelinks"]
    elif case == "wrong_site":
        data["sitelinks"]["enwiki"]["site"] = "kowiki"
    elif case == "wrong_title":
        data["sitelinks"]["enwiki"]["title"] = "Fixture kimchi"
    elif case == "malformed":
        data["sitelinks"] = [topic.title]
    elif case == "foreign_site":
        data["sitelinks"] = {
            "dewiki": {"site": "dewiki", "title": topic.title},
        }
    elif case == "wrong_id":
        claims["P646"] = [external("P646", "/m/other")]
    elif case == "qualified_id":
        claims["P646"][0]["qualifiers"] = {"P582": []}
    elif case == "unknown_class":
        claims["P279"].append(item_claim("P279", "Q123456789"))
    elif case == "human":
        claims["P31"] = [item_claim("P31", "Q5")]
    elif case == "cross_root":
        claims["P279"].append(item_claim("P279", "Q11460"))
    elif case == "qualified_parent":
        claims["P279"][0]["qualifiers"] = {"P582": []}
    elif case == "instance_only":
        claims["P31"] = [item_claim("P31", "Q141898")]
        del claims["P279"]
    elif case == "class_itself":
        data["id"] = "Q141898"
    bad, _ = resolver("FOOD", data)
    assert bad.resolve(topic, "FOOD") is None


def test_r14_sitelinks_never_expand_other_roots():
    topic = Topic("/m/fixture", "Fixture Coat", "Garment", "top", 1, 100)
    data = entity(
        "Another name", "Q123", "P646", topic.topic_id,
        P279=[item_claim("P279", "Q11460")],
    )
    data["sitelinks"] = {
        "enwiki": {"site": "enwiki", "title": topic.title},
    }
    bad, client = resolver("FASHION", data)
    assert bad.resolve(topic, "FASHION") is None
    client.find_topic.assert_called_once_with(topic.topic_id)
