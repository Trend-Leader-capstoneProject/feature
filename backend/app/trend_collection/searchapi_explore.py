"""Pure Explore discovery and review selection. No publication or I/O authority."""

import re
from dataclasses import dataclass
from hashlib import sha256
from unicodedata import normalize

CATEGORIES = {
    "IT_DIGITAL": 5, "GAME": 41, "ENTERTAINMENT": 3,
    "FOOD": 71, "FASHION": 68, "BEAUTY": 44,
}
GROUPS = (("IT_DIGITAL", "GAME", "ENTERTAINMENT"),
          ("FOOD", "FASHION", "BEAUTY"))
INITIAL_MAX_CYCLES = 4
# One SearchApi request per role, two roles per root, three roots per cycle.
SEARCHAPI_CYCLE_RESERVATION = 6
MAX_ROWS = 100
MAX_SELECTED = 5
MAX_TOP = MAX_SELECTED  # EXP-R01: fill unused slots after Rising.
_ID = re.compile(r"/(?:m|g)/[A-Za-z0-9_]{1,96}\Z")
# Type mappings are classification proposals, never publication eligibility.
_TYPES = {
    "smartphone": ("IT_DIGITAL", "모바일·스마트폰"),
    "computer": ("IT_DIGITAL", "PC·하드웨어"),
    "computer peripheral": ("IT_DIGITAL", "PC·하드웨어"),
    "semiconductor device": ("IT_DIGITAL", "PC·하드웨어"),
    "programming language": ("IT_DIGITAL", "소프트웨어·앱"),
    "software": ("IT_DIGITAL", "소프트웨어·앱"),
    "video game": ("GAME", "기타"),
    "online game": ("GAME", "기타"),
    "mobile game": ("GAME", "모바일 게임"),
    "video game series": ("GAME", "기타"),
    "south korean tv series": ("ENTERTAINMENT", "드라마"),
    "television series": ("ENTERTAINMENT", "기타"),
    "tv show": ("ENTERTAINMENT", "기타"),
    "tv program": ("ENTERTAINMENT", "기타"),
    "television program": ("ENTERTAINMENT", "기타"),
    "film": ("ENTERTAINMENT", "영화"),
    "album": ("ENTERTAINMENT", "음악"),
    "song": ("ENTERTAINMENT", "음악"),
    "animated series": ("ENTERTAINMENT", "웹툰·애니메이션"),
    "anime television series": ("ENTERTAINMENT", "웹툰·애니메이션"),
    "webtoon": ("ENTERTAINMENT", "웹툰·애니메이션"),
    "garment": ("FASHION", "의류"),
    "clothing": ("FASHION", "의류"),
    "shoe": ("FASHION", "신발"),
    "beverage": ("FOOD", "식품·음료"),
    "dairy product": ("FOOD", "식품·음료"),
    "confectionery": ("FOOD", "카페·디저트"),
    "noodles": ("FOOD", "기타"),
    "dish": ("FOOD", "기타"),
    "food": ("FOOD", "기타"),
    "pancake": ("FOOD", "기타"),
    "skin care product": ("BEAUTY", "스킨케어"),
    "lipstick": ("BEAUTY", "메이크업"),
    "mascara": ("BEAUTY", "메이크업"),
    "hair care product": ("BEAUTY", "헤어"),
    "nail polish": ("BEAUTY", "네일"),
}
# EXP-R03: proposals only; a typed retailer is not a beauty business
# without independent, specific industry evidence.
_SPECIALIST_TYPES = {
    "it company": ("IT_DIGITAL", "기타"),
    "technology corporation": ("IT_DIGITAL", "기타"),
    "technology company": ("IT_DIGITAL", "기타"),
    "consumer electronics company": ("IT_DIGITAL", "기타"),
    "software company": ("IT_DIGITAL", "기타"),
    "technology brand": ("IT_DIGITAL", "기타"),
    "cosmetics company": ("BEAUTY", "기타"),
    "cosmetics brand": ("BEAUTY", "기타"),
    "beauty brand": ("BEAUTY", "기타"),
    "cosmetics retailer": ("BEAUTY", "기타"),
    "retail company": ("BEAUTY", "기타"),
}
# R09: provider site types are hints; only independently proven portals pass.
_PORTAL_TYPES = frozenset({"web site", "website", "web portal"})
# R10/R15: conservative priority hints, not a specificity or popularity score.
_BROAD_TOPICS = frozenset({
    "artificial intelligence", "computer memory", "semiconductor",
    "hard disk drive", "winter coat", "perfume", "cosmetics", "shoes",
    "clothing", "garment", "shoe", "beverage", "dairy product",
    "jacket", "coat", "trousers", "boot", "shawl", "down jacket",
    "leather jacket", "underpants", "coffee", "cheese", "meat", "bread",
    "chicken egg", "instant noodles",
})
_INDIVIDUAL_TYPES = frozenset({
    "video game", "online game", "mobile game", "south korean tv series",
    "television series", "tv show", "tv program", "television program",
    "film", "album", "song", "animated series", "anime television series",
    "webtoon",
})
_GENERIC_WORK = frozenset({
    "album", "song", "anime", "webtoon", "animated series",
    "anime television series", "tv program", "television program",
})
# Exact label+type pairs disambiguate common generic upstream types.
_EXACT = {
    ("artificial intelligence", "professional field"): ("IT_DIGITAL", "인공지능"),
    ("computer memory", "topic"): ("IT_DIGITAL", "PC·하드웨어"),
    ("semiconductor", "topic"): ("IT_DIGITAL", "PC·하드웨어"),
    ("hard disk drive", "computer peripheral"): ("IT_DIGITAL", "PC·하드웨어"),
    ("winter coat", "topic"): ("FASHION", "의류"),
    ("perfume", "topic"): ("BEAUTY", "향수"),
    ("cosmetics", "product line"): ("BEAUTY", "기타"),
    ("kimchi-buchimgae", "pancake"): ("FOOD", "한식"),
    ("sundubu-jjigae", "dish"): ("FOOD", "한식"),
}
_GENERIC = frozenset({
    "food", "game", "software", "download", "film", "video", "meaning",
    "price", "address", "recipe", "restaurant", "man", "woman", "person",
    "computer file", "fan", "web site", "website", "web portal",
})


