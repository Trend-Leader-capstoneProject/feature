"""Google Trends observation adapter; no operational approval or DB access.

The trusted topic catalog is injected by the caller, never by a preview.
Collector and Writer must have independently bound clients and catalogs.
"""

import re
from collections import Counter
from collections.abc import Mapping
from dataclasses import asdict, dataclass, fields, replace
from datetime import datetime, timedelta, timezone
from hashlib import sha256

from app.external_trends.normalizer import normalize_title
from app.trend_collection.interest_evidence import (
    EVIDENCE_CONTRACT_VERSION,
    SELECTION_VERSION,
    EvidenceBinding,
    EvidenceMatch,
    EvidenceRequest,
    EvidenceResolver,
    pending_index,
)
from app.trend_collection.publication_policy import (
    POLICY_VERSION,
    PROFILE,
    _digest,
)
from app.trend_collection.searchapi_discovery import (
    SearchApiDiscoveryError,
    TrendingLead,
    parse_official_search_links,
    parse_trending_now,
)
from app.trend_collection.searchapi_interest_classifier import (
    BLOCKED,
    CATALOG_PAIRS,
    CONTEXTUAL_ANCHORS,
    CONTEXTUAL_BLOCKED,
    CONTEXTUAL_MARKER,
    CONTEXTUAL_SUBJECT_LENGTH,
    CONTEXTUAL_VERSION,
    MODIFIERS,
    RULES,
    VERSION as CLASSIFIER_VERSION,
    ClassificationDecision,
    classify,
)
from app.trend_collection.searchapi_official_content import (
    EVIDENCE_VERSION,
    OfficialContentEvidence,
    _detail_url,
    classify_official_content,
)
from app.trend_collection.searchapi_official_reader import OfficialContentReader
from app.trend_collection.searchapi_related_articles import (
    ArticleLinkRule,
    RelatedArticle,
    RelatedNewsResult,
    fetch_related_articles,
)
from app.trend_collection.supply_adapter import (
    INTEREST_HYBRID_SCOPE,
    INTEREST_SCOPE,
    INTEREST_SOURCE_ID,
    INTEREST_WIKIDATA_RELATED_SCOPE,
    INTEREST_WIKIDATA_SCOPE,
    SupplyBlocked,
    utc,
)
from app.trend_collection.wikidata_client import WikidataClient
from app.trend_collection.wikidata_resolver import WikidataResolver

SOURCE_ID = INTEREST_SOURCE_ID
SCOPE = INTEREST_SCOPE
# Not registered or accepted by the production role/profile boundary.
OFFICIAL_SCOPE = "SEARCHAPI_KR_INTEREST_OFFICIAL_V1"
CONTEXTUAL_SCOPE = "SEARCHAPI_KR_INTEREST_CONTEXTUAL_V1"
EVIDENCE_SCOPE = "SEARCHAPI_KR_INTEREST_EVIDENCE_V1"
SOURCE_URL = "https://trends.google.com/trending?geo=KR&hl=ko&hours=24"
WINDOW = timedelta(hours=24)
PREVIEW_WINDOW = timedelta(minutes=10)
ROOTS = frozenset({"FOOD", "FASHION", "BEAUTY", "ENTERTAINMENT"})


@dataclass(frozen=True, slots=True)
class InterestSnapshot:
    profile_id: str
    policy_version: str
    target: str
    candidate_identity: str
    evidence_ref: str
    title: str
    normalized_title: str
    summary: str
    source_url: str
    external_id: str
    source_key: str
    platform: str
    parent_code: str
    child_name: str
    observed_at_utc: str
    started_at_utc: str
    proposed_status: str
    is_primary: bool = True
    thumbnail_url: None = None
    source_title: None = None
    related_articles: tuple[RelatedArticle, ...] = ()

    @property
    def content_digest(self) -> str:
        payload = asdict(self)
        if not self.related_articles:
            # Preserve the existing observation-only digest.
            payload.pop("related_articles")
        return _digest(payload)


@dataclass(frozen=True, slots=True)
class ContextualInterestSnapshot(InterestSnapshot):
    """Staging-only type; existing freshness/Writer rejects it."""


@dataclass(frozen=True, slots=True)
class EvidenceInterestSnapshot(InterestSnapshot):
    """Staging-only type; existing freshness/Writer rejects it."""

    classification_evidence: EvidenceMatch | None = None


