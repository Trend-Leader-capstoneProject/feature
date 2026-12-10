"""Source-bound freshness rules. Never take a time window from collector input."""

import re
from datetime import datetime, timedelta, timezone
from hashlib import sha256

from app.trend_collection.godot_release_collector import REPO
from app.trend_collection.igdb_adapter import (
    COVER_URL,
    DIVERSITY_IMAGE_SCOPE as IGDB_DIVERSITY_IMAGE_SCOPE,
    DIVERSITY_SCOPE as IGDB_DIVERSITY_SCOPE,
    IMAGE_SCOPE as IGDB_IMAGE_SCOPE,
    SCOPE as IGDB_SCOPE,
    SOURCE_ID as IGDB_SOURCE_ID,
    SOURCE_URL,
    VISITS_ID,
)
from app.trend_collection.interest_evidence import EvidenceMatch
from app.trend_collection.publication_policy import (
    ContentSnapshot,
    PopularitySnapshot,
)
from app.trend_collection.searchapi_article_reader import (
    ArticleReadBlocked,
    _allow_url,
)
from app.trend_collection.searchapi_interest import (
    ROOTS as INTEREST_ROOTS,
    SOURCE_URL as INTEREST_URL,
    WINDOW as INTEREST_WINDOW,
    InterestSnapshot,
    WikidataInterestSnapshot,
    WikidataRelatedInterestSnapshot,
    _case_key,
)
from app.trend_collection.searchapi_interest_classifier import CATALOG_PAIRS
from app.trend_collection.searchapi_interest_review_v2 import SCOPE as R20_SCOPE
from app.trend_collection.searchapi_interest_snapshot_v2 import (
    R20InterestSnapshot,
    validate_r20_snapshot,
)
from app.trend_collection.searchapi_related_articles import validate_selected_articles
from app.trend_collection.searchapi_supply_snapshot import (
    NEWS_WINDOW,
    SCOPE as NEWS_SCOPE,
    SOURCE_ID as NEWS_SOURCE_ID,
    NewsSnapshot,
)
from app.trend_collection.supply_adapter import (
    GODOT_ICON_URL,
    GODOT_IMAGE_SCOPE,
    INTEREST_HYBRID_SCOPE,
    INTEREST_RELATED_SCOPE,
    INTEREST_SCOPE,
    INTEREST_SOURCE_ID,
    INTEREST_WIKIDATA_RELATED_SCOPE,
    INTEREST_WIKIDATA_SCOPE,
    SupplyBlocked,
    utc,
)
from app.trend_collection.wikidata_resolver import BINDING as WIKIDATA_BINDING

GODOT_SCOPE = "GODOT_FACTS_LINK_V1"
PREVIEW_WINDOW = timedelta(minutes=10)
RELEASE_WINDOW = timedelta(days=7)
POPULARITY_WINDOW = timedelta(hours=48)
GAME_ID = re.compile(r"igdb-game:([1-9][0-9]{0,19})\Z")


