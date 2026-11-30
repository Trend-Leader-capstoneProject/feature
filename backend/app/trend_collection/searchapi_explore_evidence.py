"""Explore entity bindings, not publication authorization or persistence."""

import json
import re
from hashlib import sha256
from unicodedata import normalize

from app.trend_collection.igdb_adapter import GAME_FIELDS
from app.trend_collection.searchapi_explore import Topic, classify_topic
from app.trend_collection.searchapi_explore_adapter import (
    MAX_EVIDENCE_ATTEMPTS,
    SubjectEvidence,
    game_evidence,
)
from app.trend_collection.supply_adapter import SupplyBlocked
from app.trend_collection.wikidata_resolver import _category, _facts

MAX_GAME_LOOKUPS = 5
_QID = re.compile(r"Q[1-9][0-9]{0,19}\Z")
_SLUG = re.compile(r"[a-z0-9][a-z0-9-]{0,254}\Z")
_MID = re.compile(r"/[mg]/[A-Za-z0-9_]{1,96}\Z")

# Fixed verified Wikidata entity or direct class IDs, no graph traversal.
# Generic class itself is not automatically a publishable subject.
_EXACT = {
    "Q11660": ("IT_DIGITAL", "인공지능"),  # artificial intelligence
    "Q4439": ("IT_DIGITAL", "PC·하드웨어"),  # hard disk
    "Q131746": ("BEAUTY", "향수"),  # perfume
    "Q131207": ("BEAUTY", "기타"),  # cosmetics
    "Q22676": ("FASHION", "신발"),  # shoe
}
_CLASSES = {
    "Q11460": ("FASHION", "의류"),  # clothing
    "Q22676": ("FASHION", "신발"),  # shoe
    "Q746549": ("FOOD", "기타"),  # dish
    "Q19861951": ("FOOD", "기타"),  # type of food or dish
    "Q2095": ("FOOD", "기타"),  # food
    "Q40050": ("FOOD", "식품·음료"),  # drink
    "Q17517": ("IT_DIGITAL", "모바일·스마트폰"),  # mobile phone
    "Q620615": ("IT_DIGITAL", "소프트웨어·앱"),  # mobile app
    "Q131746": ("BEAUTY", "향수"),  # perfume
    "Q131207": ("BEAUTY", "기타"),  # cosmetics
}


def _key(value):
    return " ".join(normalize("NFC", value).casefold().split())


def _digest(value):
    return sha256(json.dumps(
        value, sort_keys=True, ensure_ascii=False, separators=(",", ":"),
    ).encode()).hexdigest()


def _external_claims(claims, prop):
    """Return active exact external-ID values with their qualifiers."""
    rows = claims.get(prop, [])
    if type(rows) is not list or len(rows) > 100:
        raise SupplyBlocked("EXPLORE_ENTITY_CLAIMS_INVALID")
    values = []
    for row in rows:
        if type(row) is not dict or row.get("rank") not in {
            "normal", "preferred", "deprecated",
        }:
            raise SupplyBlocked("EXPLORE_ENTITY_CLAIMS_INVALID")
        if row["rank"] == "deprecated":
            continue
        qualifiers = row.get("qualifiers", {})
        if type(qualifiers) is not dict:
            raise SupplyBlocked("EXPLORE_ENTITY_CLAIMS_INVALID")
        snak = row.get("mainsnak")
        if (type(snak) is not dict or snak.get("property") != prop
                or snak.get("datatype") != "external-id"):
            raise SupplyBlocked("EXPLORE_ENTITY_CLAIMS_INVALID")
        if snak.get("snaktype") != "value":
            return []
        data = snak.get("datavalue")
        if (type(data) is not dict or data.get("type") != "string"
                or type(data.get("value")) is not str):
            raise SupplyBlocked("EXPLORE_ENTITY_CLAIMS_INVALID")
        values.append((data["value"], qualifiers))
    return values


def _external_values(claims, prop):
    return {
        value for value, qualifiers in _external_claims(claims, prop)
        if not qualifiers
    }


def _igdb_binding(claims):
    """P5794 slug, optionally qualified by P9043 numeric game ID."""
    rows = _external_claims(claims, "P5794")
    if not rows:
        return None
    slugs, numeric_ids = set(), set()
    for slug, qualifiers in rows:
        if not _SLUG.fullmatch(slug) or set(qualifiers) - {"P9043"}:
            return None
        slugs.add(slug)
        if "P9043" not in qualifiers:
            continue
        ids = qualifiers["P9043"]
        if type(ids) is not list or len(ids) != 1:
            return None
        snak = ids[0]
        if (type(snak) is not dict or snak.get("property") != "P9043"
                or snak.get("datatype") != "external-id"
                or snak.get("snaktype") != "value"):
            return None
        data = snak.get("datavalue")
        if (type(data) is not dict or data.get("type") != "string"
                or type(data.get("value")) is not str
                or not re.fullmatch(r"[1-9][0-9]{0,19}", data["value"])):
            return None
        numeric_ids.add(int(data["value"]))
    if len(slugs) != 1 or len(numeric_ids) > 1:
        return None
    return next(iter(slugs)), next(iter(numeric_ids), None)