class ExploreError(ValueError):
    """Bounded, credential-free failure code."""


@dataclass(frozen=True, slots=True)
class Topic:
    topic_id: str
    title: str
    kind: str
    group: str
    position: int
    score: int

    @property
    def identity(self) -> str:
        # Proposal identity; operational source_key binding is a later phase.
        return "searchapi-explore-topic:" + sha256(
            self.topic_id.encode("ascii"),
        ).hexdigest()


@dataclass(frozen=True, slots=True)
class ExploreReport:
    root: str
    top: tuple[Topic, ...]
    rising: tuple[Topic, ...]
    invalid_rows: int
    duplicate_rows: int
    conflicting_ids: frozenset[str]


@dataclass(frozen=True, slots=True)
class ClassificationProposal:
    category: tuple[str, str] | None
    reason: str
    # All proposals require independent eligibility validation. GAME also
    # requires exact game identity and the existing age-rating policy.


def parameters(root: str) -> dict[str, str]:
    if root not in CATEGORIES:
        raise ExploreError("EXPLORE_ROOT_INVALID")
    return {
        "engine": "google_trends", "data_type": "RELATED_TOPICS",
        "geo": "KR", "cat": str(CATEGORIES[root]), "time": "now 7-d",
    }


def _key(value: str) -> str:
    return " ".join(normalize("NFKC", value).casefold().split())


def _string(value: object, limit: int) -> str:
    if (not isinstance(value, str) or not value.isprintable()
            or not 1 <= len(value.strip()) <= limit):
        raise ExploreError("EXPLORE_ROW_INVALID")
    return normalize("NFC", value.strip())


def _row(row: object, group: str, index: int) -> Topic:
    if type(row) is not dict:
        raise ExploreError("EXPLORE_ROW_INVALID")
    topic_id = _string(row.get("id"), 100)
    title = _string(row.get("title"), 160)
    kind = _string(row.get("type"), 100)
    if not _ID.fullmatch(topic_id):
        raise ExploreError("EXPLORE_ROW_INVALID")
    score = row.get("extracted_value")
    label = row.get("value", row.get("values"))
    if not isinstance(label, str):
        raise ExploreError("EXPLORE_ROW_INVALID")
    position = row.get("position", index)
    if (type(position) is not int or not 1 <= position <= MAX_ROWS
            or type(score) is not int or not 0 <= score <= 10**9):
        raise ExploreError("EXPLORE_ROW_INVALID")
    if group == "top":
        valid = score <= 100 and label == str(score)
    else:
        valid = (score > 5000 and label == "Breakout") or (
            score > 0 and label in {f"+{score:,}%", f"+{score}%"}
        )
    if not valid:
        raise ExploreError("EXPLORE_ROW_INVALID")
    return Topic(topic_id, title, kind, group, position, score)