def validate_snapshot_freshness(profile, snapshot, now: datetime) -> None:
    """Check approved source, concrete snapshot type and bounded timestamps.

    Profile.source is the only source of approved scope; the snapshot cannot
    decide its own freshness policy or convey authority.
    """
    if not isinstance(now, datetime) or now.utcoffset() is None:
        raise SupplyBlocked("INVALID_CLOCK")
    now = now.astimezone(timezone.utc)
    if type(snapshot) is R20InterestSnapshot:
        approved = profile.source(INTEREST_SOURCE_ID)
        if (approved.scope != R20_SCOPE
                or getattr(profile, "r20_mode", None) != "supply"):
            raise SupplyBlocked("R20_SCOPE_NOT_APPROVED")
        validate_r20_snapshot(snapshot, now)
        return
    if type(snapshot) is ContentSnapshot:
        source_id, scope = REPO, GODOT_SCOPE
        if (not isinstance(snapshot.candidate_identity, str)
                or not re.fullmatch(
                    rf"github-release:{re.escape(REPO)}:[1-9][0-9]{{0,19}}",
                    snapshot.candidate_identity,
                )):
            raise SupplyBlocked("SOURCE_SNAPSHOT_MISMATCH")
        reference_time = snapshot.source_published_at
        window = RELEASE_WINDOW
    elif type(snapshot) is PopularitySnapshot:
        source_id, scope = IGDB_SOURCE_ID, IGDB_SCOPE
        children = {"PC 게임", "모바일 게임", "콘솔 게임"}
        approved_scope = profile.source(source_id).scope
        if approved_scope in {IGDB_DIVERSITY_SCOPE, IGDB_DIVERSITY_IMAGE_SCOPE}:
            scope = approved_scope
            children.add("기타")
        identity = snapshot.candidate_identity
        if (
            not isinstance(identity, str)
            or GAME_ID.fullmatch(identity) is None
            or type(snapshot.metric_id) is not int
            or snapshot.metric_id != VISITS_ID
            or type(snapshot.rank) is not int or not 1 <= snapshot.rank <= 20
            or snapshot.parent_code != "GAME"
            or snapshot.child_name not in children
            or not isinstance(snapshot.source_url, str)
            or SOURCE_URL.fullmatch(snapshot.source_url) is None
        ):
            raise SupplyBlocked("SOURCE_SNAPSHOT_MISMATCH")
        reference_time = snapshot.calculated_at_utc
        window = POPULARITY_WINDOW
    elif type(snapshot) in (
        InterestSnapshot, WikidataInterestSnapshot, WikidataRelatedInterestSnapshot,
    ):
        source_id, scope = INTEREST_SOURCE_ID, INTEREST_SCOPE
        if (
            not isinstance(snapshot.candidate_identity, str)
            or re.fullmatch(
                r"searchapi-interest:[a-f0-9]{64}", snapshot.candidate_identity,
            ) is None
            or not isinstance(snapshot.title, str)
            or snapshot.candidate_identity != "searchapi-interest:" + _case_key(
                snapshot.title,
            )
            or snapshot.source_url != INTEREST_URL
            or snapshot.parent_code not in INTEREST_ROOTS
            or not isinstance(snapshot.child_name, str)
            or not 1 <= len(snapshot.child_name.strip()) <= 255
        ):
            raise SupplyBlocked("SOURCE_SNAPSHOT_MISMATCH")
        approved = profile.source(source_id)
        if type(snapshot) in (
            WikidataInterestSnapshot, WikidataRelatedInterestSnapshot,
        ):
            combined = type(snapshot) is WikidataRelatedInterestSnapshot
            scope = (
                INTEREST_WIKIDATA_RELATED_SCOPE if combined else INTEREST_WIKIDATA_SCOPE
            )
            pair = (snapshot.parent_code, snapshot.child_name)
            evidence = snapshot.classification_evidence
            if (
                approved.scope != scope
                or not getattr(approved, "evidence_rights_ref", None)
                or (not combined and snapshot.related_articles)
                or snapshot.source_title is not None
                or pair not in CATALOG_PAIRS
                or (evidence is not None and (
                    type(evidence) is not EvidenceMatch
                    or not isinstance(evidence.query, str)
                    or _case_key(evidence.query) != _case_key(snapshot.title)
                    or (evidence.parent_code, evidence.child_name) != pair
                    or pair not in WIKIDATA_BINDING.category_pairs
                    or not isinstance(evidence.evidence_ref, str)
                    or re.fullmatch(r"[a-f0-9]{64}", evidence.evidence_ref) is None
                ))
            ):
                raise SupplyBlocked("WIKIDATA_SNAPSHOT_INVALID")
            if combined:
                try:
                    validate_selected_articles(
                        snapshot.related_articles, topic=snapshot.title,
                        observed=utc(snapshot.observed_at_utc),
                        rules=approved.article_rules,
                    )
                    if any(
                        article.title is not None
                        for article in snapshot.related_articles
                    ):
                        raise ValueError("ARTICLE_TITLE_SCOPE_NOT_APPROVED")
                except (TypeError, ValueError, OverflowError, AttributeError):
                    raise SupplyBlocked("ARTICLE_SNAPSHOT_INVALID") from None
        elif approved.scope == INTEREST_RELATED_SCOPE:
            scope = INTEREST_RELATED_SCOPE
            try:
                validate_selected_articles(
                    snapshot.related_articles, topic=snapshot.title,
                    observed=utc(snapshot.observed_at_utc),
                    rules=approved.article_rules,
                )
            except (TypeError, ValueError, OverflowError, AttributeError):
                raise SupplyBlocked("ARTICLE_SNAPSHOT_INVALID") from None
        elif snapshot.related_articles:
            raise SupplyBlocked("ARTICLE_SCOPE_NOT_APPROVED")
        elif approved.scope == INTEREST_HYBRID_SCOPE:
            scope = INTEREST_HYBRID_SCOPE
        reference_time = snapshot.started_at_utc
        window = INTEREST_WINDOW
    elif type(snapshot) is NewsSnapshot:
        source_id, scope = NEWS_SOURCE_ID, NEWS_SCOPE
        if (
            not isinstance(snapshot.candidate_identity, str)
            or re.fullmatch(
                r"searchapi-event:[a-z0-9_:-]{1,120}",
                snapshot.candidate_identity,
            ) is None
            or snapshot.parent_code not in {
                "ENTERTAINMENT", "GAME", "IT_DIGITAL", "FOOD", "BEAUTY", "FASHION",
            }
            or not isinstance(snapshot.child_name, str)
            or not 1 <= len(snapshot.child_name.strip()) <= 255
        ):
            raise SupplyBlocked("SOURCE_SNAPSHOT_MISMATCH")
        try:
            _allow_url(snapshot.source_url)
        except ArticleReadBlocked:
            raise SupplyBlocked("SOURCE_SNAPSHOT_MISMATCH") from None
        reference_time = snapshot.source_published_at
        window = NEWS_WINDOW
    else:
        raise SupplyBlocked("SNAPSHOT_TYPE_NOT_SUPPORTED")
    approved_scope = profile.source(source_id).scope
    thumbnail = snapshot.thumbnail_url
    if type(snapshot) is ContentSnapshot and approved_scope == GODOT_IMAGE_SCOPE:
        scope = GODOT_IMAGE_SCOPE
        if thumbnail != GODOT_ICON_URL and thumbnail is not None:
            raise SupplyBlocked("THUMBNAIL_SNAPSHOT_INVALID")
    elif type(snapshot) is PopularitySnapshot and approved_scope in {
        IGDB_IMAGE_SCOPE, IGDB_DIVERSITY_IMAGE_SCOPE,
    }:
        scope = approved_scope
        if thumbnail is not None and (
            not isinstance(thumbnail, str) or COVER_URL.fullmatch(thumbnail) is None
        ):
            raise SupplyBlocked("THUMBNAIL_SNAPSHOT_INVALID")
    elif thumbnail is not None:
        raise SupplyBlocked("THUMBNAIL_SCOPE_NOT_APPROVED")
    if (
        approved_scope != scope
        or snapshot.external_id != snapshot.candidate_identity
        or snapshot.platform != "ETC"
        or snapshot.source_key != sha256(
            f"ETC:{snapshot.external_id}".encode("utf-8"),
        ).hexdigest()
    ):
        raise SupplyBlocked("SOURCE_SNAPSHOT_MISMATCH")
    try:
        preview_age = now - utc(snapshot.observed_at_utc)
        source_age = now - utc(reference_time)
    except (TypeError, ValueError, OverflowError):
        raise SupplyBlocked("SNAPSHOT_EXPIRED") from None
    if not (timedelta(0) <= preview_age <= PREVIEW_WINDOW
            and timedelta(0) <= source_age <= window):
        raise SupplyBlocked("SNAPSHOT_EXPIRED")
