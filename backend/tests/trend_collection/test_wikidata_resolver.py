"""Reconstructed CC0 facts from source preflight; no live calls."""

import json
from email.message import Message
from io import BytesIO
from unittest.mock import Mock
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit

import pytest

from app.trend_collection.interest_evidence import EvidenceRequest
from app.trend_collection.supply_adapter import SupplyBlocked
from app.trend_collection.wikidata_client import (
    MAX_BYTES,
    WikidataClient,
)
from app.trend_collection.wikidata_resolver import BINDING, WikidataResolver


def entity(title, qid, types, parents=(), genres=()):
    def statement(prop, value):
        return {
            "rank": "normal",
            "mainsnak": {
                "property": prop, "datatype": "wikibase-item", "snaktype": "value",
                "datavalue": {
                    "type": "wikibase-entityid",
                    "value": {"entity-type": "item", "id": value},
                },
            },
        }

    return {"success": 1, "entities": {qid: {
        "id": qid, "type": "item",
        "sitelinks": {"kowiki": {"site": "kowiki", "title": title}},
        "claims": {
            prop: [statement(prop, value) for value in values]
            for prop, values in (
                ("P31", types), ("P279", parents), ("P136", genres),
            )
        },
    }}}


CASES = [
    ("100일의 거짓말", "Q138003793", ["Q5398426"], [],
     ["Q22025254", "Q20664331", "Q3038946", "Q343782"],
     ("ENTERTAINMENT", "드라마")),
    ("1박 2일", "Q483963", ["Q15416"], [], ["Q182415"],
     ("ENTERTAINMENT", "예능")),
    ("어벤져스: 둠스데이", "Q113244839", ["Q18011172"], [],
     ["Q471839", "Q188473", "Q319221", "Q1535153"], ("ENTERTAINMENT", "영화")),
    ("욕망의 덫", "Q140423087", ["Q5398426"], [], [],
     ("ENTERTAINMENT", "기타")),
    ("불닭볶음면", "Q16726460", ["Q2519914", "Q16323605"],
     ["Q1051265", "Q138528332"], [], ("FOOD", "식품·음료")),
    ("샤넬 넘버5", "Q820507", ["Q131746"], [], [], ("BEAUTY", "향수")),
]


def resolve(payload, query, pairs=BINDING.category_pairs):
    client = Mock()
    client.get_entity.return_value = payload
    match = WikidataResolver(client).resolve(EvidenceRequest(query, pairs))
    client.get_entity.assert_called_once_with(query)
    return match


@pytest.mark.parametrize("title,qid,types,parents,genres,pair", CASES)
def test_preflight_reconstructed_facts(title, qid, types, parents, genres, pair):
    payload = entity(title, qid, types, parents, genres)
    payload["entities"][qid]["labels"] = {"ko": {"value": "다른 표기"}}
    match = resolve(payload, title)
    assert (match.parent_code, match.child_name) == pair
    assert len(match.evidence_ref) == 64


def test_missing_and_wrong_title_are_clean_misses():
    assert resolve({"success": 1, "entities": {"-1": {"missing": ""}}},
                   "샤넬 향수") is None
    assert resolve(entity("샤넬 넘버5", "Q820507", ["Q131746"]),
                   "샤넬 향수") is None


@pytest.mark.parametrize("types,parents,genres", [
    (["Q5398426", "Q131746"], [], []),
    (["Q5398426"], [], ["Q3038946", "Q182415"]),
    (["Q5398426", "Q999"], [], []),
    (["Q2519914"], [], []),
    (["Q16323605"], [], []),
    (["Q131746"], ["Q1051265"], []),
])
def test_conflicting_or_insufficient_facts(types, parents, genres):
    assert resolve(entity("주제", "Q123", types, parents, genres), "주제") is None


def test_disallowed_pair_does_not_change_category():
    payload = entity("작품", "Q123", ["Q5398426"])
    assert resolve(payload, "작품", (("ENTERTAINMENT", "드라마"),)) is None


