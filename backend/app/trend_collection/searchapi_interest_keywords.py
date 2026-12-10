"""R20-A2 same-observation keyword diagnostics; no publication authority."""

from dataclasses import dataclass, field
from datetime import datetime
from unicodedata import category, normalize

from app.trend_collection.searchapi_discovery import TrendingLead
from app.trend_collection.searchapi_interest_contextual_v2 import (
    AMBIGUOUS_TOKENS,
    CONTEXT_TYPES,
    MAX_QUERY_CHARS,
    PURPOSES,
    SAFETY_TERMS,
    TYPE_PAIRS,
    classify_v2,
    type_words,
)

VERSION = "interest-keywords-context-3"
MAX_KEYWORDS = 32
CONTEXT_PURPOSES = PURPOSES | {"등장인물", "다시보기", "예고편", "줄거리"}
Pair = tuple[str, str]


@dataclass(frozen=True, slots=True)
class KeywordInput:
    status: str
    values: tuple[str, ...] = field(default=(), repr=False)


@dataclass(frozen=True, slots=True)
class KeywordAssessment:
    """Only bounded diagnostics/proposals, not eligibility or entity evidence."""

    status: str
    input_status: str
    proposed_pair: Pair | None = None
    exact_count: int = 0
    related_count: int = 0
    unrelated_count: int = 0
    support_count: int = 0
    reason: str | None = None


def _canonical(value: str) -> str:
    return " ".join(normalize("NFC", value).casefold().split())


def parse_keywords(record: object) -> KeywordInput:
    """Ignore an unavailable optional field as a whole; never truncate it."""
    if type(record) is not dict:
        return KeywordInput("INVALID")
    if "keywords" not in record:
        return KeywordInput("MISSING")
    raw = record["keywords"]
    if type(raw) is not list:
        return KeywordInput("INVALID")
    if not raw:
        return KeywordInput("EMPTY")
    if len(raw) > MAX_KEYWORDS:
        return KeywordInput("OVER_LIMIT")
    values = set()
    for value in raw:
        if type(value) is not str:
            return KeywordInput("INVALID")
        if len(value) > MAX_QUERY_CHARS:
            return KeywordInput("OVER_LIMIT")
        if any(category(char).startswith("C") for char in value):
            return KeywordInput("INVALID")
        canonical = _canonical(value)
        if not canonical:
            return KeywordInput("INVALID")
        if len(canonical) > MAX_QUERY_CHARS:
            return KeywordInput("OVER_LIMIT")
        values.add(canonical)
    return KeywordInput("VALID", tuple(sorted(values)))


def _bound(lead: TrendingLead, record: object) -> bool:
    # This checks the local row association only, not source authenticity.
    if (
        type(record) is not dict
        or record.get("query") != lead.query
        or record.get("is_active") is not True
        or lead.is_active is not True
        or type(record.get("start_date")) is not str
    ):
        return False
    try:
        started = datetime.fromisoformat(record["start_date"].replace("Z", "+00:00"))
        return started.utcoffset() is not None and started == lead.started_at_utc
    except (TypeError, ValueError, OverflowError):
        return False


def _type_words(value: str) -> tuple[str, ...]:
    return type_words(value)


def _pairs(words: tuple[str, ...]) -> set[Pair]:
    return {TYPE_PAIRS[word] for word in words if word in TYPE_PAIRS}


def analyze_keywords(
    lead: TrendingLead, record: object, topics: dict[str, Pair],
) -> KeywordAssessment:
    """Extract conservative context without changing direct classification.

    Only exact token-boundary prefix/suffix extensions may support a proposal.
    A matching phrase is not a verified entity. No resolver, I/O or writes.
    """
    if not _bound(lead, record):
        return KeywordAssessment("UNBOUND", "UNBOUND")
    parsed = parse_keywords(record)
    if parsed.status != "VALID":
        return KeywordAssessment("UNAVAILABLE", parsed.status)
    direct = classify_v2(lead, topics)
    if not direct.eligible and not direct.needs_evidence:
        return KeywordAssessment("DIRECT_BLOCKED", parsed.status)
    primary = _canonical(lead.query)
    subject = tuple(primary.split())
    observed_pairs = _pairs(_type_words(primary))
    direct_pair = None
    if direct.eligible:
        direct_pair = (direct.parent_code, direct.child_name)
        observed_pairs.add(direct_pair)
    clear_pairs = set(observed_pairs)
    proposals: set[Pair] = set()
    exact = related = unrelated = support = 0
    policy_conflict = relation_conflict = context_conflict = False
    for keyword in parsed.values:
        if keyword == primary:
            exact += 1
            continue
        words = tuple(keyword.split())
        size = len(subject)
        prefix = len(words) > size and words[:size] == subject
        suffix = len(words) > size and words[-size:] == subject
        if not prefix and not suffix:
            unrelated += 1
            continue
        related += 1
        if any(term in keyword for term in SAFETY_TERMS):
            policy_conflict = True
        if prefix and suffix:
            relation_conflict = True
            continue
        extension = _type_words(" ".join(words[size:] if prefix else words[:-size]))
        extension_pairs = _pairs(extension)
        if AMBIGUOUS_TOKENS.intersection(extension):
            context_conflict = True
        else:
            clear_pairs.update(extension_pairs)
        observed_pairs.update(extension_pairs)
        # Unknown residual words may express a different subject. They do not
        # provide positive context even when a known type occurs beside them.
        if all(
            word in CONTEXT_TYPES or word in CONTEXT_PURPOSES
            for word in extension
        ):
            types = _pairs(tuple(
                word for word in extension if word in CONTEXT_TYPES
            ))
            if len(types) == 1:
                proposals.update(types)
                support += 1
    roots = {root for root, _ in observed_pairs}
    specific = {pair for pair in observed_pairs if pair[1] != "기타"}
    clear_roots = {root for root, _ in clear_pairs}
    clear_specific = {pair for pair in clear_pairs if pair[1] != "기타"}
    clear_conflict = direct.eligible and (
        not clear_roots <= lead.possible_root_codes
        or len(clear_roots) > 1 or len(clear_specific) > 1
    )
    status, reason, pair = "NO_TYPE_CONTEXT", None, None
    if policy_conflict:
        status, reason = "POLICY_CONFLICT", "LINKED_POLICY_CONTEXT"
    elif clear_conflict:
        # A separate unambiguous conflict cannot be hidden by vague context.
        status, reason = "CONFLICT", "LINKED_CATEGORY_CONFLICT"
    elif relation_conflict:
        status, reason = "CONFLICT", "MULTIPLE_RELATION_BOUNDARIES"
    elif context_conflict:
        status, reason = "CONFLICT", "LINKED_AMBIGUOUS_CONTEXT"
    elif (
        not roots <= lead.possible_root_codes
        or len(roots) > 1 or len(specific) > 1 or len(proposals) > 1
    ):
        status, reason = "CONFLICT", "LINKED_CATEGORY_CONFLICT"
    elif proposals:
        pair = next(iter(proposals))
        status = "CORROBORATED" if pair == direct_pair else "PROPOSED"
    return KeywordAssessment(
        status, parsed.status, pair, exact, related, unrelated, support, reason,
    )
