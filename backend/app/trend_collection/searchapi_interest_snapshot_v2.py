"""R20 snapshot shape and freshness; no publication authority."""

import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from hashlib import sha256

from app.external_trends.normalizer import normalize_title
from app.trend_collection import searchapi_interest_candidate_v2 as candidate
from app.trend_collection.publication_policy import POLICY_VERSION, PROFILE
from app.trend_collection.searchapi_interest import SOURCE_URL, InterestSnapshot
from app.trend_collection.searchapi_interest_contextual_v2 import V2_PAIRS
from app.trend_collection.searchapi_interest_review_v2 import SCOPE
from app.trend_collection.supply_adapter import SupplyBlocked, utc

SUMMARY = (
    "한국의 최근 24시간 Google 급상승 검색어로 확인된 주제입니다. "
    "데이터 출처: Google Trends (SearchApi 경유)."
)
HASH = re.compile(r"[a-f0-9]{64}\Z")


@dataclass(frozen=True, slots=True, kw_only=True)
class R20InterestSnapshot(InterestSnapshot):
    preview_observed_at_utc: str
    classification_policy_ref: str
    observation_ref: str
    preview_ref: str


def _hash(value):
    return type(value) is str and HASH.fullmatch(value) is not None


def _evidence_ref(snapshot):
    return candidate._digest({
        "scope": SCOPE, "identity": snapshot.candidate_identity,
        "title": snapshot.title,
        "category": [snapshot.parent_code, snapshot.child_name],
        "start": snapshot.started_at_utc,
        "policy_ref": snapshot.classification_policy_ref,
        "observation_ref": snapshot.observation_ref,
        "preview_ref": snapshot.preview_ref,
        "preview_observed_at": snapshot.preview_observed_at_utc,
        "observed_at": snapshot.observed_at_utc,
    })


def validate_r20_snapshot(snapshot: R20InterestSnapshot, now: datetime) -> None:
    """Check both observation clocks; never renew the original preview."""
    if (type(snapshot) is not R20InterestSnapshot
            or not isinstance(now, datetime) or now.utcoffset() is None
            or type(snapshot.title) is not str):
        raise SupplyBlocked("R20_SNAPSHOT_INVALID")
    title = normalize_title(snapshot.title)
    if title is None:
        raise SupplyBlocked("R20_SNAPSHOT_INVALID")
    identity = "searchapi-interest:" + candidate._digest(
        ["KR", title.normalized_title],
    )
    if (snapshot.title != title.display_title
            or snapshot.normalized_title != title.normalized_title
            or snapshot.candidate_identity != identity
            or snapshot.external_id != identity or snapshot.platform != "ETC"
            or snapshot.source_key != sha256(f"ETC:{identity}".encode()).hexdigest()
            or snapshot.source_url != SOURCE_URL or snapshot.summary != SUMMARY
            or snapshot.proposed_status != "ACTIVE" or snapshot.is_primary is not True
            or snapshot.thumbnail_url is not None or snapshot.source_title is not None
            or snapshot.related_articles != ()
            or type(snapshot.parent_code) is not str
            or type(snapshot.child_name) is not str
            or snapshot.parent_code not in candidate.ROOT_ORDER
            or (snapshot.parent_code, snapshot.child_name) not in V2_PAIRS
            or not _hash(snapshot.classification_policy_ref)
            or not _hash(snapshot.observation_ref)
            or not _hash(snapshot.preview_ref)):
        raise SupplyBlocked("R20_SNAPSHOT_INVALID")
    start = utc(snapshot.started_at_utc)
    preview = utc(snapshot.preview_observed_at_utc)
    observed = utc(snapshot.observed_at_utc)
    if snapshot.evidence_ref != _evidence_ref(snapshot):
        raise SupplyBlocked("R20_SNAPSHOT_INVALID")
    if (not start <= preview <= observed <= now
            or now - preview > timedelta(minutes=10)
            or now - start > candidate.WINDOW):
        raise SupplyBlocked("R20_SNAPSHOT_EXPIRED")


def snapshot_from_candidate(
    item: candidate.ReviewCandidate, preview_observed_at_utc: str,
    verified_at_utc: str, *, preview_ref: str,
) -> R20InterestSnapshot:
    """Only the Writer-local verified result may be passed by the caller."""
    from dataclasses import replace

    if type(item) is not candidate.ReviewCandidate or type(item.query) is not str:
        raise SupplyBlocked("R20_CANDIDATE_INVALID")
    title = normalize_title(item.query)
    if (title is None or item.normalized_title != title.normalized_title
            or item.case_key != candidate._digest(["KR", title.normalized_title])):
        raise SupplyBlocked("R20_CANDIDATE_INVALID")
    identity = "searchapi-interest:" + item.case_key
    snapshot = R20InterestSnapshot(
        profile_id=PROFILE, policy_version=POLICY_VERSION,
        target="UNBOUND_OPERATIONAL", candidate_identity=identity,
        evidence_ref="",
        title=title.display_title, normalized_title=title.normalized_title,
        summary=SUMMARY, source_url=SOURCE_URL, external_id=identity,
        source_key=sha256(f"ETC:{identity}".encode()).hexdigest(), platform="ETC",
        parent_code=item.parent_code, child_name=item.child_name,
        observed_at_utc=verified_at_utc, started_at_utc=item.started_at_utc,
        proposed_status="ACTIVE", preview_observed_at_utc=preview_observed_at_utc,
        classification_policy_ref=item.policy_ref, observation_ref=item.observation_ref,
        preview_ref=preview_ref,
    )
    snapshot = replace(snapshot, evidence_ref=_evidence_ref(snapshot))
    validate_r20_snapshot(snapshot, utc(verified_at_utc))
    return snapshot