@dataclass(frozen=True, slots=True)
class WikidataInterestSnapshot(EvidenceInterestSnapshot):
    """Operational type; only the new approved scope may persist it."""


@dataclass(frozen=True, slots=True)
class WikidataRelatedInterestSnapshot(WikidataInterestSnapshot):
    """Separate authority for classification evidence and optional News."""


@dataclass(frozen=True, slots=True)
class OfficialInterestSnapshot(InterestSnapshot):
    """Staging-only type; existing freshness/Writer rejects it."""

    official_evidence: OfficialContentEvidence | None = None


def _clock(now: datetime) -> datetime:
    if not isinstance(now, datetime) or now.utcoffset() is None:
        raise SupplyBlocked("INTEREST_CLOCK_INVALID")
    return now.astimezone(timezone.utc)


def _case_key(query: str) -> str:
    title = normalize_title(query)
    if title is None:
        raise SupplyBlocked("INTEREST_TOPIC_INVALID")
    # One subject per existing unique-title / source identity contract.
    return _digest(["KR", title.normalized_title])


def _valid_evidence_binding(binding: object) -> bool:
    if type(binding) is not EvidenceBinding:
        return False
    if any(
        type(value) is not str or re.fullmatch(r"[a-zA-Z0-9._:-]{1,100}", value)
        is None for value in (binding.source_id, binding.policy_version)
    ):
        return False
    pairs = binding.category_pairs
    return (
        type(pairs) is tuple and bool(pairs)
        and all(
            type(pair) is tuple and len(pair) == 2
            and all(type(value) is str for value in pair)
            and pair in CATALOG_PAIRS
            and (
                pair[1] != "기타"
                or (
                    pair == ("ENTERTAINMENT", "기타")
                    and binding.source_id == "wikidata"
                    and binding.policy_version == "wikidata-evidence-1"
                )
            )
            for pair in pairs
        )
        and tuple(sorted(set(pairs))) == pairs
    )


