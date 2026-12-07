"""R20 direct query classification only; no I/O or publication authority."""

import re
from unicodedata import category, normalize

from app.trend_collection.searchapi_discovery import TrendingLead
from app.trend_collection.searchapi_interest_classifier import (
    BLOCKED,
    CATALOG_PAIRS,
    CONTEXTUAL_BLOCKED,
    MODIFIERS,
    RULES,
    ClassificationDecision,
)

VERSION = "interest-contextual-v2-direct-1"
IT_RULES = {
    ("IT_DIGITAL", "모바일·스마트폰"): "스마트폰 태블릿",
    ("IT_DIGITAL", "PC·하드웨어"): "그래픽카드 cpu ssd",
    ("IT_DIGITAL", "소프트웨어·앱"): "운영체제 프레임워크",
    ("IT_DIGITAL", "인공지능"): "생성형ai ai모델",
}
V2_RULES = {**RULES, **IT_RULES}
ROOTS = frozenset(root for root, _ in V2_RULES)
V2_PAIRS = CATALOG_PAIRS | frozenset(IT_RULES)
TYPE_PAIRS = {
    term.casefold(): pair
    for pair, terms in V2_RULES.items()
    for term in terms.split()
}
CONTEXT_TYPES = frozenset(
    term for term, pair in TYPE_PAIRS.items() if pair[1] != "기타"
) - {"향수"}
# Ambiguous relational words are not proof of an unsafe subject. Keep them
# as exact tokens rather than rejecting innocent substrings in proper names.
RELATIONAL_TOKENS = frozenset(
    {"없는", "아닌", "고향", "대한", "의미", "뜻", "비교"}
)
AMBIGUOUS_TOKENS = RELATIONAL_TOKENS | {"여행", "관광", "날씨"}
SAFETY_TERMS = BLOCKED | (CONTEXTUAL_BLOCKED - RELATIONAL_TOKENS)
PURPOSES = MODIFIERS | {"가격", "성능"}
MAX_QUERY_CHARS = 255
MAX_QUERY_TOKENS = 16
MAX_SUBJECT_TOKENS = 4
MAX_SUBJECT_CHARS = 80
MAX_TOKEN_CHARS = 40
SUBJECT_TOKEN = re.compile(r"[^\W_]+(?:[.-][^\W_]+)*(?:\+)?\Z")


def _decision(method, reason):
    return ClassificationDecision(None, None, method, reason)


def _eligible(pair, method):
    return ClassificationDecision(
        *pair, method, "ELIGIBLE", (f"{pair[0]}:{pair[1]}",),
    )


def _subject_ok(tokens):
    value = " ".join(tokens)
    return (
        1 <= len(tokens) <= MAX_SUBJECT_TOKENS
        and 2 <= len(value) <= MAX_SUBJECT_CHARS
        and any(char.isalpha() for char in value)
        and all(
            1 <= len(word) <= MAX_TOKEN_CHARS
            and SUBJECT_TOKEN.fullmatch(word) is not None
            and word not in PURPOSES
            and word not in TYPE_PAIRS
            for word in tokens
        )
    )


def classify_v2(
    lead: TrendingLead, topics: dict[str, tuple[str, str]],
) -> ClassificationDecision:
    """Classify a query observation, never assert a real entity or its facts.

    An opaque name is allowed only with a clear, unambiguous type. Legacy
    classification remains unchanged and an unknown title stays unresolved.
    The parser/Writer own observation freshness and publication eligibility.
    """
    hints = lead.possible_root_codes
    if not hints or not hints <= ROOTS:
        return _decision("REJECTED", "OUT_OF_SCOPE")
    raw = lead.query
    if (
        not isinstance(raw, str) or not 1 <= len(raw) <= MAX_QUERY_CHARS
        or raw != raw.strip()
        or any(category(char).startswith("C") for char in raw)
    ):
        return _decision("REJECTED", "INVALID_QUERY")
    query = normalize("NFC", raw).casefold()
    if any(term in query for term in SAFETY_TERMS):
        return _decision("POLICY_REJECTED", "TOPIC_ELIGIBILITY_UNCONFIRMED")
    # This exact phrase is a type expression, not a model name or an alias.
    query = re.sub(r"\bai 모델\b", "ai모델", " ".join(query.split()))
    words = query.split()
    if not words or len(words) > MAX_QUERY_TOKENS:
        return _decision("NEEDS_EVIDENCE", "CONTEXT_LIMIT")
    if AMBIGUOUS_TOKENS.intersection(words):
        return _decision("AMBIGUOUS_CONTEXT", "AMBIGUOUS_QUERY_CONTEXT")
    matches = {TYPE_PAIRS[word] for word in words if word in TYPE_PAIRS}
    specific = {pair for pair in matches if pair[1] != "기타"}
    candidates = specific or matches
    if len({pair[0] for pair in matches}) > 1 or len(candidates) > 1:
        return _decision("AMBIGUOUS_CONTEXT", "CATEGORY_CONFLICT")
    if candidates and next(iter(candidates))[0] not in hints:
        return _decision("AMBIGUOUS_CONTEXT", "CATEGORY_CONFLICT")
    if raw in topics:
        pair = topics[raw]
        if (
            pair not in V2_PAIRS or pair[0] not in hints
            or (candidates and pair not in candidates)
        ):
            return _decision("AMBIGUOUS_CONTEXT", "CATEGORY_CONFLICT")
        return _eligible(pair, "CATALOG_EXACT")
    if not candidates:
        return _decision("NEEDS_EVIDENCE", "NO_TYPE_CONTEXT")
    pair = next(iter(candidates))
    if all(word in TYPE_PAIRS or word in PURPOSES for word in words):
        return _eligible(pair, "RULE_EXACT")
    # Remove only explicit outer intent modifiers. Unknown words are allowed
    # as a bounded subject, never as evidence of an entity's existence.
    core = list(words)
    while core and core[0] in PURPOSES:
        core.pop(0)
    while core and core[-1] in PURPOSES:
        core.pop()
    if len(core) < 2:
        return _decision("NEEDS_EVIDENCE", "NO_MATCHING_CONTEXT")
    anchors = [i for i, word in enumerate(core) if word in TYPE_PAIRS]
    if len(anchors) != 1 or anchors[0] not in (0, len(core) - 1):
        return _decision("NEEDS_EVIDENCE", "NO_MATCHING_CONTEXT")
    index = anchors[0]
    if core[index] not in CONTEXT_TYPES:
        return _decision("NEEDS_EVIDENCE", "AMBIGUOUS_TYPE")
    subject = core[1:] if index == 0 else core[:-1]
    if subject and subject[-1] == "브랜드":
        subject = subject[:-1]
    if not _subject_ok(subject):
        return _decision("NEEDS_EVIDENCE", "UNCONFIRMED_SUBJECT_CONTEXT")
    return _eligible(pair, "CONTEXT_MATCHED")
