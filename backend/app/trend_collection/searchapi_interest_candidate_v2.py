"""R20-A3 pure review selection; no operational profile or write authority."""

import json
from collections import Counter
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from hashlib import sha256

from app.external_trends.normalizer import normalize_title
from app.trend_collection import (
    searchapi_discovery as discovery,
    searchapi_interest_contextual_v2 as direct,
    searchapi_interest_keywords as context,
)
from app.trend_collection.searchapi_interest_classifier import ClassificationDecision

VERSION = "interest-candidate-v2-review-2"
ROOT_ORDER = ("FOOD", "FASHION", "BEAUTY", "ENTERTAINMENT", "IT_DIGITAL")
WINDOW = timedelta(hours=24)
Pair = tuple[str, str]


@dataclass(frozen=True, slots=True)
class ReviewCandidate:
    query: str
    case_key: str
    normalized_title: str
    started_at_utc: str
    parent_code: str
    child_name: str
    specificity: int
    policy_ref: str
    observation_ref: str


@dataclass(frozen=True, slots=True)
class CandidateAssessment:
    policy_ref: str
    case_key: str | None
    direct: ClassificationDecision
    keywords: context.KeywordAssessment
    reason: str
    candidate: ReviewCandidate | None = None


def _digest(value: object) -> str:
    # Match existing publication_policy._digest canonical JSON semantics.
    encoded = json.dumps(value, ensure_ascii=False, sort_keys=True,
                         separators=(",", ":"), allow_nan=False).encode("utf-8")
    return sha256(encoded).hexdigest()


def policy_ref(topics: dict[str, Pair], *, keyword_trial: bool = False) -> str:
    if type(keyword_trial) is not bool:
        raise ValueError("INVALID_TRIAL_MODE")
    return _digest({
        "version": VERSION, "direct": direct.VERSION, "context": context.VERSION,
        "keyword_trial": keyword_trial, "catalog": topics,
        "types": direct.TYPE_PAIRS, "pairs": sorted(direct.V2_PAIRS),
        "type_expressions": direct.TYPE_EXPRESSIONS,
        "catalog_match": "nfc-casefold-whitespace-exact-unique-pair",
        "k1_veto": ["LINKED_POLICY_CONTEXT", "LINKED_CATEGORY_CONFLICT"],
        "context_types": sorted(direct.CONTEXT_TYPES),
        "safety": sorted(direct.SAFETY_TERMS),
        "ambiguous": sorted(direct.AMBIGUOUS_TOKENS),
        "purposes": sorted(direct.PURPOSES),
        "context_purposes": sorted(context.CONTEXT_PURPOSES),
        "bounds": [direct.MAX_QUERY_CHARS, direct.MAX_QUERY_TOKENS,
                   direct.MAX_SUBJECT_TOKENS, direct.MAX_SUBJECT_CHARS,
                   direct.MAX_TOKEN_CHARS, context.MAX_KEYWORDS],
        "subject_pattern": [direct.SUBJECT_TOKEN.pattern,
                            direct.SUBJECT_TOKEN.flags],
        "categories": {k: sorted(v) for k, v in discovery._ALLOWED_TOPICS.items()},
        "root_order": ROOT_ORDER, "window_seconds": int(WINDOW.total_seconds()),
        "selection": "specificity-provider-order-one-per-root-no-duplicates",
    })


def _category_bound(lead: discovery.TrendingLead, record: object) -> bool:
    if type(record) is not dict:
        return False
    tags = record.get("categories")
    return (
        type(tags) is list and bool(tags)
        and all(
            type(tag) is str and tag in discovery._ALLOWED_TOPICS for tag in tags
        )
        and frozenset().union(*(discovery._ALLOWED_TOPICS[tag] for tag in tags))
        == lead.possible_root_codes
    )


def _specificity(query: str, decision: ClassificationDecision) -> int:
    # Specificity is lexical, not a verified product identity or popularity.
    words = context._type_words(context._canonical(query))
    if decision.method == "CONTEXT_MATCHED" or (
        decision.method in {"CATALOG_EXACT", "CATALOG_NORMALIZED"}
        and any(word not in direct.TYPE_PAIRS and word not in direct.PURPOSES
                for word in words)
    ):
        return 0
    return 1 if any(word in direct.PURPOSES for word in words) else 2


def assess_candidate(
    lead: discovery.TrendingLead, record: object, topics: dict[str, Pair], *,
    now: datetime, keyword_trial: bool = False,
) -> CandidateAssessment:
    """Review a single validated lead, with optional K2 comparison only."""
    if now.utcoffset() is None:
        raise ValueError("INVALID_CLOCK")
    ref = policy_ref(topics, keyword_trial=keyword_trial)
    decision = direct.classify_v2(lead, topics)
    keywords = context.analyze_keywords(lead, record, topics)
    title = normalize_title(lead.query) if isinstance(lead.query, str) else None
    key = _digest(["KR", title.normalized_title]) if title else None
    reason = "REVIEW"
    if keywords.status == "UNBOUND" or not _category_bound(lead, record):
        reason = "UNBOUND"
    elif (
        lead.started_at_utc.utcoffset() is None
        or not timedelta(0) <= now - lead.started_at_utc <= WINDOW
    ):
        reason = "STALE_OR_FUTURE"
    elif not decision.eligible or title is None:
        reason = "DIRECT_NOT_ELIGIBLE"
    elif (keywords.reason in {"LINKED_POLICY_CONTEXT", "LINKED_CATEGORY_CONFLICT"}
          or (keyword_trial and keywords.status in {"CONFLICT", "POLICY_CONFLICT"})):
        reason = "KEYWORD_CONFLICT"
    if reason != "REVIEW":
        return CandidateAssessment(ref, key, decision, keywords, reason)
    started = lead.started_at_utc.astimezone(timezone.utc).isoformat()
    specificity = _specificity(lead.query, decision)
    # K1 vetoes explicit linked policy/category conflicts; K2 additionally
    # compares ambiguous linked context. Neither can promote an ineligible row.
    observation = _digest({
        "query": lead.query, "case_key": key, "started_at": started,
        "active": True, "hints": sorted(lead.possible_root_codes),
        "classification": asdict(decision), "policy_ref": ref,
        "specificity": specificity,
    })
    candidate = ReviewCandidate(
        lead.query, key, title.normalized_title, started,
        decision.parent_code, decision.child_name, specificity, ref, observation,
    )
    return CandidateAssessment(ref, key, decision, keywords, reason, candidate)


def select_candidates(
    assessments: list[CandidateAssessment],
) -> tuple[ReviewCandidate, ...]:
    """Stable provider order within tier; at most one review per root."""
    if len({item.policy_ref for item in assessments}) > 1:
        raise ValueError("MIXED_POLICY")
    counts = Counter(item.case_key for item in assessments if item.case_key)
    candidates = [item.candidate for item in assessments
                  if item.candidate is not None and counts[item.case_key] == 1]
    selected = []
    for root in ROOT_ORDER:
        options = [item for item in candidates if item.parent_code == root]
        if options:
            selected.append(min(options, key=lambda item: item.specificity))
    return tuple(selected)