class SearchInterestAdapter:
    """Interest observations only; legacy catalog or approved hybrid policy."""

    scope = SCOPE

    def __init__(
        self, client, *, topics: Mapping[str, tuple[str, str]], clock=None,
        allow_missing_news_token: bool = False, hybrid: bool = False,
        official_reader: OfficialContentReader | None = None,
        contextual: bool = False,
        evidence_resolver: EvidenceResolver | None = None,
    ):
        if not callable(getattr(client, "trending_now", None)):
            raise SupplyBlocked("INTEREST_CLIENT_REQUIRED")
        self._client = client
        self._topics = dict(topics)
        self._hybrid = hybrid
        self.scope = INTEREST_HYBRID_SCOPE if hybrid else SCOPE
        if official_reader is not None:
            if not hybrid or type(official_reader) is not OfficialContentReader:
                raise SupplyBlocked("OFFICIAL_READER_SCOPE_INVALID")
            self.scope = OFFICIAL_SCOPE
        if type(contextual) is not bool or (
            contextual and (not hybrid or official_reader is not None)
        ):
            raise SupplyBlocked("CONTEXTUAL_SCOPE_INVALID")
        self._contextual = contextual
        if contextual:
            self.scope = CONTEXTUAL_SCOPE
        self._evidence_resolver = evidence_resolver
        self._evidence_binding: EvidenceBinding | None = None
        if evidence_resolver is not None:
            if not contextual or official_reader is not None:
                raise SupplyBlocked("EVIDENCE_SCOPE_INVALID")
            binding = getattr(evidence_resolver, "binding", None)
            if not _valid_evidence_binding(binding) or not callable(
                getattr(evidence_resolver, "resolve", None)
            ):
                raise SupplyBlocked("EVIDENCE_BINDING_INVALID")
            self._evidence_binding = binding
            self.scope = EVIDENCE_SCOPE
        self._official_reader = official_reader
        self._allow_missing_news_token = allow_missing_news_token or hybrid
        self.diagnostics: dict[str, int] = {}
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        for query, category in self._topics.items():
            if (
                not isinstance(query, str) or not query
                or normalize_title(query) is None
                or type(category) is not tuple or len(category) != 2
                or not isinstance(category[0], str) or category[0] not in ROOTS
                or not isinstance(category[1], str)
                or not 1 <= len(category[1].strip()) <= 255
            ):
                raise SupplyBlocked("INTEREST_CATALOG_INVALID")
        self._policy_ref = _digest({
            "version": CONTEXTUAL_VERSION if contextual else CLASSIFIER_VERSION,
            "catalog": self._topics,
            "rules": sorted((list(pair), terms) for pair, terms in RULES.items()),
            "modifiers": sorted(MODIFIERS),
            "blocked": sorted(BLOCKED),
            **({
                "evidence_contract": EVIDENCE_CONTRACT_VERSION,
                "selection_version": SELECTION_VERSION,
                "evidence_binding": asdict(self._evidence_binding),
            } if self._evidence_binding is not None else {}),
            **({
                "contextual_anchors": CONTEXTUAL_ANCHORS,
                "contextual_blocked": sorted(CONTEXTUAL_BLOCKED),
                "contextual_marker": CONTEXTUAL_MARKER,
                "contextual_subject_length": CONTEXTUAL_SUBJECT_LENGTH,
            } if contextual else {}),
            **(
                {"official_evidence_version": EVIDENCE_VERSION}
                if official_reader is not None else {}
            ),
        }) if hybrid else None

    def _classify(self, lead: TrendingLead) -> ClassificationDecision:
        return classify(lead, self._topics, contextual=self._contextual)

    def _eligible(self, lead: TrendingLead, now: datetime) -> bool:
        if self._hybrid:
            return (
                lead.is_active and timedelta(0) <= now - lead.started_at_utc <= WINDOW
                and self._classify(lead).eligible
            )
        category = self._topics.get(lead.query)
        return (
            category is not None
            and category[0] in lead.possible_root_codes
            and lead.is_active
            and timedelta(0) <= now - lead.started_at_utc <= WINDOW
        )

    def _evidence_request(self, lead: TrendingLead) -> EvidenceRequest | None:
        if self._evidence_binding is None or not self._classify(lead).needs_evidence:
            return None
        pairs = tuple(
            pair for pair in self._evidence_binding.category_pairs
            if pair[0] in lead.possible_root_codes
        )
        return EvidenceRequest(lead.query, pairs) if pairs else None

    def _resolve_evidence(self, lead: TrendingLead) -> EvidenceMatch | None:
        request = self._evidence_request(lead)
        if request is None:
            return None
        resolver = self._evidence_resolver
        if resolver is None or resolver.binding != self._evidence_binding:
            raise SupplyBlocked("EVIDENCE_BINDING_CHANGED")
        result = resolver.resolve(request)
        if result is None:
            return None
        if (
            type(result) is not EvidenceMatch
            or type(result.query) is not str or result.query != request.query
            or type(result.parent_code) is not str
            or type(result.child_name) is not str
            or (result.parent_code, result.child_name) not in request.category_pairs
            or type(result.evidence_ref) is not str
            or re.fullmatch(r"[a-f0-9]{64}", result.evidence_ref) is None
        ):
            raise SupplyBlocked("EVIDENCE_RESULT_INVALID")
        return result

    def _preview(
        self, lead: TrendingLead, observed: datetime,
        evidence: OfficialContentEvidence | EvidenceMatch | None = None,
    ) -> dict:
        preview = {
            "source_id": SOURCE_ID,
            "scope": self.scope,
            "case_key": _case_key(lead.query),
            "query": lead.query,
            "started_at_utc": lead.started_at_utc.isoformat(),
            "observed_at_utc": observed.isoformat(),
        }
        if self._hybrid:
            decision = self._classify(lead)
            preview["classification"] = asdict(decision)
            preview["classification"]["rule_ids"] = list(decision.rule_ids)
            preview["classification_policy_ref"] = self._policy_ref
        if self._official_reader is not None:
            preview["official_evidence"] = asdict(evidence) if evidence else None
            if evidence is not None:
                preview["classification"] = {
                    "parent_code": evidence.parent_code,
                    "child_name": evidence.child_name,
                    "method": "OFFICIAL_CONTENT",
                    "reason_code": "ELIGIBLE",
                    "rule_ids": [],
                }
        if self._evidence_resolver is not None:
            preview["classification_evidence"] = asdict(evidence) if evidence else None
            if evidence is not None:
                preview["classification"] = {
                    "parent_code": evidence.parent_code,
                    "child_name": evidence.child_name,
                    "method": "SOURCE_EVIDENCE",
                    "reason_code": "ELIGIBLE",
                    "rule_ids": [],
                }
        return preview

    def _read_evidence(
        self, lead: TrendingLead, url: str,
    ) -> OfficialContentEvidence | None:
        if self._official_reader is None or not _detail_url(url):
            return None
        if not self._classify(lead).needs_evidence:
            return None
        if "ENTERTAINMENT" not in lead.possible_root_codes:
            return None
        html = self._official_reader.read(url)
        if html is None:
            return None
        return classify_official_content(
            lead, self._topics, source_url=url, html=html,
        )

    def _discover_evidence(
        self, lead: TrendingLead,
    ) -> OfficialContentEvidence | None:
        try:
            links = parse_official_search_links(
                self._client.official_search(lead.query, content_page=True),
                topic=lead.query, content_page=True,
            )
        except SearchApiDiscoveryError:
            return None
        url = next((url for url in links if _detail_url(url)), None)
        return self._read_evidence(lead, url) if url is not None else None

    def collect_preview(
        self, *, after_case_key=None, opportunity: int | None = None,
    ) -> dict | None:
        if self._evidence_resolver is not None:
            if type(opportunity) is not int or opportunity < 1:
                raise SupplyBlocked("INVALID_INTEREST_OPPORTUNITY")
        elif opportunity is not None:
            raise SupplyBlocked("EVIDENCE_SCOPE_INVALID")
        if after_case_key is not None and (
            not self._hybrid or not isinstance(after_case_key, str)
            or re.fullmatch(r"[a-f0-9]{64}", after_case_key) is None
        ):
            raise SupplyBlocked("INTEREST_CURSOR_INVALID")
        now = _clock(self._clock())
        counts = Counter()
        leads = parse_trending_now(
            self._client.trending_now(), now=now,
            allow_missing_news_token=self._allow_missing_news_token,
            interest_only=self._hybrid,
            diagnostics=counts if self._hybrid else None,
        )
        if not self._hybrid:
            for lead in leads:
                if self._eligible(lead, now):
                    return self._preview(lead, now)
            return None
        eligible = []
        pending = []
        for lead in leads:
            decision = self._classify(lead)
            counts[decision.method if decision.eligible else decision.reason_code] += 1
            if decision.eligible:
                eligible.append(lead)
            elif decision.needs_evidence and (
                self._evidence_request(lead) is not None
                if self._evidence_resolver is not None
                else "ENTERTAINMENT" in lead.possible_root_codes
            ):
                pending.append(lead)
        self.diagnostics = {"examined": len(leads), "eligible": len(eligible), **counts}
        if self._evidence_resolver is not None:
            index = pending_index(
                opportunity, direct=bool(eligible), count=len(pending),
            )
            if index is not None:
                self.diagnostics["EVIDENCE_ATTEMPT"] = 1
                lead = pending[index]
                evidence = self._resolve_evidence(lead)
                if evidence is not None:
                    self.diagnostics["eligible"] += 1
                    self.diagnostics["SOURCE_EVIDENCE"] = 1
                    return self._preview(lead, now, evidence)
                self.diagnostics["EVIDENCE_MISS"] = 1
            if not eligible:
                return None
        if not eligible:
            if self._official_reader is None or not pending:
                return None
            # One candidate per cycle; avoid a permanently stuck first miss.
            # This is a selection heuristic, not evidence or a posting rule.
            lead = pending[int(now.timestamp()) // 21600 % len(pending)]
            evidence = self._discover_evidence(lead)
            if evidence is None:
                return None
            self.diagnostics["eligible"] = 1
            self.diagnostics["OFFICIAL_CONTENT"] = 1
            return self._preview(lead, now, evidence)
        index = next((
            i + 1 for i, lead in enumerate(eligible)
            if _case_key(lead.query) == after_case_key
        ), 0)
        return self._preview(eligible[index % len(eligible)], now)

    def verify(self, preview: dict, now: datetime) -> InterestSnapshot:
        now = _clock(now)
        lead, evidence = self._verified_lead(preview, now)
        return self._snapshot(lead, now, evidence)

    def verify_with_news(
        self, preview: dict, now: datetime, *, rules: tuple[ArticleLinkRule, ...],
    ) -> tuple[InterestSnapshot, RelatedNewsResult]:
        """Caller must bind the independently approved Writer scope."""
        if self._hybrid:
            raise SupplyBlocked("ARTICLE_SCOPE_NOT_APPROVED")
        now = _clock(now)
        lead, evidence = self._verified_lead(preview, now)
        snapshot = self._snapshot(lead, now, evidence)
        news = fetch_related_articles(self._client, lead=lead, now=now, rules=rules)
        return replace(snapshot, related_articles=news.articles), news

    def _verified_lead(
        self, preview: dict, now: datetime,
    ) -> tuple[TrendingLead, OfficialContentEvidence | EvidenceMatch | None]:
        now = _clock(now)
        keys = {
            "source_id", "scope", "case_key", "query",
            "started_at_utc", "observed_at_utc",
        }
        if self._hybrid:
            keys |= {"classification", "classification_policy_ref"}
        if self._official_reader is not None:
            keys.add("official_evidence")
        if self._evidence_resolver is not None:
            keys.add("classification_evidence")
        if (
            type(preview) is not dict or set(preview) != keys
            or preview["source_id"] != SOURCE_ID or preview["scope"] != self.scope
            or not isinstance(preview["query"], str)
            or (not self._hybrid and preview["query"] not in self._topics)
            or (
                self._hybrid
                and preview["classification_policy_ref"] != self._policy_ref
            )
            or preview["case_key"] != _case_key(preview["query"])
        ):
            raise SupplyBlocked("INTEREST_PREVIEW_INVALID")
        claimed = preview.get("official_evidence")
        if claimed is not None and (
            type(claimed) is not dict
            or set(claimed) != {
                "source_url", "parent_code", "child_name", "evidence_ref",
            }
            or not _detail_url(claimed["source_url"])
            or claimed["parent_code"] != "ENTERTAINMENT"
            or claimed["child_name"] not in ("드라마", "예능", "영화")
            or not isinstance(claimed["evidence_ref"], str)
            or re.fullmatch(r"[a-f0-9]{64}", claimed["evidence_ref"]) is None
        ):
            raise SupplyBlocked("INTEREST_PREVIEW_INVALID")
        source_claim = preview.get("classification_evidence")
        if source_claim is not None and (
            self._evidence_binding is None
            or type(source_claim) is not dict
            or set(source_claim) != {
                "query", "parent_code", "child_name", "evidence_ref",
            }
            or source_claim["query"] != preview["query"]
            or type(source_claim["parent_code"]) is not str
            or type(source_claim["child_name"]) is not str
            or (source_claim["parent_code"], source_claim["child_name"])
            not in self._evidence_binding.category_pairs
            or type(source_claim["evidence_ref"]) is not str
            or re.fullmatch(r"[a-f0-9]{64}", source_claim["evidence_ref"]) is None
        ):
            raise SupplyBlocked("INTEREST_PREVIEW_INVALID")
        observed = utc(preview["observed_at_utc"])
        started = utc(preview["started_at_utc"])
        if (
            not timedelta(0) <= now - observed <= PREVIEW_WINDOW
            or not timedelta(0) <= now - started <= WINDOW
            or started > observed
        ):
            raise SupplyBlocked("INTEREST_PREVIEW_EXPIRED")
        # The Writer fetches the observation itself, not the collector's
        # claimed ranking, title, category, token or raw provider response.
        leads = parse_trending_now(
            self._client.trending_now(), now=now,
            allow_missing_news_token=self._allow_missing_news_token,
            interest_only=self._hybrid,
        )
        for lead in leads:
            if (
                lead.query != preview["query"] or lead.started_at_utc != started
                or not lead.is_active
                or not timedelta(0) <= now - lead.started_at_utc <= WINDOW
            ):
                continue
            if source_claim is not None:
                evidence = self._resolve_evidence(lead)
                if evidence is not None and self._preview(
                    lead, observed, evidence,
                ) == preview:
                    return lead, evidence
                raise SupplyBlocked("INTEREST_CLASSIFICATION_UNCONFIRMED")
            if claimed is not None:
                evidence = self._read_evidence(lead, claimed["source_url"])
                if evidence is not None and self._preview(
                    lead, observed, evidence,
                ) == preview:
                    return lead, evidence
                raise SupplyBlocked("INTEREST_CLASSIFICATION_UNCONFIRMED")
            if self._eligible(lead, now) and self._preview(lead, observed) == preview:
                return lead, None
        raise SupplyBlocked("INTEREST_OBSERVATION_UNCONFIRMED")

    def _snapshot(
        self, lead: TrendingLead, now: datetime,
        evidence: OfficialContentEvidence | EvidenceMatch | None = None,
    ) -> InterestSnapshot:
        title = normalize_title(lead.query)
        if title is None:
            raise SupplyBlocked("INTEREST_TOPIC_INVALID")
        if evidence is not None:
            if (
                type(evidence) is EvidenceMatch and self._evidence_resolver is None
                or type(evidence) is OfficialContentEvidence
                and self._official_reader is None
                or type(evidence) not in (EvidenceMatch, OfficialContentEvidence)
            ):
                raise SupplyBlocked("INTEREST_CLASSIFICATION_UNCONFIRMED")
            parent, child = evidence.parent_code, evidence.child_name
        elif self._hybrid:
            decision = self._classify(lead)
            if not decision.eligible:
                raise SupplyBlocked("INTEREST_CLASSIFICATION_UNCONFIRMED")
            parent, child = decision.parent_code, decision.child_name
        else:
            parent, child = self._topics[lead.query]
        identity = "searchapi-interest:" + _case_key(lead.query)
        snapshot = InterestSnapshot(
            profile_id=PROFILE,
            policy_version=POLICY_VERSION,
            target="UNBOUND_OPERATIONAL",
            candidate_identity=identity,
            evidence_ref=_digest({
                "scope": self.scope, "query": lead.query,
                **(
                    {"classification_policy_ref": self._policy_ref}
                    if self._hybrid else {}
                ),
                "started_at": lead.started_at_utc.isoformat(),
                "observed_at": now.isoformat(),
                "category": [parent, child],
                **(
                    {"official_evidence_ref": evidence.evidence_ref}
                    if type(evidence) is OfficialContentEvidence else {}
                ),
                **(
                    {"classification_evidence_ref": evidence.evidence_ref}
                    if type(evidence) is EvidenceMatch else {}
                ),
            }),
            title=title.display_title,
            normalized_title=title.normalized_title,
            summary=(
                "한국의 최근 24시간 Google 급상승 검색어로 확인된 주제입니다. "
                "데이터 출처: Google Trends (SearchApi 경유)."
            ),
            source_url=SOURCE_URL,
            external_id=identity,
            source_key=sha256(f"ETC:{identity}".encode()).hexdigest(),
            platform="ETC",
            parent_code=parent,
            child_name=child,
            observed_at_utc=now.isoformat(),
            started_at_utc=lead.started_at_utc.isoformat(),
            proposed_status="ACTIVE",
        )
        if self._official_reader is not None:
            # Never admit this experimental snapshot under an existing scope.
            return OfficialInterestSnapshot(
                **{
                    field.name: getattr(snapshot, field.name)
                    for field in fields(snapshot)
                },
                official_evidence=evidence,
            )
        if self._evidence_resolver is not None:
            snapshot_type = {
                WikidataInterestAdapter: WikidataInterestSnapshot,
                WikidataRelatedInterestAdapter: WikidataRelatedInterestSnapshot,
            }.get(type(self), EvidenceInterestSnapshot)
            return snapshot_type(
                **{
                    field.name: getattr(snapshot, field.name)
                    for field in fields(snapshot)
                },
                classification_evidence=evidence,
            )
        if self._contextual:
            return ContextualInterestSnapshot(
                **{
                    field.name: getattr(snapshot, field.name)
                    for field in fields(snapshot)
                },
            )
        return snapshot


class WikidataInterestAdapter(SearchInterestAdapter):
    """Only the protected role binder selects this operational scope."""

    def __init__(self, client, *, topics, wikidata_client: WikidataClient, clock=None):
        super().__init__(
            client, topics=topics, clock=clock, hybrid=True, contextual=True,
            evidence_resolver=WikidataResolver(wikidata_client),
        )
        self.scope = INTEREST_WIKIDATA_SCOPE


class WikidataRelatedInterestAdapter(WikidataInterestAdapter):
    """Combined scope; Writer-only optional articles after required verification."""

    def __init__(self, client, *, topics, wikidata_client: WikidataClient, clock=None):
        super().__init__(
            client, topics=topics, wikidata_client=wikidata_client, clock=clock,
        )
        self.scope = INTEREST_WIKIDATA_RELATED_SCOPE

    def verify_with_news(
        self, preview: dict, now: datetime, *, rules: tuple[ArticleLinkRule, ...],
    ) -> tuple[InterestSnapshot, RelatedNewsResult]:
        if any(rule.allow_title for rule in rules):
            raise SupplyBlocked("ARTICLE_TITLE_SCOPE_NOT_APPROVED")
        now = _clock(now)
        lead, evidence = self._verified_lead(preview, now)
        snapshot = self._snapshot(lead, now, evidence)
        news = fetch_related_articles(self._client, lead=lead, now=now, rules=rules)
        return replace(snapshot, related_articles=news.articles), news
