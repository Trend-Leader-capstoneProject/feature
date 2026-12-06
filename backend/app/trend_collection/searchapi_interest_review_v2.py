"""R20-B review-only response binding; no network, DB or publish authority."""

from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from app.external_trends.normalizer import normalize_title
from app.trend_collection import (
    searchapi_discovery as discovery,
    searchapi_interest_candidate_v2 as candidate,
)

SCOPE = "SEARCHAPI_KR_INTEREST_CONTEXTUAL_V2"
VERSION = "interest-response-review-v2-1"
MAX_ROWS = 1024


@dataclass(frozen=True, slots=True)
class ReviewBatch:
    policy_ref: str
    raw_total: int
    duplicate_groups: int
    outcomes: tuple[tuple[str, int], ...]
    keyword_statuses: tuple[tuple[str, int], ...]
    candidates: tuple[candidate.ReviewCandidate, ...] = field(repr=False)
    selected: tuple[candidate.ReviewCandidate, ...] = field(repr=False)


def _query_group(row: object) -> str | None:
    if type(row) is not dict:
        return None
    query = discovery._clean_text(row.get("query"), limit=255)
    if query is None:
        return None
    title = normalize_title(query)
    # Withhold both legacy casefold duplicates and normalized-title duplicates.
    return title.normalized_title.casefold() if title is not None else None


def review_payload(
    payload: object, topics: dict[str, candidate.Pair], *, now: datetime,
    keyword_trial: bool = False,
) -> ReviewBatch:
    """Reuse row validation without legacy truncation or first-wins dedup.

    Caller supplies one already byte-bounded provider response. All original
    rows participate in duplicate screening, including unusable siblings.
    This path is not registered as an operational adapter.
    """
    if type(payload) is not dict or type(payload.get("trends")) is not list:
        raise discovery.SearchApiDiscoveryError("INVALID_TREND_RESPONSE")
    params = payload.get("search_parameters")
    envelope = {"search_parameters": params, "trends": []}
    discovery.parse_trending_now(envelope, now=now)
    rows = payload["trends"]
    if len(rows) > MAX_ROWS:
        raise discovery.SearchApiDiscoveryError("V2_ROW_LIMIT")
    ref = candidate._digest({
        "scope": SCOPE, "version": VERSION, "max_rows": MAX_ROWS,
        "candidate_policy": candidate.policy_ref(
            topics, keyword_trial=keyword_trial,
        ),
        "duplicate_policy": "all-clean-raw-query-groups-normalized-casefold",
        "news_token_required": False,
    })
    groups = Counter(key for row in rows if (key := _query_group(row)) is not None)
    outcomes: Counter[str] = Counter()
    keyword_statuses: Counter[str] = Counter()
    assessments: list[candidate.CandidateAssessment] = []
    for row in rows:
        diagnostics: Counter[str] = Counter()
        # For inactive/missing state, reuse the existing ended-trend handling.
        # For active rows, bypass only the old four-root interest filter.
        inactive = type(row) is not dict or row.get("is_active") is not True
        leads = discovery.parse_trending_now(
            {"search_parameters": params, "trends": [row]}, now=now,
            allow_missing_news_token=True, interest_only=inactive,
            diagnostics=diagnostics,
        )
        if not leads:
            diagnostics.pop("raw_total", None)
            if sum(diagnostics.values()) != 1:
                raise discovery.SearchApiDiscoveryError("V2_ROW_OUTCOME_INVALID")
            outcomes.update(diagnostics)
            continue
        lead = leads[0]
        if not lead.possible_root_codes <= set(candidate.ROOT_ORDER):
            outcomes["OUT_OF_SCOPE"] += 1
            continue
        if not timedelta(0) <= now - lead.started_at_utc <= candidate.WINDOW:
            outcomes["STALE_TREND"] += 1
            continue
        if groups[_query_group(row)] > 1:
            outcomes["DUPLICATE_QUERY"] += 1
            continue
        assessment = candidate.assess_candidate(
            lead, row, topics, now=now, keyword_trial=keyword_trial,
        )
        assessments.append(assessment)
        outcomes[assessment.reason] += 1
        keyword_statuses[assessment.keywords.status] += 1
    return ReviewBatch(
        ref, len(rows), sum(count > 1 for count in groups.values()),
        tuple(sorted(outcomes.items())), tuple(sorted(keyword_statuses.items())),
        tuple(item.candidate for item in assessments if item.candidate is not None),
        candidate.select_candidates(assessments),
    )
