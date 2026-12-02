"""Independent Explore review adapter; deliberately not in the live registry."""

import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from typing import Callable
from unicodedata import normalize

from app.trend_collection.igdb_adapter import (
    GAME_FIELDS,
    IgdbBlocked,
    validate_game_metadata,
)
from app.trend_collection.searchapi_explore import (
    MAX_SELECTED,
    MAX_TOP,
    ExploreError,
    Topic,
    classify_topic,
    evidence_order,
    parameters,
    parse_related_topics,
    select_for_review,
)
from app.trend_collection.searchapi_explore_diagnostics import ExploreDiagnostics

MAX_PREVIEW_AGE = timedelta(minutes=10)
# EXP-R06: retain the role-local budget and reserve at least two attempts
# for Top if Rising does not fill the five slots.
MAX_EVIDENCE_ATTEMPTS = 8
MAX_RISING_ATTEMPTS = 6
_DIGEST = re.compile(r"[a-f0-9]{64}\Z")


@dataclass(frozen=True, slots=True)
class SubjectEvidence:
    topic_id: str
    title: str
    kind: str
    parent: str
    child: str
    entity_key: str
    digest: str


@dataclass(frozen=True, slots=True)
class ReviewedTopic:
    topic: Topic
    evidence: SubjectEvidence


@dataclass(frozen=True, slots=True)
class ReviewBatch:
    root: str
    observed_at: datetime
    items: tuple[ReviewedTopic, ...]


Resolver = Callable[[Topic, str], SubjectEvidence | None]


def _utc(value):
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise ExploreError("EXPLORE_TIME_INVALID")
    return value.astimezone(timezone.utc)


def _key(value):
    return " ".join(normalize("NFC", value).casefold().split())


def _matches(topic, root, evidence):
    if type(evidence) is not SubjectEvidence:
        return False
    if (evidence.topic_id, evidence.title, evidence.kind, evidence.parent) != (
        topic.topic_id, topic.title, topic.kind, root,
    ):
        return False
    if (not isinstance(evidence.child, str)
            or not 1 <= len(evidence.child) <= 100
            or not isinstance(evidence.entity_key, str)
            or not 1 <= len(evidence.entity_key) <= 160
            or not isinstance(evidence.digest, str)
            or not _DIGEST.fullmatch(evidence.digest)):
        return False
    proposal = classify_topic(topic, root=root)
    if proposal.category is None:
        return False
    if root == "GAME":
        # Only the independently fetched game metadata gate may establish
        # a game mapping in the future protected resolver registry.
        return (re.fullmatch(r"igdb:[1-9][0-9]{0,19}", evidence.entity_key)
                is not None and evidence.child in {
                    "모바일 게임", "PC 게임", "콘솔 게임", "기타",
                })
    return proposal.category == (root, evidence.child) or (
        proposal.category == (root, "기타")
        and evidence.child in {"한식", "중식", "일식", "양식", "드라마", "예능"}
    )


def game_evidence(topic, rows, *, expected_id):
    """Validate a reviewed external ID binding using current IGDB metadata.

    expected_id must originate in an independently verified binding, never
    guessed from title or the Collector. No popularity value is synthesized.
    """
    if (type(expected_id) is not int or not 1 <= expected_id < 10**20
            or type(rows) is not list or len(rows) != 1):
        return None
    try:
        child, _, facts = validate_game_metadata(
            rows[0], expected_id=expected_id, diversity=True,
        )
    except IgdbBlocked:
        return None
    if _key(facts["title"]) != _key(topic.title):
        return None
    import json

    digest = sha256(json.dumps(
        {"topic_id": topic.topic_id, "game_id": expected_id, "facts": facts},
        ensure_ascii=False, sort_keys=True, separators=(",", ":"),
    ).encode()).hexdigest()
    return SubjectEvidence(
        topic.topic_id, topic.title, topic.kind, "GAME", child,
        f"igdb:{expected_id}", digest,
    )


def game_lookup_query(game_id):
    """Reuse the current IGDB client's fixed ID-only query allowlist."""
    if type(game_id) is not int or not 1 <= game_id < 10**20:
        raise ExploreError("EXPLORE_GAME_BINDING_INVALID")
    return f"fields {GAME_FIELDS}; where id = ({game_id}); limit 1;"


