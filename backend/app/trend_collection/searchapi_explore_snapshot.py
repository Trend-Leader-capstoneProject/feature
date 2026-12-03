"""Explore storage projection, without operational approval or database access."""

import re
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from hashlib import sha256

from app.external_trends.normalizer import normalize_title
from app.trend_collection.publication_policy import _digest
from app.trend_collection.searchapi_explore import (
    CATEGORIES,
    MAX_SELECTED,
    MAX_TOP,
    ExploreError,
    Topic,
)
from app.trend_collection.searchapi_explore_adapter import (
    MAX_PREVIEW_AGE,
    ReviewBatch,
    ReviewedTopic,
    _matches,
)

PREFIX = "searchapi-explore-topic:"
VISIBILITY_WINDOW = timedelta(hours=48)
SLOT_SECONDS = 12 * 3600
_TOPIC = re.compile(r"/[mg]/[A-Za-z0-9_]{1,96}\Z")
_ENTITY = re.compile(r"(?:wikidata:Q|igdb:)[1-9][0-9]{0,19}\Z")


@dataclass(frozen=True, slots=True)
class ExploreItem:
    candidate_identity: str
    entity_key: str
    external_id: str
    source_key: str
    title: str
    normalized_title: str
    source_url: str
    summary: str
    child_name: str
    evidence_ref: str


def field_batch_id(root, slot):
    return "explore-" + sha256(f"{root}:{slot}".encode("ascii")).hexdigest()


@dataclass(frozen=True, slots=True)
class ExploreField:
    root: str
    slot: int
    observed_at: datetime
    items: tuple[ExploreItem, ...]

    @property
    def batch_id(self):
        # Slot belongs to the future protected scheduler, never a user input.
        return field_batch_id(self.root, self.slot)

    @property
    def digest(self):
        return _digest({
            "contract": "explore-field-v1",
            "root": self.root, "slot": self.slot,
            "observed_at": self.observed_at.isoformat(),
            "items": [asdict(item) for item in self.items],
        })


def _utc(value):
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise ExploreError("EXPLORE_TIME_INVALID")
    return value.astimezone(timezone.utc)


def source_url(root):
    # The actual discovery surface, not a fabricated original article.
    return (
        "https://trends.google.com/trends/explore?"
        f"date=now%207-d&geo=KR&cat={CATEGORIES[root]}&hl=ko"
    )


def observation_summary(group):
    if group == "rising":
        label = "급상승 검색 주제"
    elif group == "top":
        label = "인기 검색 주제"
    else:
        raise ExploreError("EXPLORE_GROUP_INVALID")
    # Numeric values, raw response, and publication dates are not persisted.
    return f"Google Trends 대한민국 최근 7일 {label} 관측."


def project_field(batch, *, slot, now):
    """Project a fresh independently reviewed batch, not an authorization.

    Slot is a positive protected ordinal; its scheduling/time association
    must be verified by the operational caller. No operational registry here.
    """
    current = _utc(now)
    if (type(batch) is not ReviewBatch or batch.root not in CATEGORIES
            or type(slot) is not int or not 1 <= slot < 10**18
            or type(batch.items) is not tuple
            or not 1 <= len(batch.items) <= MAX_SELECTED
            or not timedelta(0) <= current - _utc(batch.observed_at)
            <= MAX_PREVIEW_AGE):
        raise ExploreError("EXPLORE_FIELD_INVALID")
    items = []
    topics, entities, titles = set(), set(), set()
    top_count = 0
    for row in batch.items:
        if (type(row) is not ReviewedTopic or type(row.topic) is not Topic
                or not _matches(row.topic, batch.root, row.evidence)):
            raise ExploreError("EXPLORE_FIELD_ITEM_INVALID")
        topic, evidence = row.topic, row.evidence
        if (not _TOPIC.fullmatch(topic.topic_id)
                or not _ENTITY.fullmatch(evidence.entity_key)
                or (batch.root == "GAME") != evidence.entity_key.startswith("igdb:")
                or topic.group not in {"top", "rising"}):
            raise ExploreError("EXPLORE_FIELD_ITEM_INVALID")
        title = normalize_title(topic.title)
        if title is None or not topic.title.isprintable():
            raise ExploreError("EXPLORE_FIELD_ITEM_INVALID")
        top_count += int(topic.group == "top")
        if (topic.topic_id in topics or evidence.entity_key in entities
                or title.normalized_title in titles or top_count > MAX_TOP):
            raise ExploreError("EXPLORE_FIELD_DUPLICATE")
        topics.add(topic.topic_id)
        entities.add(evidence.entity_key)
        titles.add(title.normalized_title)
        # Persist both immutable bindings in the existing external_id column.
        # source_key follows the existing ETC:external_id hash contract.
        external_id = f"{topic.identity}:{evidence.entity_key}"
        items.append(ExploreItem(
            topic.identity, evidence.entity_key, external_id,
            sha256(f"ETC:{external_id}".encode()).hexdigest(),
            title.display_title, title.normalized_title,
            source_url(batch.root), observation_summary(topic.group),
            evidence.child, evidence.digest,
        ))
    return ExploreField(
        batch.root, slot, _utc(batch.observed_at).replace(microsecond=0),
        tuple(items),
    )
