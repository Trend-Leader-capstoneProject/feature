"""Exact-title, bounded Wikidata classification; staging only."""

import json
import re
from hashlib import sha256
from unicodedata import normalize

from app.trend_collection.interest_evidence import (
    EvidenceBinding,
    EvidenceMatch,
    EvidenceRequest,
)
from app.trend_collection.supply_adapter import SupplyBlocked
from app.trend_collection.wikidata_client import WikidataClient, valid_title

BINDING = EvidenceBinding("wikidata", "wikidata-evidence-1", (
    ("BEAUTY", "향수"),
    ("ENTERTAINMENT", "기타"),
    ("ENTERTAINMENT", "드라마"),
    ("ENTERTAINMENT", "영화"),
    ("ENTERTAINMENT", "예능"),
    ("FOOD", "식품·음료"),
))
# Direct, property-specific mappings only. No graph traversal.
TV = frozenset({"Q5398426", "Q15416"})
FILM = "Q18011172"
PERFUME = "Q131746"
FOOD_BRAND = "Q16323605"
BRAND = "Q2519914"
NOODLES = "Q1051265"
DRAMA = "Q3038946"
REALITY = "Q182415"


def _invalid():
    raise SupplyBlocked("WIKIDATA_RESPONSE_INVALID")


def _qid(value):
    return type(value) is str and re.fullmatch(r"Q[1-9][0-9]*", value) is not None


def _title(value):
    return " ".join(normalize("NFC", value).split())


def _facts(claims, prop):
    """All non-deprecated item claims; unknown values block classification."""
    values = set()
    unknown = False
    statements = claims.get(prop, [])
    if type(statements) is not list:
        _invalid()
    for statement in statements:
        if type(statement) is not dict:
            _invalid()
        rank = statement.get("rank")
        if rank not in ("preferred", "normal", "deprecated"):
            _invalid()
        if rank == "deprecated":
            continue
        snak = statement.get("mainsnak")
        if type(snak) is not dict or snak.get("property") != prop:
            _invalid()
        if snak.get("datatype") != "wikibase-item":
            _invalid()
        if snak.get("snaktype") in ("somevalue", "novalue"):
            unknown = True
            continue
        if snak.get("snaktype") != "value":
            _invalid()
        datavalue = snak.get("datavalue")
        if type(datavalue) is not dict or datavalue.get("type") != (
            "wikibase-entityid"
        ):
            _invalid()
        value = datavalue.get("value")
        if type(value) is not dict or value.get("entity-type") != "item":
            _invalid()
        qid = value.get("id")
        if not _qid(qid):
            _invalid()
        if "numeric-id" in value and (
            type(value["numeric-id"]) is not int
            or str(value["numeric-id"]) != qid[1:]
        ):
            _invalid()
        values.add(qid)
    return values, unknown


def _category(types, parents, genres):
    # Unknown additional instance types may conceal a conflicting identity.
    if not types:
        return None
    if types <= TV and not parents:
        if {DRAMA, REALITY} <= genres:
            return None
        if DRAMA in genres:
            return ("ENTERTAINMENT", "드라마")
        if REALITY in genres:
            return ("ENTERTAINMENT", "예능")
        return ("ENTERTAINMENT", "기타")
    if types == {FILM} and not parents:
        return ("ENTERTAINMENT", "영화")
    if types == {PERFUME} and not parents and not genres:
        return ("BEAUTY", "향수")
    if (
        FOOD_BRAND in types and types <= {FOOD_BRAND, BRAND}
        and NOODLES in parents and not genres
        and not parents.intersection(TV | {FILM, PERFUME, DRAMA, REALITY})
    ):
        return ("FOOD", "식품·음료")
    return None


class WikidataResolver:
    binding = BINDING

    def __init__(self, client: WikidataClient):
        self._client = client

    def resolve(self, request: EvidenceRequest) -> EvidenceMatch | None:
        if (
            type(request) is not EvidenceRequest
            or type(request.category_pairs) is not tuple
            or not request.category_pairs
            or any(
                type(pair) is not tuple or pair not in BINDING.category_pairs
                for pair in request.category_pairs
            )
        ):
            raise SupplyBlocked("WIKIDATA_REQUEST_INVALID")
        if not valid_title(request.query):
            return None
        payload = self._client.get_entity(request.query)
        entities = payload.get("entities")
        if type(entities) is not dict or not entities:
            _invalid()
        if len(entities) != 1:
            # A single-title request must not silently accept a batch response.
            _invalid()
        qid, entity = next(iter(entities.items()))
        if type(entity) is not dict:
            _invalid()
        if "missing" in entity:
            if qid != "-1" or entity["missing"] != "":
                _invalid()
            return None
        if not _qid(qid) or entity.get("id") != qid or (
            entity.get("type") != "item"
        ):
            _invalid()
        links = entity.get("sitelinks")
        claims = entity.get("claims")
        # Wikibase can serialize empty maps as empty arrays.
        if links == []:
            links = {}
        if claims == []:
            claims = {}
        if type(links) is not dict or type(claims) is not dict:
            _invalid()
        if "kowiki" not in links:
            return None
        link = links["kowiki"]
        if type(link) is not dict or link.get("site") != "kowiki" or (
            not valid_title(link.get("title"))
        ):
            _invalid()
        if _title(link["title"]) != _title(request.query):
            return None
        types, unknown_type = _facts(claims, "P31")
        parents, unknown_parent = _facts(claims, "P279")
        genres, unknown_genre = _facts(claims, "P136")
        if unknown_type or unknown_parent or unknown_genre:
            return None
        pair = _category(types, parents, genres)
        if pair is None or pair not in request.category_pairs:
            return None
        fingerprint = {
            "source": BINDING.source_id, "policy": BINDING.policy_version,
            "query": request.query, "qid": qid, "sitelink": _title(link["title"]),
            "P31": sorted(types), "P279": sorted(parents), "P136": sorted(genres),
            "category": pair,
        }
        digest = sha256(json.dumps(
            fingerprint, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
        ).encode("utf-8")).hexdigest()
        return EvidenceMatch(request.query, *pair, digest)