def test_fingerprint_order_stable_but_changed_facts_detected():
    first = entity("작품", "Q123", ["Q5398426"], [], ["Q3038946", "Q999"])
    second = entity("작품", "Q123", ["Q5398426"], [], ["Q999", "Q3038946"])
    third = entity("작품", "Q123", ["Q5398426"], [], ["Q3038946", "Q998"])
    assert resolve(first, "작품") == resolve(second, "작품")
    assert resolve(first, "작품") != resolve(third, "작품")


def test_malformed_claim_blocks_instead_of_fallback():
    payload = entity("작품", "Q123", ["Q5398426"])
    payload["entities"]["Q123"]["claims"]["P31"] = [{}]
    with pytest.raises(SupplyBlocked, match="WIKIDATA_RESPONSE_INVALID"):
        resolve(payload, "작품")


class Response(BytesIO):
    status = 200

    def __init__(self, data):
        super().__init__(data)
        self.headers = Message()
        self.headers["Content-Type"] = "application/json"


def client_for(data):
    opener = Mock()
    opener.open.return_value = Response(data)
    return WikidataClient("test@example.org", opener=opener), opener


def test_client_fixed_request_and_budget():
    client, opener = client_for(b'{"success":1,"entities":{}}')
    client.get_entity("어벤져스: 둠스데이")
    request = opener.open.call_args.args[0]
    parts = urlsplit(request.full_url)
    params = parse_qs(parts.query)
    assert (parts.scheme, parts.netloc, parts.path) == (
        "https", "www.wikidata.org", "/w/api.php",
    )
    assert params["titles"] == ["어벤져스: 둠스데이"]
    assert params["maxlag"] == ["5"]
    assert params["action"] == ["wbgetentities"]
    assert params["sites"] == ["kowiki"]
    assert "test@example.org" in request.get_header("User-agent")
    with pytest.raises(SupplyBlocked, match="WIKIDATA_REQUEST_BUDGET"):
        client.get_entity("다른 제목")
    opener.open.assert_called_once()


@pytest.mark.parametrize("data,code", [
    (b'{"error":{"code":"maxlag"}}', "WIKIDATA_MAXLAG"),
    (b'{"error":{"code":"badvalue"}}', "WIKIDATA_API_ERROR"),
    (b'{"success":1,"success":1}', "WIKIDATA_INVALID_JSON"),
    (b'not json', "WIKIDATA_INVALID_JSON"),
    (b"x" * (MAX_BYTES + 1), "WIKIDATA_RESPONSE_TOO_LARGE"),
])
def test_client_error_consumes_budget(data, code):
    client, opener = client_for(data)
    with pytest.raises(SupplyBlocked, match=code):
        client.get_entity("작품")
    with pytest.raises(SupplyBlocked, match="WIKIDATA_REQUEST_BUDGET"):
        client.get_entity("작품")
    opener.open.assert_called_once()


@pytest.mark.parametrize("status", [401, 403, 429, 503])
def test_http_errors_are_not_clean_misses(status):
    client, opener = client_for(b"")
    opener.open.side_effect = HTTPError("https://example.org", status, "", {}, None)
    with pytest.raises(SupplyBlocked, match=f"WIKIDATA_HTTP_{status}"):
        client.get_entity("작품")
    opener.open.assert_called_once()


def test_timeout_and_batch_input():
    client, opener = client_for(b"")
    with pytest.raises(SupplyBlocked, match="WIKIDATA_TITLE_INVALID"):
        client.get_entity("작품|다른 작품")
    opener.open.assert_not_called()
    opener.open.side_effect = TimeoutError()
    with pytest.raises(SupplyBlocked, match="WIKIDATA_TIMEOUT"):
        client.get_entity("작품")
    opener.open.assert_called_once()


def test_json_round_trip_keeps_fingerprint():
    payload = entity("작품", "Q123", ["Q5398426"])
    assert resolve(payload, "작품") == resolve(
        json.loads(json.dumps(payload)), "작품",
    )