def _name_matches(entity, title):
    # Alias is supplemental to an exact external-ID claim, never sufficient
    # alone. No transliteration, fuzzy name match or translated guesses.
    names = []
    labels = entity.get("labels", {})
    aliases = entity.get("aliases", {})
    if labels == []:
        labels = {}
    if aliases == []:
        aliases = {}
    if type(labels) is not dict or type(aliases) is not dict:
        raise SupplyBlocked("EXPLORE_ENTITY_LABEL_INVALID")
    for lang in ("ko", "en"):
        entries = aliases.get(lang, [])
        if type(entries) is not list or len(entries) > 100:
            raise SupplyBlocked("EXPLORE_ENTITY_LABEL_INVALID")
        entries = entries + ([labels[lang]] if lang in labels else [])
        for entry in entries:
            if (type(entry) is not dict or entry.get("language") != lang
                    or type(entry.get("value")) is not str):
                raise SupplyBlocked("EXPLORE_ENTITY_LABEL_INVALID")
            names.append(entry["value"])
    return any(_key(name) == _key(title) for name in names)


def _bound_entity(topic, entity):
    if type(entity) is not dict or entity.get("type") != "item":
        return None
    qid = entity.get("id")
    if type(qid) is not str or not _QID.fullmatch(qid):
        raise SupplyBlocked("EXPLORE_ENTITY_ID_INVALID")
    claims = entity.get("claims")
    if claims == []:
        return None
    if type(claims) is not dict:
        raise SupplyBlocked("EXPLORE_ENTITY_CLAIMS_INVALID")
    prop = "P646" if topic.topic_id.startswith("/m/") else "P2671"
    if topic.topic_id not in _external_values(claims, prop):
        return None
    if not _name_matches(entity, topic.title):
        return None
    types, unknown_t = _facts(claims, "P31")
    parents, unknown_p = _facts(claims, "P279")
    genres, unknown_g = _facts(claims, "P136")
    if unknown_t or unknown_p or unknown_g or "Q5" in types | parents:
        return None
    return qid, claims, types, parents, genres


def _pair(qid, types, parents, genres, proposal):
    if qid in _EXACT:
        pair = _EXACT[qid]
    else:
        pair = _category(types, parents, genres)
        if pair is None:
            # Require a direct known class. Unknown other classes are not
            # silently treated as approved, and cross-root anchors conflict.
            classes = types | parents
            if not classes or not classes <= _CLASSES.keys():
                return None
            pairs = {_CLASSES[value] for value in classes}
            if len(pairs) != 1:
                return None
            pair = next(iter(pairs))
    if pair == proposal:
        return pair
    if pair == ("FOOD", "기타") and proposal == ("FOOD", "한식"):
        # Specific reviewed Korean-food name rule + independent food identity.
        return proposal
    if proposal == (pair[0], "기타") and pair[1] in {"드라마", "예능"}:
        return pair
    return None


def game_slug_query(slug):
    if type(slug) is not str or not _SLUG.fullmatch(slug):
        raise SupplyBlocked("EXPLORE_GAME_SLUG_INVALID")
    return f'fields {GAME_FIELDS}; where slug = "{slug}"; limit 2;'


class ExploreEvidenceResolver:
    """Role-local resolver for a single root; injected fixed provider clients.

    Production registry/profile binding is intentionally not established here.
    A Wikidata factory must create a fresh ExploreWikidataClient per attempt.
    """

    def __init__(self, root, *, wikidata_factory, igdb_query=None):
        self._root = root
        self._wikidata_factory = wikidata_factory
        self._igdb_query = igdb_query
        self._attempts = 0
        self._game_lookups = 0

    def resolve(self, topic, root):
        if (type(topic) is not Topic or root != self._root
                or not _MID.fullmatch(topic.topic_id)):
            raise SupplyBlocked("EXPLORE_EVIDENCE_REQUEST_INVALID")
        proposal = classify_topic(topic, root=root).category
        if proposal is None:
            return None
        if self._attempts >= MAX_EVIDENCE_ATTEMPTS:
            raise SupplyBlocked("EXPLORE_EVIDENCE_BUDGET")
        self._attempts += 1
        entity = self._wikidata_factory().find_topic(topic.topic_id)
        if entity is None:
            return None
        binding = _bound_entity(topic, entity)
        if binding is None:
            return None
        qid, claims, types, parents, genres = binding
        proof = {
            "topic_id": topic.topic_id, "qid": qid,
            "types": sorted(types), "parents": sorted(parents),
            "genres": sorted(genres),
        }
        if root == "GAME":
            if types != {"Q7889"} or parents or self._igdb_query is None:
                return None
            game_binding = _igdb_binding(claims)
            if game_binding is None or self._game_lookups >= MAX_GAME_LOOKUPS:
                return None
            slug, expected_numeric_id = game_binding
            self._game_lookups += 1
            rows = self._igdb_query("games", game_slug_query(slug))
            if (type(rows) is not list or len(rows) != 1
                    or type(rows[0]) is not dict
                    or rows[0].get("url") != f"https://www.igdb.com/games/{slug}"):
                return None
            if (expected_numeric_id is not None
                    and rows[0].get("id") != expected_numeric_id):
                return None
            game = game_evidence(topic, rows, expected_id=rows[0].get("id"))
            if game is None:
                return None
            proof.update({
                "slug": slug, "qualified_game_id": expected_numeric_id,
                "game_evidence": game.digest,
            })
            return SubjectEvidence(
                topic.topic_id, topic.title, topic.kind, root, game.child,
                game.entity_key, _digest(proof),
            )
        pair = _pair(qid, types, parents, genres, proposal)
        if pair is None:
            return None
        proof["category"] = pair
        return SubjectEvidence(
            topic.topic_id, topic.title, topic.kind, *pair,
            f"wikidata:{qid}", _digest(proof),
        )
