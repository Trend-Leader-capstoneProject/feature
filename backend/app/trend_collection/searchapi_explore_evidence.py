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
from app.trend_collection.searchapi_explore_diagnostics import ExploreDiagnostics
from app.trend_collection.supply_adapter import SupplyBlocked
from app.trend_collection.wikidata_client import WikidataRateLimited, valid_title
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
    "Q11456": ("IT_DIGITAL", "PC·하드웨어"),  # semiconductor
    "Q131746": ("BEAUTY", "향수"),  # perfume
    "Q131207": ("BEAUTY", "기타"),  # cosmetics
    "Q22676": ("FASHION", "신발"),  # shoe
}
_CLASSES = {
    "Q11460": ("FASHION", "의류"),  # clothing
    "Q22676": ("FASHION", "신발"),  # shoe
    "Q161928": ("FASHION", "신발"),  # footwear
    "Q4388799": ("FASHION", "의류"),  # outerwear
    "Q41415": ("FOOD", "기타"),  # soup
    "Q11559422": ("FOOD", "기타"),  # seafood dish
    "Q1062483": ("FOOD", "기타"),  # jjigae
    "Q746549": ("FOOD", "기타"),  # dish
    "Q19861951": ("FOOD", "기타"),  # type of food or dish
    "Q2095": ("FOOD", "기타"),  # food
    "Q40050": ("FOOD", "식품·음료"),  # drink
    "Q17517": ("IT_DIGITAL", "모바일·스마트폰"),  # mobile phone
    "Q620615": ("IT_DIGITAL", "소프트웨어·앱"),  # mobile app
    "Q175805": ("IT_DIGITAL", "PC·하드웨어"),  # semiconductor device
    "Q131746": ("BEAUTY", "향수"),  # perfume
    "Q131207": ("BEAUTY", "기타"),  # cosmetics
    "Q117207471": ("BEAUTY", "스킨케어"),  # skin care product
    "Q184191": ("BEAUTY", "메이크업"),  # lipstick
    "Q324120": ("BEAUTY", "메이크업"),  # mascara
    "Q50430027": ("BEAUTY", "헤어"),  # hair care product
    "Q223807": ("BEAUTY", "네일"),  # nail polish
}
# EXP-R02: concrete works need direct instance-of evidence, not merely
# subclass-of or an ambiguous title. Q18011172 (film project) remains in
# the existing resolver; Q11424 is the distinct film class.
_WORK_CLASSES = {
    "Q11424": ("ENTERTAINMENT", "영화"),  # film
    "Q482994": ("ENTERTAINMENT", "음악"),  # album
    "Q7366": ("ENTERTAINMENT", "음악"),  # song
    "Q581714": ("ENTERTAINMENT", "웹툰·애니메이션"),  # animated series
    "Q63952888": ("ENTERTAINMENT", "웹툰·애니메이션"),  # anime TV series
    "Q7978994": ("ENTERTAINMENT", "웹툰·애니메이션"),  # webtoon
}
# Explicit adult class/genre anchors; this is not a comprehensive rating
# system. Existing GAME rating requirements are unchanged.
_ADULT_WORK = frozenset({
    "Q185529", "Q22893848", "Q599558", "Q2275499", "Q16254232",
    "Q172067", "Q136926229", "Q291", "Q181001",
})
_BUSINESS_CLASSES = frozenset({
    "Q783794",  # company
    "Q4830453",  # business
    "Q6881511",  # enterprise
    "Q891723",  # public company
    "Q18388277",  # technology company
    "Q1058914",  # software company
    "Q431289",  # brand
})
_ORGANIZATION = "Q43229"
_INDUSTRY_CLASSES = {
    "Q5358497": ("IT_DIGITAL", "기타"),  # electronics industry
    "Q132898730": ("IT_DIGITAL", "기타"),  # computer hardware industry
    "Q73768396": ("IT_DIGITAL", "기타"),  # consumer electronics industry
    "Q880371": ("IT_DIGITAL", "기타"),  # software industry
    "Q2986369": ("IT_DIGITAL", "기타"),  # semiconductor industry
    "Q12752882": ("BEAUTY", "기타"),  # cosmetics industry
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


def _food_sitelink_match(entity, title):
    # Only the already-bound item's own ko/en sitelinks may support its name.
    links = entity.get("sitelinks", {})
    if links == []:
        links = {}
    if type(links) is not dict or set(links) - {"kowiki", "enwiki"}:
        return None
    matches = []
    for site in ("kowiki", "enwiki"):
        if site not in links:
            continue
        link = links[site]
        if (type(link) is not dict or link.get("site") != site
                or not valid_title(link.get("title"))
                or not link["title"].isprintable()):
            return None
        if _key(link["title"]) == _key(title):
            matches.append({"site": site, "title": link["title"]})
    return matches[0] if matches else None


def _bound_entity(topic, entity, diagnostics=None, *, food_sitelinks=False):
    diagnostics = diagnostics or ExploreDiagnostics()
    if type(entity) is not dict or entity.get("type") != "item":
        diagnostics.identity_rejected += 1
        diagnostics.identity_invalid_entity += 1
        return None
    qid = entity.get("id")
    if type(qid) is not str or not _QID.fullmatch(qid):
        raise SupplyBlocked("EXPLORE_ENTITY_ID_INVALID")
    claims = entity.get("claims")
    if claims == []:
        diagnostics.identity_rejected += 1
        diagnostics.identity_invalid_entity += 1
        return None
    if type(claims) is not dict:
        raise SupplyBlocked("EXPLORE_ENTITY_CLAIMS_INVALID")
    prop = "P646" if topic.topic_id.startswith("/m/") else "P2671"
    if topic.topic_id not in _external_values(claims, prop):
        diagnostics.identity_rejected += 1
        diagnostics.identity_id_mismatch += 1
        return None
    name_proof = None
    if not _name_matches(entity, topic.title):
        if food_sitelinks:
            name_proof = _food_sitelink_match(entity, topic.title)
        if name_proof is None:
            diagnostics.identity_rejected += 1
            diagnostics.identity_name_mismatch += 1
            return None
    types, unknown_t = _facts(claims, "P31")
    parents, unknown_p = _facts(claims, "P279")
    genres, unknown_g = _facts(claims, "P136")
    if unknown_t or unknown_p or unknown_g or "Q5" in types | parents:
        diagnostics.category_rejected += 1
        diagnostics.category_claim_rejected += 1
        return None
    return qid, claims, types, parents, genres, name_proof


def _pair(qid, types, parents, genres, proposal, diagnostics):
    if qid in _EXACT:
        pair = _EXACT[qid]
    else:
        pair = _category(types, parents, genres)
        if pair is None and types and not parents and types <= _WORK_CLASSES.keys():
            pairs = {_WORK_CLASSES[value] for value in types}
            if len(pairs) != 1:
                diagnostics.category_mapping_conflict += 1
                return None
            pair = next(iter(pairs))
        if pair is None:
            # Require a direct known class. Unknown other classes are not
            # silently treated as approved, and cross-root anchors conflict.
            classes = types | parents
            mapping = _CLASSES
            # R14: direct subclass of kimchi, not P31 or a class itself.
            if (proposal[0] == "FOOD" and "Q141898" in parents
                    and "Q141898" not in types and qid != "Q141898"):
                mapping = _CLASSES | {"Q141898": ("FOOD", "기타")}
            if not classes or not classes <= mapping.keys():
                diagnostics.category_mapping_unknown += 1
                return None
            pairs = {mapping[value] for value in classes}
            if len(pairs) != 1:
                diagnostics.category_mapping_conflict += 1
                return None
            pair = next(iter(pairs))
    if pair == proposal:
        return pair
    if pair == ("FOOD", "기타") and proposal == ("FOOD", "한식"):
        # Specific reviewed Korean-food name rule + independent food identity.
        return proposal
    if proposal == (pair[0], "기타") and pair[1] in {"드라마", "예능"}:
        return pair
    diagnostics.category_mapping_mismatch += 1
    return None


def _specialist_pair(claims, types, parents, genres, proposal):
    # Never infer a specialist from a company/brand label or generic retail.
    if (not types.intersection(_BUSINESS_CLASSES) or parents or genres
            or not types <= (_BUSINESS_CLASSES | {_ORGANIZATION})):
        return None
    industries, unknown = _facts(claims, "P452")
    if unknown or not industries or not industries <= _INDUSTRY_CLASSES.keys():
        return None
    # A qualified industry can be historical or conditional; do not use it
    # as evidence of the current specialist without a qualifier policy.
    if any(row.get("qualifiers") for row in claims["P452"]
           if row["rank"] != "deprecated"):
        return None
    pairs = {_INDUSTRY_CLASSES[value] for value in industries}
    if pairs != {proposal}:
        return None
    return proposal, sorted(industries)


def game_slug_query(slug):
    if type(slug) is not str or not _SLUG.fullmatch(slug):
        raise SupplyBlocked("EXPLORE_GAME_SLUG_INVALID")
    return f'fields {GAME_FIELDS}; where slug = "{slug}"; limit 2;'


class ExploreEvidenceResolver:
    """Role-local resolver for a single root; injected fixed provider clients.

    Production registry/profile binding is intentionally not established here.
    A Wikidata factory must create a fresh ExploreWikidataClient per attempt.
    """

    def __init__(self, root, *, wikidata_factory, igdb_query=None, diagnostics=None):
        self._root = root
        self._wikidata_factory = wikidata_factory
        self._igdb_query = igdb_query
        self._attempts = 0
        self._game_lookups = 0
        self.diagnostics = diagnostics or ExploreDiagnostics()

    def resolve(self, topic, root):
        if (type(topic) is not Topic or root != self._root
                or not _MID.fullmatch(topic.topic_id)):
            raise SupplyBlocked("EXPLORE_EVIDENCE_REQUEST_INVALID")
        classification = classify_topic(topic, root=root)
        proposal = classification.category
        if proposal is None:
            return None
        if self._attempts >= MAX_EVIDENCE_ATTEMPTS:
            raise SupplyBlocked("EXPLORE_EVIDENCE_BUDGET")
        self._attempts += 1
        self.diagnostics.stage = "WIKIDATA"
        client = self._wikidata_factory()
        try:
            entity = (
                client.find_topic(topic.topic_id, include_food_sitelinks=True)
                if root == "FOOD" else client.find_topic(topic.topic_id)
            )
        except WikidataRateLimited as exc:
            # Bounded diagnostics only; preserve the original HOLD exception.
            count = getattr(client, "http_attempts", None)
            reason = str(exc)
            status = {
                "WIKIDATA_HTTP_429": 429, "WIKIDATA_HTTP_503": 503,
                "WIKIDATA_MAXLAG": 200,
            }.get(reason)
            if type(count) is int and count in {1, 2} and status is not None:
                self.diagnostics.wikidata_rate_phase = (
                    "REVERSE_LOOKUP" if count == 1 else "ENTITY_DETAIL"
                )
                self.diagnostics.wikidata_rate_reason = reason
                self.diagnostics.wikidata_http_status = status
                self.diagnostics.wikidata_retry_after_seconds = (
                    exc.retry_after_seconds
                )
            raise
        finally:
            count = getattr(client, "http_attempts", None)
            if type(count) is int and 0 <= count <= 2:
                self.diagnostics.wikidata_http_attempts += count
        if entity is None:
            self.diagnostics.identity_rejected += 1
            self.diagnostics.identity_lookup_rejected += 1
            return None
        self.diagnostics.stage = "EVIDENCE"
        binding = _bound_entity(
            topic, entity, self.diagnostics, food_sitelinks=root == "FOOD",
        )
        if binding is None:
            return None
        qid, claims, types, parents, genres, name_proof = binding
        # New direct-parent rule must not rely on conditional claims.
        if root == "FOOD" and "Q141898" in parents and any(
            row.get("qualifiers", {}) != {} for row in claims["P279"]
            if row["rank"] != "deprecated"
        ):
            self.diagnostics.category_rejected += 1
            self.diagnostics.category_claim_rejected += 1
            return None
        proof = {
            "topic_id": topic.topic_id, "qid": qid,
            "types": sorted(types), "parents": sorted(parents),
            "genres": sorted(genres),
        }
        if name_proof is not None:
            proof["name_sitelink"] = name_proof
        if root == "GAME":
            if types != {"Q7889"} or parents or self._igdb_query is None:
                self.diagnostics.game_policy_rejected += 1
                self.diagnostics.game_type_rejected += 1
                return None
            game_binding = _igdb_binding(claims)
            if game_binding is None:
                self.diagnostics.game_policy_rejected += 1
                self.diagnostics.game_binding_rejected += 1
                return None
            if self._game_lookups >= MAX_GAME_LOOKUPS:
                self.diagnostics.game_policy_rejected += 1
                self.diagnostics.game_budget_rejected += 1
                return None
            slug, expected_numeric_id = game_binding
            self._game_lookups += 1
            self.diagnostics.stage = "IGDB"
            rows = self._igdb_query("games", game_slug_query(slug))
            if (type(rows) is not list or len(rows) != 1
                    or type(rows[0]) is not dict
                    or rows[0].get("url") != f"https://www.igdb.com/games/{slug}"):
                self.diagnostics.game_policy_rejected += 1
                self.diagnostics.game_response_rejected += 1
                return None
            if (expected_numeric_id is not None
                    and rows[0].get("id") != expected_numeric_id):
                self.diagnostics.game_policy_rejected += 1
                self.diagnostics.game_response_rejected += 1
                return None
            game = game_evidence(topic, rows, expected_id=rows[0].get("id"))
            if game is None:
                self.diagnostics.game_policy_rejected += 1
                self.diagnostics.game_metadata_rejected += 1
                return None
            proof.update({
                "slug": slug, "qualified_game_id": expected_numeric_id,
                "game_evidence": game.digest,
            })
            return SubjectEvidence(
                topic.topic_id, topic.title, topic.kind, root, game.child,
                game.entity_key, _digest(proof),
            )
        if root == "ENTERTAINMENT" and (types | parents | genres) & _ADULT_WORK:
            self.diagnostics.category_rejected += 1
            self.diagnostics.category_content_rejected += 1
            return None
        if classification.reason == "NEEDS_INDUSTRY_EVIDENCE":
            specialist = _specialist_pair(claims, types, parents, genres, proposal)
            if specialist is None:
                self.diagnostics.category_rejected += 1
                self.diagnostics.category_industry_rejected += 1
                return None
            pair, industries = specialist
            proof["industries"] = industries
        elif classification.reason == "NEEDS_PORTAL_EVIDENCE":
            # Only a concrete directly typed web portal, not any website.
            if (types != {"Q186165"} or parents or genres
                    or any(row.get("qualifiers") for row in claims["P31"]
                           if row["rank"] != "deprecated")):
                self.diagnostics.category_rejected += 1
                self.diagnostics.category_portal_rejected += 1
                return None
            pair = proposal
        else:
            pair = _pair(qid, types, parents, genres, proposal, self.diagnostics)
        if pair is None:
            self.diagnostics.category_rejected += 1
            return None
        proof["category"] = pair
        return SubjectEvidence(
            topic.topic_id, topic.title, topic.kind, *pair,
            f"wikidata:{qid}", _digest(proof),
        )