def parse_related_topics(payload: object, *, root: str) -> ExploreReport:
    """Strict request binding, bounded records, no raw data retention."""
    expected = parameters(root)
    if type(payload) is not dict or payload.get("error"):
        raise ExploreError("EXPLORE_RESPONSE_INVALID")
    meta = payload.get("search_metadata")
    echo = payload.get("search_parameters")
    if type(meta) is not dict or meta.get("status") != "Success":
        raise ExploreError("EXPLORE_RESPONSE_UNCONFIRMED")
    if type(echo) is not dict or any(
        str(echo.get(k)) != v for k, v in expected.items()
    ):
        raise ExploreError("EXPLORE_PARAMETERS_MISMATCH")
    # No silent acceptance of a different search term or search property.
    if echo.get("q") not in (None, "") or echo.get("gprop") not in (None, ""):
        raise ExploreError("EXPLORE_PARAMETERS_MISMATCH")
    related = payload.get("related_topics")
    if type(related) is not dict:
        raise ExploreError("EXPLORE_TOPICS_MISSING")
    groups: dict[str, list[Topic]] = {"top": [], "rising": []}
    invalid = duplicates = 0
    signatures: dict[str, tuple[str, str]] = {}
    conflicts: set[str] = set()
    for group in groups:
        rows = related.get(group)
        if type(rows) is not list or len(rows) > MAX_ROWS:
            raise ExploreError("EXPLORE_GROUP_INVALID")
        seen: dict[str, Topic] = {}
        for index, raw in enumerate(rows, 1):
            try:
                item = _row(raw, group, index)
            except ExploreError:
                invalid += 1
                continue
            signature = (_key(item.title), _key(item.kind))
            if signatures.setdefault(item.topic_id, signature) != signature:
                conflicts.add(item.topic_id)
            if item.topic_id in seen:
                duplicates += 1
                if seen[item.topic_id] != item:
                    conflicts.add(item.topic_id)
                continue
            seen[item.topic_id] = item
            groups[group].append(item)
    # Different identifiers with the same title require identity evidence;
    # do not pick one based on rank or silently merge.
    titles: dict[str, set[str]] = {}
    for item in groups["top"] + groups["rising"]:
        titles.setdefault(_key(item.title), set()).add(item.topic_id)
    for ids in titles.values():
        if len(ids) > 1:
            conflicts.update(ids)
    return ExploreReport(
        root, tuple(groups["top"]), tuple(groups["rising"]),
        invalid, duplicates, frozenset(conflicts),
    )


def classify_topic(topic: Topic, *, root: str) -> ClassificationProposal:
    """Only a category hint; no automatic approval based on provider type."""
    parameters(root)
    title, kind = _key(topic.title), _key(topic.kind)
    if title in _GENERIC or (
        root == "ENTERTAINMENT" and title in _GENERIC_WORK
    ):
        return ClassificationProposal(None, "GENERIC_TOPIC")
    if kind in _PORTAL_TYPES:
        category = ("IT_DIGITAL", "플랫폼·서비스")
    elif re.fullmatch(r"\d{4} film", kind):
        category = ("ENTERTAINMENT", "영화")
    else:
        category = _EXACT.get(
            (title, kind), _TYPES.get(kind, _SPECIALIST_TYPES.get(kind)),
        )
    if category is None:
        return ClassificationProposal(None, "NEEDS_EVIDENCE")
    if category[0] != root:
        return ClassificationProposal(None, "CATEGORY_CONFLICT")
    if root == "GAME":
        if kind == "video game series":
            return ClassificationProposal(None, "GAME_SERIES_EXCLUDED")
        reason = "NEEDS_GAME_EVIDENCE"
    elif kind in _PORTAL_TYPES:
        reason = "NEEDS_PORTAL_EVIDENCE"
    elif kind in _SPECIALIST_TYPES:
        reason = "NEEDS_INDUSTRY_EVIDENCE"
    else:
        reason = "TYPE_PROPOSAL"
    return ClassificationProposal(category, reason)


def _evidence_priority(topic: Topic) -> tuple[int, int]:
    title, kind = _key(topic.title), _key(topic.kind)
    if title in _BROAD_TOPICS or title == kind:
        tier = 2
    elif (
        kind in _SPECIALIST_TYPES or kind in _PORTAL_TYPES
        or kind in _INDIVIDUAL_TYPES or re.fullmatch(r"\d{4} film", kind)
    ):
        tier = 0
    else:
        tier = 1
    return tier, topic.position


def evidence_order(report: ExploreReport) -> tuple[Topic, ...]:
    """Prioritize reviewable subjects within each signal group only."""
    return tuple(
        sorted(report.rising, key=_evidence_priority)
        + sorted(report.top, key=_evidence_priority)
    )


def select_for_review(
    report: ExploreReport, *, independently_eligible_ids: frozenset[str],
) -> tuple[Topic, ...]:
    """Select by group and review priority; return original group/rank order.

    The independent Writer must revalidate evidence and identity.
    IDs are not authorization, and priority is not a provider ranking.
    """
    selected: list[Topic] = []
    seen: set[str] = set()
    for group, limit in ((report.rising, MAX_SELECTED), (report.top, MAX_TOP)):
        count = 0
        for topic in sorted(group, key=_evidence_priority):
            if len(selected) == MAX_SELECTED or count == limit:
                break
            if (topic.topic_id in seen
                    or topic.topic_id in report.conflicting_ids
                    or topic.topic_id not in independently_eligible_ids):
                continue
            proposal = classify_topic(topic, root=report.root)
            if proposal.category is None:
                continue
            selected.append(topic)
            seen.add(topic.topic_id)
            count += 1
    # Membership uses the same priority as evidence attempts; presentation
    # remains Rising then Top, with unmodified provider positions and scores.
    return tuple(sorted(selected, key=lambda item: (
        item.group != "rising", item.position,
    )))