class ExploreReviewAdapter:
    """One independent role-local field attempt; no DB or publication rights.

    Resolver and fetch must be bound by a future trusted role registry.
    This staging module cannot establish operational authorization.
    """

    def __init__(self, root, *, fetch, resolve: Resolver, diagnostics=None):
        parameters(root)
        self._root = root
        self._fetch = fetch
        self._resolve = resolve
        self._used = False
        self.diagnostics = diagnostics or ExploreDiagnostics()

    def _report(self):
        if self._used:
            raise ExploreError("EXPLORE_ROLE_BUDGET")
        self._used = True
        self.diagnostics.stage = "DISCOVERY"
        report = parse_related_topics(self._fetch(), root=self._root)
        self.diagnostics.discovered = len({
            topic.topic_id for topic in report.top + report.rising
        })
        self.diagnostics.invalid_rows = report.invalid_rows
        self.diagnostics.duplicate_rows = report.duplicate_rows
        self.diagnostics.identity_conflict = len(report.conflicting_ids)
        return report

    def _resolve_items(self, report, candidates):
        self.diagnostics.stage = "CLASSIFICATION"
        screened = {}
        for item in candidates:
            if item.topic_id not in report.conflicting_ids:
                screened.setdefault(item.topic_id, item)
        for item in screened.values():
            proposal = classify_topic(item, root=self._root)
            if proposal.category is not None:
                continue
            self.diagnostics.classification_rejected += 1
            if proposal.reason == "GENERIC_TOPIC":
                self.diagnostics.classification_generic += 1
            elif proposal.reason == "CATEGORY_CONFLICT":
                self.diagnostics.classification_root_conflict += 1
            elif proposal.reason == "GAME_SERIES_EXCLUDED":
                self.diagnostics.classification_game_series += 1
            else:
                self.diagnostics.classification_unknown_type += 1
        evidence_by_id = {}
        attempted_ids = set()
        attempts = rising_attempts = top_count = 0
        for item in candidates:
            if len(evidence_by_id) == MAX_SELECTED:
                break
            if (item.topic_id in report.conflicting_ids
                    or item.topic_id in attempted_ids
                    or classify_topic(item, root=self._root).category is None):
                continue
            if attempts == MAX_EVIDENCE_ATTEMPTS:
                break
            if item.group == "rising" and rising_attempts == MAX_RISING_ATTEMPTS:
                continue
            if item.group == "top" and top_count == MAX_TOP:
                continue
            attempted_ids.add(item.topic_id)
            attempts += 1
            rising_attempts += int(item.group == "rising")
            self.diagnostics.evidence_attempted += 1
            if item.group == "rising":
                self.diagnostics.rising_attempted += 1
            else:
                self.diagnostics.top_attempted += 1
            self.diagnostics.stage = "EVIDENCE"
            evidence = self._resolve(item, self._root)
            if _matches(item, self._root, evidence):
                evidence_by_id[item.topic_id] = evidence
                top_count += int(item.group == "top")
        # Exact entity duplication: withhold both rather than choose by rank.
        counts = {}
        for evidence in evidence_by_id.values():
            counts[evidence.entity_key] = counts.get(evidence.entity_key, 0) + 1
        self.diagnostics.entity_collision = sum(
            counts[v.entity_key] > 1 for v in evidence_by_id.values()
        )
        return {
            k: v for k, v in evidence_by_id.items()
            if counts[v.entity_key] == 1
        }

    def collect(self, now):
        stamp = _utc(now)
        report = self._report()
        # Scan past ineligible Top rows; cap accepted Top topics, not raw rows.
        evidence = self._resolve_items(report, evidence_order(report))
        selected = select_for_review(
            report, independently_eligible_ids=frozenset(evidence),
        )
        self.diagnostics.eligible = len(selected)
        return ReviewBatch(self._root, stamp, tuple(
            ReviewedTopic(item, evidence[item.topic_id]) for item in selected
        ))

    def verify(self, preview, now):
        self.diagnostics.stage = "PREVIEW"
        stamp = _utc(now)
        if (type(preview) is not ReviewBatch or preview.root != self._root
                or type(preview.items) is not tuple
                or not 1 <= len(preview.items) <= MAX_SELECTED
                or not timedelta(0) <= stamp - _utc(preview.observed_at)
                <= MAX_PREVIEW_AGE):
            raise ExploreError("EXPLORE_PREVIEW_INVALID")
        if any(
            type(row) is not ReviewedTopic or type(row.topic) is not Topic
            or not _matches(row.topic, self._root, row.evidence)
            for row in preview.items
        ):
            raise ExploreError("EXPLORE_PREVIEW_INVALID")
        by_id = {row.topic.topic_id: row for row in preview.items}
        if (len(by_id) != len(preview.items)
                or sum(row.topic.group == "top" for row in preview.items) > MAX_TOP):
            raise ExploreError("EXPLORE_PREVIEW_INVALID")
        report = self._report()
        candidates = []
        seen = set()
        for item in evidence_order(report):
            old = by_id.get(item.topic_id)
            if old is None or item.topic_id in seen:
                continue
            if (item.title, item.kind) != (old.topic.title, old.topic.kind):
                continue
            candidates.append(item)
            seen.add(item.topic_id)
        self.diagnostics.writer_mismatch = len(by_id) - len(candidates)
        fresh = self._resolve_items(report, candidates)
        eligible = frozenset(
            ident for ident, evidence in fresh.items()
            if (evidence.entity_key, evidence.parent, evidence.child)
            == (by_id[ident].evidence.entity_key, by_id[ident].evidence.parent,
                by_id[ident].evidence.child)
        )
        self.diagnostics.writer_mismatch += len(fresh) - len(eligible)
        selected = select_for_review(report, independently_eligible_ids=eligible)
        self.diagnostics.eligible = len(selected)
        return ReviewBatch(self._root, stamp, tuple(
            ReviewedTopic(item, fresh[item.topic_id]) for item in selected
        ))
