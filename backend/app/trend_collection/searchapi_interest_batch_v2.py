"""R20-C role-local review transport and exact batch intersection, no writes."""

import re
from collections.abc import Callable
from dataclasses import asdict, dataclass, field, fields
from datetime import datetime, timedelta, timezone
from typing import Protocol

from app.external_trends.normalizer import normalize_title
from app.trend_collection import (
    searchapi_discovery as discovery,
    searchapi_interest_candidate_v2 as candidate,
    searchapi_interest_contextual_v2 as direct,
    searchapi_interest_review_v2 as review,
)

VERSION = "interest-batch-review-2"
PREVIEW_WINDOW = timedelta(minutes=10)
HASH = re.compile(r"[a-f0-9]{64}\Z")


class BatchBlocked(ValueError):
    """Static diagnostic, never an authorization decision."""


class TrendingClient(Protocol):
    def trending_now(self) -> dict: ...


@dataclass(frozen=True, slots=True)
class Comparison:
    direct: review.ReviewBatch
    contextual: review.ReviewBatch


@dataclass(frozen=True, slots=True)
class CollectedBatch:
    comparison: Comparison
    preview: dict | None = field(repr=False)


@dataclass(frozen=True, slots=True)
class VerifiedBatch:
    comparison: Comparison
    observed_at_utc: str
    verified_at_utc: str
    outcomes: tuple[tuple[str, str], ...]
    verified: tuple[candidate.ReviewCandidate, ...] = field(repr=False)


def _now(clock: Callable[[], datetime]) -> datetime:
    value = clock()
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise BatchBlocked("INVALID_CLOCK")
    return value.astimezone(timezone.utc)


def _stamp(value: object) -> datetime:
    if type(value) is not str:
        raise BatchBlocked("INVALID_PREVIEW_TIME")
    try:
        parsed = datetime.fromisoformat(value)
        if parsed.utcoffset() is None:
            raise ValueError
        return parsed.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        raise BatchBlocked("INVALID_PREVIEW_TIME") from None


def _compare(payload, topics, now):
    # Same response, no extra HTTP requests. Only the trusted caller chooses
    # a comparison mode; neither mode is registered for publication.
    return Comparison(
        review.review_payload(payload, topics, now=now),
        review.review_payload(payload, topics, now=now, keyword_trial=True),
    )


def _chosen(comparison, keyword_trial):
    return comparison.contextual if keyword_trial else comparison.direct


def _batch_ref(topics, keyword_trial):
    return candidate._digest({
        "version": VERSION, "scope": review.SCOPE,
        "response_policy": review.response_policy_ref(
            topics, keyword_trial=keyword_trial,
        ),
        "preview_seconds": int(PREVIEW_WINDOW.total_seconds()),
        "intersection": "exact-preview-only-all-current-candidates",
        "selection": "exclude-handled-then-specificity-provider-order",
    })


def collect_batch(
    client: TrendingClient, topics: dict[str, candidate.Pair], *,
    clock: Callable[[], datetime], keyword_trial: bool = False,
    handled: frozenset[str] = frozenset(),
) -> CollectedBatch:
    """One request via caller's role-local client; no reservation authority."""
    if type(handled) is not frozenset or len(handled) > 25 or not all(
        _hash(key) for key in handled
    ):
        raise BatchBlocked("INVALID_HANDLED_KEYS")
    ref = _batch_ref(topics, keyword_trial)
    before = _now(clock)
    payload = client.trending_now()
    now = _now(clock)
    if now < before:
        raise BatchBlocked("CLOCK_REVERSED")
    comparison = _compare(payload, topics, now)
    chosen = _chosen(comparison, keyword_trial)
    # Only previously confirmed committed/skipped keys are suppressed.
    # Writer still verifies against the full fresh candidate set.
    selected = []
    for root in candidate.ROOT_ORDER:
        options = [item for item in chosen.candidates
                   if item.parent_code == root and item.case_key not in handled]
        if options:
            selected.append(min(options, key=lambda item: item.specificity))
    preview = None
    if selected:
        preview = {
            "scope": review.SCOPE, "policy_ref": ref,
            "observed_at_utc": now.isoformat(),
            "candidates": [asdict(item) for item in selected],
        }
    return CollectedBatch(comparison, preview)


def _hash(value):
    return type(value) is str and HASH.fullmatch(value) is not None


def _parse_claim(raw, ref, observed):
    if type(raw) is not dict or set(raw) != {
        item.name for item in fields(candidate.ReviewCandidate)
    }:
        raise BatchBlocked("INVALID_CANDIDATE_FIELDS")
    query = discovery._clean_text(raw["query"], limit=255)
    title = normalize_title(query) if query is not None else None
    if (
        title is None or raw["normalized_title"] != title.normalized_title
        or raw["case_key"] != candidate._digest(["KR", title.normalized_title])
        or raw["policy_ref"] != ref or not _hash(raw["observation_ref"])
        or type(raw["parent_code"]) is not str
        or type(raw["child_name"]) is not str
        or (raw["parent_code"], raw["child_name"]) not in direct.V2_PAIRS
        or raw["parent_code"] not in candidate.ROOT_ORDER
        or type(raw["specificity"]) is not int
        or not 0 <= raw["specificity"] <= 2
    ):
        raise BatchBlocked("INVALID_CANDIDATE_IDENTITY")
    started = _stamp(raw["started_at_utc"])
    if not timedelta(0) <= observed - started <= candidate.WINDOW:
        raise BatchBlocked("INVALID_CANDIDATE_TIME")
    return candidate.ReviewCandidate(**raw)


def _preview_age(now, observed):
    if not timedelta(0) <= now - observed <= PREVIEW_WINDOW:
        raise BatchBlocked("PREVIEW_EXPIRED")


def _parse_preview(preview, topics, keyword_trial, now):
    if type(preview) is not dict or set(preview) != {
        "scope", "policy_ref", "observed_at_utc", "candidates",
    }:
        raise BatchBlocked("INVALID_BATCH_FIELDS")
    if (
        preview["scope"] != review.SCOPE
        or preview["policy_ref"] != _batch_ref(topics, keyword_trial)
    ):
        raise BatchBlocked("BATCH_POLICY_MISMATCH")
    observed = _stamp(preview["observed_at_utc"])
    _preview_age(now, observed)
    raw = preview["candidates"]
    if type(raw) is not list or not 1 <= len(raw) <= len(candidate.ROOT_ORDER):
        raise BatchBlocked("INVALID_BATCH_SIZE")
    ref = candidate.policy_ref(topics, keyword_trial=keyword_trial)
    claims = tuple(_parse_claim(item, ref, observed) for item in raw)
    roots = tuple(item.parent_code for item in claims)
    if (
        roots != tuple(root for root in candidate.ROOT_ORDER if root in roots)
        or len({item.case_key for item in claims}) != len(claims)
    ):
        raise BatchBlocked("BATCH_DUPLICATE_OR_ORDER")
    return observed, claims


def verify_batch(
    client: TrendingClient, preview: object, topics: dict[str, candidate.Pair], *,
    clock: Callable[[], datetime], keyword_trial: bool = False,
) -> VerifiedBatch:
    """One independent request; never replace an unmatched selected claim."""
    before = _now(clock)
    observed, claims = _parse_preview(preview, topics, keyword_trial, before)
    payload = client.trending_now()
    now = _now(clock)
    if now < before:
        raise BatchBlocked("CLOCK_REVERSED")
    _preview_age(now, observed)
    comparison = _compare(payload, topics, now)
    current = {item.case_key: item for item in
               _chosen(comparison, keyword_trial).candidates}
    outcomes = []
    verified = []
    for claim in claims:
        match = current.get(claim.case_key)
        if match == claim:
            verified.append(match)
            outcomes.append((claim.case_key, "VERIFIED_REVIEW"))
        else:
            outcomes.append((claim.case_key, "NOT_CONFIRMED"))
    return VerifiedBatch(
        comparison, observed.isoformat(), now.isoformat(),
        tuple(outcomes), tuple(verified),
    )
