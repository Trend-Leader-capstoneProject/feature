"""Stage 1: once-only collector / independent Writer. Never self-activate.

Linux execution principals and a separately provisioned root-owned approval
are required. No config, DB credentials or journal are created by this CLI.
"""

import argparse
import json
import os
import re
import stat
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from pathlib import Path
from uuid import uuid4

from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL, Connection
from sqlalchemy.exc import DBAPIError
from sqlalchemy.pool import NullPool

from app.trend_collection import r20_supply_diagnostics as r20_diagnostics
from app.trend_collection.explore_followup_budget import (
    APPROVAL_END,
    FOLLOWUP_SCOPE,
    FollowupBudget,
    parse_budget,
)
from app.trend_collection.freshness_policy import validate_snapshot_freshness
from app.trend_collection.godot_release_collector import (
    REPO,
    CollectionError,
    RateLimited,
)
from app.trend_collection.igdb_adapter import (
    DIVERSITY_IMAGE_SCOPE as IGDB_DIVERSITY_IMAGE_SCOPE,
    DIVERSITY_SCOPE as IGDB_DIVERSITY_SCOPE,
    IMAGE_SCOPE as IGDB_IMAGE_SCOPE,
    SOURCE_ID as IGDB_SOURCE_ID,
    IgdbBlocked,
)
from app.trend_collection.igdb_client import IgdbClient, IgdbClientError
from app.trend_collection.publication_policy import (
    PersistableSnapshot,
    PopularitySnapshot,
)
from app.trend_collection.searchapi_client import SearchApiClient, SearchApiClientError
from app.trend_collection.searchapi_discovery import SearchApiDiscoveryError
from app.trend_collection.searchapi_interest import (
    InterestSnapshot,
    SearchInterestAdapter,
    WikidataInterestAdapter,
    WikidataRelatedInterestAdapter,
    WikidataRelatedInterestSnapshot,
)
from app.trend_collection.searchapi_interest_review_v2 import SCOPE as R20_SCOPE
from app.trend_collection.searchapi_interest_snapshot_v2 import R20InterestSnapshot
from app.trend_collection.searchapi_related_articles import (
    ArticleLinkRule,
    parse_article_rules,
)
from app.trend_collection.searchapi_supply_snapshot import AutomaticSearchApiAdapter
from app.trend_collection.supply_adapter import (
    ADAPTERS,
    GODOT_IMAGE_SCOPE,
    INTEREST_HYBRID_SCOPE,
    INTEREST_RELATED_SCOPE,
    INTEREST_SOURCE_ID,
    INTEREST_WIKIDATA_RELATED_SCOPE,
    INTEREST_WIKIDATA_SCOPE,
    SEARCHAPI_SOURCE_ID,
    GodotAdapter,
    IgdbOperationalAdapter,
    SupplyBlocked,
    bind_snapshot,
    utc,
)
from app.trend_collection.wikidata_client import (
    ExploreWikidataClient,
    WikidataClient,
    WikidataRateLimited,
)
from scripts.ap3_writer_isolation import IsolationError
from scripts.ap3_writer_journal import JournalBlocked, SyntheticJournal
from scripts.ap3_writer_observation import check_table_grants
from scripts.ap3_writer_transaction import (
    FixtureBlocked,
    _category_id,
    insert_trend_item,
)

PROFILE = "AUTO-TREND-MVP"
VERSION = "AUTO_V1"
CONTROL = Path("/etc/trend-leader/auto-supply")
JOURNAL_PATH = Path("/var/lib/trend-leader/auto-supply/journal.sqlite3")
MAX_INPUT = 65536
EXPLORE_SOURCE_ID = "searchapi-kr-explore"
EXPLORE_SCOPE = "SEARCHAPI_KR_EXPLORE_TOPICS_V1"
RIGHTS = {"access": "ALLOWED", "storage": "ALLOWED", "display": "ALLOWED",
          "ai_transfer": "DENIED"}


def now_utc():
    return datetime.now(timezone.utc)


def _json(data: bytes):
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise SupplyBlocked("DUPLICATE_JSON_KEY")
            result[key] = value
        return result

    return json.loads(data, object_pairs_hook=unique)


@dataclass(frozen=True, slots=True)
class ApprovedSource:
    source_id: str
    scope: str
    rights_ref: str
    article_rules: tuple[ArticleLinkRule, ...] = ()
    evidence_rights_ref: str | None = None
    game_rights_ref: str | None = None


@dataclass(frozen=True, slots=True)
class ApprovedProfile:
    sources: tuple[ApprovedSource, ...]
    environment: str
    collector_uid: int
    writer_uid: int
    port: int
    database: str
    current_user: str
    journal_id: str
    journal_device: int
    journal_inode: int
    approved_at: str
    valid_until: str
    approved_by: str
    g5_ref: str
    g6_ref: str

    @property
    def related_articles_enabled(self):
        return any(
            source.source_id == INTEREST_SOURCE_ID
            and source.scope in {
                INTEREST_RELATED_SCOPE, INTEREST_WIKIDATA_RELATED_SCOPE,
            }
            for source in self.sources
        )

    @property
    def username(self):
        return self.current_user.partition("@")[0]

    @property
    def target(self):
        return (f"{self.environment}:127.0.0.1:{self.port}/"
                f"{self.database}/{self.current_user}")

    def source(self, source_id: str | None) -> ApprovedSource:
        if source_id is None and len(self.sources) == 1:
            return self.sources[0]
        for source in self.sources:
            if source.source_id == source_id:
                return source
        raise SupplyBlocked("SOURCE_NOT_APPROVED")

    def validate_time(self, now):
        if not utc(self.approved_at) <= now < utc(self.valid_until):
            raise SupplyBlocked("APPROVAL_OUTSIDE_VALIDITY")


@dataclass(frozen=True, slots=True)
class FollowupProfile(ApprovedProfile):
    followup_budget: FollowupBudget


@dataclass(frozen=True, slots=True)
class R20Profile(ApprovedProfile):
    r20_budget_id: str
    r20_mode: str


def parse_profile(raw, now: datetime, *, explore=False, r20=False) -> ApprovedProfile:
    """Schema/meaning check only. Trust comes from protected file + principal."""
    if explore and r20:
        raise SupplyBlocked("APPROVAL_MODE_MISMATCH")
    if type(raw) is not dict or raw.get("enabled") is not True:
        raise SupplyBlocked("OPERATION_DISABLED")
    # Only the explicit new Explore profile variant can carry a grant.
    extended = explore and "followup_budget" in raw
    profile_type = R20Profile if r20 else (
        FollowupProfile if extended else ApprovedProfile
    )
    keys = set(profile_type.__dataclass_fields__)
    if set(raw) != keys | {"enabled", "profile_id", "policy_version"}:
        raise SupplyBlocked("APPROVAL_SCHEMA_MISMATCH")
    if raw["profile_id"] != PROFILE or raw["policy_version"] != VERSION:
        raise SupplyBlocked("APPROVAL_VERSION_MISMATCH")
    sources = raw["sources"]
    if type(sources) is not list or not 1 <= len(sources) <= len(ADAPTERS):
        raise SupplyBlocked("SOURCE_SCOPE_NOT_APPROVED")
    if r20 and len(sources) != 1:
        raise SupplyBlocked("R20_EXCLUSIVE_SCOPE_REQUIRED")
    if explore and len(sources) != 1:
        raise SupplyBlocked("EXPLORE_EXCLUSIVE_SCOPE_REQUIRED")
    approved = []
    for entry in sources:
        if type(entry) is not dict:
            raise SupplyBlocked("SOURCE_SCOPE_NOT_APPROVED")
        if r20:
            if (set(entry) != {"source_id", "scope", "rights", "rights_ref"}
                    or entry["source_id"] != INTEREST_SOURCE_ID
                    or entry["scope"] != R20_SCOPE or entry["rights"] != RIGHTS):
                raise SupplyBlocked("R20_SCOPE_NOT_APPROVED")
            approved.append(ApprovedSource(
                INTEREST_SOURCE_ID, R20_SCOPE, entry["rights_ref"],
            ))
            continue
        if explore:
            if (set(entry) != {
                    "source_id", "scope", "rights", "rights_ref",
                    "evidence_rights_ref", "game_rights_ref",
                } or entry["source_id"] != EXPLORE_SOURCE_ID
                    or entry["scope"] != (
                        FOLLOWUP_SCOPE if extended else EXPLORE_SCOPE
                    )
                    or entry["rights"] != RIGHTS):
                raise SupplyBlocked("SOURCE_SCOPE_NOT_APPROVED")
            approved.append(ApprovedSource(
                EXPLORE_SOURCE_ID, entry["scope"], entry["rights_ref"],
                evidence_rights_ref=entry["evidence_rights_ref"],
                game_rights_ref=entry["game_rights_ref"],
            ))
            continue
        related = (
            entry.get("source_id") == INTEREST_SOURCE_ID
            and entry.get("scope") in {
                INTEREST_RELATED_SCOPE, INTEREST_WIKIDATA_RELATED_SCOPE,
            }
        )
        wikidata = (
            entry.get("source_id") == INTEREST_SOURCE_ID
            and entry.get("scope") in {
                INTEREST_WIKIDATA_SCOPE, INTEREST_WIKIDATA_RELATED_SCOPE,
            }
        )
        expected_keys = {"source_id", "scope", "rights", "rights_ref"}
        if wikidata:
            expected_keys.add("evidence_rights_ref")
        if related:
            expected_keys.add("article_rules")
        if set(entry) != expected_keys:
            raise SupplyBlocked("SOURCE_SCOPE_NOT_APPROVED")
        source = entry["source_id"]
        if (not isinstance(source, str) or source not in ADAPTERS
                or (not related and entry["scope"] != ADAPTERS[source].scope
                    and (source, entry["scope"]) not in (
                        (INTEREST_SOURCE_ID, INTEREST_HYBRID_SCOPE),
                        (INTEREST_SOURCE_ID, INTEREST_WIKIDATA_SCOPE),
                        (IGDB_SOURCE_ID, IGDB_DIVERSITY_SCOPE),
                        (IGDB_SOURCE_ID, IGDB_IMAGE_SCOPE),
                        (IGDB_SOURCE_ID, IGDB_DIVERSITY_IMAGE_SCOPE),
                        (REPO, GODOT_IMAGE_SCOPE),
                    ))
                or entry["rights"] != RIGHTS
                or any(item.source_id == source for item in approved)):
            raise SupplyBlocked("SOURCE_SCOPE_NOT_APPROVED")
        try:
            rules = parse_article_rules(entry["article_rules"]) if related else ()
        except ValueError:
            raise SupplyBlocked("ARTICLE_RULES_INVALID") from None
        if wikidata and related and any(rule.allow_title for rule in rules):
            raise SupplyBlocked("ARTICLE_TITLE_SCOPE_NOT_APPROVED")
        approved.append(ApprovedSource(
            source, entry["scope"], entry["rights_ref"], rules,
            entry.get("evidence_rights_ref"),
        ))
    values = {key: raw[key] for key in keys}
    values["sources"] = tuple(approved)
    if extended:
        values["followup_budget"] = parse_budget(values["followup_budget"])
    profile = profile_type(**values)
    if (profile.environment not in {"local", "lightsail"}
            or type(profile.port) is not int or profile.port not in {3306, 3309}
            or not isinstance(profile.database, str)
            or not re.fullmatch(r"[a-z][a-z0-9_]{0,63}", profile.database)
            or profile.database in {"mysql", "sys", "information_schema",
                                    "performance_schema"}
            or "test" in profile.database
            or not isinstance(profile.current_user, str)
            or not re.fullmatch(r"trend_auto_writer@[a-zA-Z0-9.:-]{1,255}",
                                profile.current_user)):
        raise SupplyBlocked("TARGET_NOT_APPROVED")
    for uid in (profile.collector_uid, profile.writer_uid):
        if type(uid) is not int or uid <= 0:
            raise SupplyBlocked("EXECUTION_PRINCIPAL_INVALID")
    if profile.collector_uid == profile.writer_uid:
        raise SupplyBlocked("EXECUTION_PRINCIPAL_INVALID")
    if (not isinstance(profile.journal_id, str)
            or not re.fullmatch(r"[a-f0-9]{32}", profile.journal_id)
            or type(profile.journal_device) is not int or profile.journal_device < 0
            or type(profile.journal_inode) is not int or profile.journal_inode <= 0):
        raise SupplyBlocked("JOURNAL_ANCHOR_INVALID")
    for value in (profile.approved_by, profile.g5_ref, profile.g6_ref,
                  *(source.rights_ref for source in profile.sources),
                  *(source.evidence_rights_ref for source in profile.sources
                    if source.scope in {
                        INTEREST_WIKIDATA_SCOPE, INTEREST_WIKIDATA_RELATED_SCOPE,
                    })):
        if (not isinstance(value, str) or not 1 <= len(value.strip()) <= 500
                or value.strip().upper() in {"PASS", "TRUE", "ALLOWED", "TODO"}):
            raise SupplyBlocked("APPROVAL_EVIDENCE_MISSING")
    if explore:
        for value in (approved[0].evidence_rights_ref, approved[0].game_rights_ref):
            if (not isinstance(value, str) or not 1 <= len(value.strip()) <= 500
                    or value.strip().upper() in {"PASS", "TRUE", "ALLOWED", "TODO"}):
                raise SupplyBlocked("APPROVAL_EVIDENCE_MISSING")
        if utc(profile.valid_until) - utc(profile.approved_at) > timedelta(days=28):
            raise SupplyBlocked("EXPLORE_APPROVAL_WINDOW_INVALID")
        if extended and (
            profile.environment != "lightsail"
            or utc(profile.valid_until) > APPROVAL_END
            or profile.followup_budget.wsl_not_before
            >= utc(profile.valid_until).timestamp()
        ):
            raise SupplyBlocked("EXPLORE_FOLLOWUP_TARGET_OR_WINDOW_INVALID")
    if r20 and (
        profile.environment != "lightsail"
        or type(profile.r20_budget_id) is not str
        or re.fullmatch(r"[a-f0-9]{64}", profile.r20_budget_id) is None
        or profile.r20_mode not in ("probe", "supply")
        or utc(profile.valid_until) > APPROVAL_END
    ):
        raise SupplyBlocked("R20_APPROVAL_INVALID")
    profile.validate_time(now)
    return profile


def _root_directory(path: Path):
    for parent in (path, *path.parents):
        info = parent.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022:
            raise SupplyBlocked("UNPROTECTED_CONTROL_DIRECTORY")


def _root_file(path: Path, *, secret=False):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != 0
                or info.st_mode & 0o022 or info.st_nlink != 1
                or (secret and info.st_mode & 0o007)):
            raise SupplyBlocked("UNPROTECTED_CONTROL_FILE")
        return os.fdopen(fd, "rb")
    except BaseException:
        os.close(fd)
        raise


def _bounded(stream):
    data = stream.read(MAX_INPUT + 1)
    if not data or len(data) > MAX_INPUT:
        raise SupplyBlocked("INPUT_SIZE_INVALID")
    return data


def _igdb_query(role: str, *, include_cover=False, explore_only=False):
    """Bind a fresh IGDB client to only the currently executing Linux role."""
    if role not in {"collect", "write"} or (include_cover and role != "write"):
        raise SupplyBlocked("IGDB_EXECUTION_ROLE_INVALID")
    # Administrator-provisioned files only; no .env, token cache or stdout.
    # Each file must be root-owned, 0640, with the executing role's group.
    path = CONTROL / f"igdb-{role}-credentials.json"
    try:
        with _root_file(path, secret=True) as stream:
            info = os.fstat(stream.fileno())
            if (info.st_gid != os.getegid()
                    or info.st_mode & 0o077 != 0o040):
                raise SupplyBlocked("IGDB_CREDENTIAL_SCOPE_INVALID")
            credentials = _json(_bounded(stream))
    except (FileNotFoundError, PermissionError):
        raise SupplyBlocked("IGDB_CREDENTIALS_UNAVAILABLE") from None
    if type(credentials) is not dict or set(credentials) != {
        "client_id", "client_secret",
    }:
        raise SupplyBlocked("IGDB_CREDENTIALS_INVALID")
    try:
        return IgdbClient(
            credentials["client_id"], credentials["client_secret"],
            **({"include_cover": True} if include_cover else {}),
            **({"explore_only": True} if explore_only else {}),
        ).query
    except IgdbClientError:
        raise SupplyBlocked("IGDB_CREDENTIALS_INVALID") from None


def _searchapi_client(
    role: str = "collect", *, trending_only=False, trending_then_news=False,
    explore_root=None,
):
    """Read only the current role's root-owned, group-readable key file."""
    if role not in {"collect", "write"} or (trending_then_news and role != "write"):
        raise SupplyBlocked("SEARCHAPI_EXECUTION_ROLE_INVALID")
    path = CONTROL / f"searchapi-{role}-credentials.json"
    try:
        with _root_file(path, secret=True) as stream:
            info = os.fstat(stream.fileno())
            if (info.st_gid != os.getegid()
                    or stat.S_IMODE(info.st_mode) != 0o640):
                raise SupplyBlocked("SEARCHAPI_CREDENTIAL_SCOPE_INVALID")
            credentials = _json(_bounded(stream))
    except (FileNotFoundError, PermissionError):
        raise SupplyBlocked("SEARCHAPI_CREDENTIALS_UNAVAILABLE") from None
    if type(credentials) is not dict or set(credentials) != {"api_key"}:
        raise SupplyBlocked("SEARCHAPI_CREDENTIALS_INVALID")
    try:
        return SearchApiClient(
            credentials["api_key"],
            **({"trending_only": True} if trending_only else {}),
            **({"trending_then_news": True} if trending_then_news else {}),
            **({"explore_root": explore_root} if explore_root is not None else {}),
        )
    except SearchApiClientError:
        raise SupplyBlocked("SEARCHAPI_CREDENTIALS_INVALID") from None


def _wikidata_client(role: str, *, explore=False):
    if role not in {"collect", "write"}:
        raise SupplyBlocked("WIKIDATA_EXECUTION_ROLE_INVALID")
    try:
        path = CONTROL / f"wikidata-{role}-contact.json"
        with _root_file(path, secret=True) as stream:
            info = os.fstat(stream.fileno())
            if info.st_gid != os.getegid() or stat.S_IMODE(info.st_mode) != 0o640:
                raise SupplyBlocked("WIKIDATA_CONTACT_SCOPE_INVALID")
            config = _json(_bounded(stream))
    except (FileNotFoundError, PermissionError):
        raise SupplyBlocked("WIKIDATA_CONTACT_UNAVAILABLE") from None
    if type(config) is not dict or set(config) != {"contact"}:
        raise SupplyBlocked("WIKIDATA_CONTACT_INVALID")
    client = ExploreWikidataClient if explore else WikidataClient
    return client(config["contact"])


def _interest_topics():
    """Read the administrator's common, non-secret approved topic catalog."""
    try:
        with _root_file(CONTROL / "searchapi-interest-topics.json") as stream:
            topics = _json(_bounded(stream))
    except (FileNotFoundError, PermissionError):
        raise SupplyBlocked("INTEREST_CATALOG_UNAVAILABLE") from None
    if type(topics) is not dict or not 1 <= len(topics) <= 100:
        raise SupplyBlocked("INTEREST_CATALOG_INVALID")
    if any(type(value) is not list or len(value) != 2 for value in topics.values()):
        raise SupplyBlocked("INTEREST_CATALOG_INVALID")
    return {key: tuple(value) for key, value in topics.items()}


def _operational_adapter(source: ApprovedSource, role: str):
    """Static registry scope plus separately supplied principal-scoped secrets."""
    if source.source_id == IGDB_SOURCE_ID:
        diversity = source.scope in {IGDB_DIVERSITY_SCOPE, IGDB_DIVERSITY_IMAGE_SCOPE}
        if role == "write" and source.scope in {
            IGDB_IMAGE_SCOPE, IGDB_DIVERSITY_IMAGE_SCOPE,
        }:
            return IgdbOperationalAdapter(
                _igdb_query(role, include_cover=True), diversity=diversity,
                include_cover=True,
            )
        return IgdbOperationalAdapter(_igdb_query(role), diversity=diversity)
    if (source.source_id == REPO and source.scope == GODOT_IMAGE_SCOPE
            and role == "write"):
        return GodotAdapter(include_icon=True)
    if source.source_id == INTEREST_SOURCE_ID:
        if role not in {"collect", "write"}:
            raise SupplyBlocked("SEARCHAPI_EXECUTION_ROLE_INVALID")
        if source.scope in {INTEREST_WIKIDATA_SCOPE, INTEREST_WIKIDATA_RELATED_SCOPE}:
            if not source.evidence_rights_ref:
                raise SupplyBlocked("WIKIDATA_RIGHTS_UNAPPROVED")
            combined = source.scope == INTEREST_WIKIDATA_RELATED_SCOPE
            news = combined and role == "write" and bool(source.article_rules)
            adapter_type = (
                WikidataRelatedInterestAdapter if combined else WikidataInterestAdapter
            )
            client = (
                _searchapi_client(role, trending_then_news=True) if news
                else _searchapi_client(role, trending_only=True)
            )
            return adapter_type(
                client, topics=_interest_topics(),
                wikidata_client=_wikidata_client(role),
            )
        return SearchInterestAdapter(
            _searchapi_client(role), topics=_interest_topics(),
            allow_missing_news_token=source.scope == INTEREST_RELATED_SCOPE,
            hybrid=source.scope == INTEREST_HYBRID_SCOPE,
        )
    if source.source_id == SEARCHAPI_SOURCE_ID:
        if role == "collect":
            return AutomaticSearchApiAdapter(_searchapi_client())
        if role == "write":
            # The Writer re-reads the original pages; it never needs the key.
            return AutomaticSearchApiAdapter()
        raise SupplyBlocked("SEARCHAPI_EXECUTION_ROLE_INVALID")
    return ADAPTERS[source.source_id]


@contextmanager
def approved_cycle(role: str, *, explore=False) -> Iterator[ApprovedProfile]:
    """Single-host lock shared with the independent approval/revocation operator."""
    if sys.platform != "linux" or os.geteuid() == 0 or os.getuid() != os.geteuid():
        raise SupplyBlocked("PROTECTED_LINUX_PRINCIPAL_REQUIRED")
    import fcntl

    _root_directory(CONTROL)
    # Administrator must keep this inode stable and use the same lock for changes.
    with _root_file(CONTROL / "control.lock") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        profile = _read_explore_profile() if explore else _read_profile()
        uid = profile.collector_uid if role == "collect" else profile.writer_uid
        if role not in {"collect", "write"} or os.geteuid() != uid:
            raise SupplyBlocked("EXECUTION_PRINCIPAL_MISMATCH")
        yield profile


def _read_profile():
    with _root_file(CONTROL / "approval.json") as stream:
        return parse_profile(_json(_bounded(stream)), now_utc())


def _read_explore_profile():
    with _root_file(CONTROL / "approval.json") as stream:
        return parse_profile(_json(_bounded(stream)), now_utc(), explore=True)


def _read_r20_profile():
    with _root_file(CONTROL / "approval.json") as stream:
        return parse_profile(_json(_bounded(stream)), now_utc(), r20=True)


def _assert_current(profile: ApprovedProfile, snapshot: PersistableSnapshot):
    # Defense in depth; the shared control lock, not this read, orders revocation.
    if type(profile) is R20Profile or type(snapshot) is R20InterestSnapshot:
        if type(profile) is not R20Profile or type(snapshot) is not R20InterestSnapshot:
            raise SupplyBlocked("R20_SCOPE_NOT_APPROVED")
        # Only the separate protected R20 role path can satisfy this check.
        from scripts.r20_supply_roles import assert_write_current

        assert_write_current(profile, snapshot)
        validate_snapshot_freshness(profile, snapshot, now_utc())
        return
    if _read_profile() != profile:
        raise SupplyBlocked("APPROVAL_CHANGED")
    now = now_utc()
    profile.validate_time(now)
    validate_snapshot_freshness(profile, snapshot, now)


class OperationalJournal(SyntheticJournal):
    profile_id = PROFILE
    policy_version = VERSION
    mode = "AUTHORIZED_OPERATIONAL"

    def __init__(self, profile: ApprovedProfile):
        self.target = profile.target
        self._profile = profile
        super().__init__(JOURNAL_PATH, profile.journal_id)

    def _connect(self):
        _root_directory(self._path.parent.parent)
        directory = self._path.parent.lstat()
        info = self._path.lstat()
        if (not stat.S_ISDIR(directory.st_mode)
                or directory.st_uid != self._profile.writer_uid
                or directory.st_mode & 0o077 or not stat.S_ISREG(info.st_mode)
                or info.st_uid != self._profile.writer_uid or info.st_mode & 0o077
                or info.st_nlink != 1 or (info.st_dev, info.st_ino) != (
                    self._profile.journal_device, self._profile.journal_inode,
                )):
            raise JournalBlocked("OPERATIONAL_JOURNAL_ANCHOR_MISMATCH")
        return super()._connect()

    def initialize_for_synthetic_test(self):
        raise JournalBlocked("OPERATIONAL_JOURNAL_REQUIRES_ADMIN_PROVISIONING")


def _make_engine(profile: ApprovedProfile):
    import pwd

    with _root_file(CONTROL / "writer-password", secret=True) as stream:
        info = os.fstat(stream.fileno())
        collector = pwd.getpwuid(profile.collector_uid)
        collector_groups = os.getgrouplist(collector.pw_name, collector.pw_gid)
        if (info.st_gid in collector_groups or not info.st_mode & 0o040
                or info.st_gid not in {os.getegid(), *os.getgroups()}):
            raise SupplyBlocked("WRITER_SECRET_SCOPE_INVALID")
        password = _bounded(stream).decode("utf-8").rstrip("\r\n")
    if not password or "\n" in password or "\r" in password:
        raise SupplyBlocked("WRITER_SECRET_INVALID")
    url = URL.create("mysql+pymysql", username=profile.username, password=password,
                     host="127.0.0.1", port=profile.port, database=profile.database)
    return create_engine(url, poolclass=NullPool, hide_parameters=True,
                         connect_args={"connect_timeout": 5, "charset": "utf8mb4",
                                       "read_timeout": 30, "write_timeout": 30})


def _verify_session(conn: Connection, profile: ApprovedProfile, *, explore=False):
    database, account, role, version = conn.exec_driver_sql(
        "SELECT DATABASE(), CURRENT_USER(), CURRENT_ROLE(), VERSION()"
    ).one()
    if ((database, account, role) != (profile.database, profile.current_user, None)
            or not isinstance(version, str) or "mariadb" not in version.lower()):
        raise SupplyBlocked("WRITER_SESSION_MISMATCH")
    # MariaDB SHOW GRANTS includes PUBLIC-inherited privileges. Check
    # PUBLIC first so its cause is not obscured by the direct-grant parser.
    if conn.exec_driver_sql("SHOW GRANTS FOR PUBLIC").all():
        raise SupplyBlocked("PUBLIC_GRANTS_PRESENT")
    check_table_grants(
        conn.exec_driver_sql("SHOW GRANTS").scalars().all(),
        profile.database, profile.current_user,
        related_articles=profile.related_articles_enabled,
        **({"explore": True} if explore else {}),
    )
    tables = ["categories", "trends", "trend_sources", "trend_category_map"]
    if profile.related_articles_enabled:
        tables.append("trend_related_articles")
    # Only static table names; never input values.
    names = ",".join(f"'{name}'" for name in tables)
    engines = conn.exec_driver_sql(
        "SELECT TABLE_NAME, ENGINE FROM information_schema.TABLES "
        "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME IN (" + names + ")"
    ).all()
    if dict(engines) != {name: "InnoDB" for name in tables} or tuple(
        conn.exec_driver_sql(
            "SELECT @@session.foreign_key_checks, @@session.unique_checks"
        ).one()
    ) != (1, 1):
        raise SupplyBlocked("WRITER_STORAGE_MISMATCH")
    if profile.related_articles_enabled and conn.exec_driver_sql(
        "SELECT @@session.check_constraint_checks"
    ).scalar_one() != 1:
        raise SupplyBlocked("WRITER_STORAGE_MISMATCH")


def _inspect_explore_game(conn, snapshot, legacy_rows):
    """Reverse IGDB identity check. Never refresh or merge Explore data."""
    from app.trend_collection.searchapi_explore_snapshot import PREFIX, source_url

    match = re.fullmatch(r"igdb-game:([1-9][0-9]{0,19})", snapshot.external_id)
    if match is None or snapshot.platform != "ETC":
        raise SupplyBlocked("IGDB_IDENTITY_INVALID")
    game = match[1]
    rows = conn.execute(text(
        "SELECT trend_id, external_id, source_key, source_url, source_title, "
        "platform FROM trend_sources WHERE external_id LIKE :pattern LIMIT 2"
    ), {"pattern": f"{PREFIX}%:igdb:{game}"}).all()
    if not rows:
        return False
    if len(rows) != 1 or legacy_rows:
        raise SupplyBlocked("CROSS_SUPPLIER_GAME_COLLISION")
    trend_id, identity, key, url, title, platform = rows[0]
    if (not isinstance(identity, str)
            or re.fullmatch(
                re.escape(PREFIX) + r"[a-f0-9]{64}:igdb:" + game, identity,
            ) is None
            or key != sha256(f"ETC:{identity}".encode()).hexdigest()
            or url != source_url("GAME") or title is not None or platform != "ETC"):
        raise SupplyBlocked("CROSS_SUPPLIER_GAME_COLLISION")
    # Do not skip a separate title collision that points to a different row.
    if conn.execute(text(
        "SELECT trend_id FROM trends WHERE normalized_title = :title "
        "AND trend_id <> :matched LIMIT 1"
    ), {"title": snapshot.normalized_title, "matched": trend_id}).first():
        raise SupplyBlocked("TITLE_COLLISION")
    return True


def inspect_snapshot(conn: Connection, snapshot: PersistableSnapshot) -> str:
    """Source-independent identity and key collision handling, including HIDDEN."""
    rows = conn.execute(text(
        "SELECT external_id, source_key FROM trend_sources WHERE platform = :platform "
        "AND (external_id = :external_id OR source_key = :source_key) LIMIT 2"
    ), {"platform": snapshot.platform, "external_id": snapshot.external_id,
        "source_key": snapshot.source_key}).all()
    if type(snapshot) is PopularitySnapshot and _inspect_explore_game(
        conn, snapshot, rows,
    ):
        return "SKIP_EXISTING_RELEASE"
    if rows:
        expected = [(snapshot.external_id, snapshot.source_key)]
        if [tuple(row) for row in rows] == expected:
            if type(snapshot) is PopularitySnapshot:
                urls = conn.execute(text(
                    "SELECT source_url FROM trend_sources WHERE platform = :platform "
                    "AND external_id = :external_id AND source_key = :source_key "
                    "LIMIT 2"
                ), {"platform": snapshot.platform,
                    "external_id": snapshot.external_id,
                    "source_key": snapshot.source_key}).all()
                if len(urls) != 1 or urls[0][0] != snapshot.source_url:
                    raise SupplyBlocked("SOURCE_URL_CHANGED")
            return "SKIP_EXISTING_RELEASE"
        raise SupplyBlocked("SOURCE_IDENTITY_COLLISION")
    if conn.execute(text(
        "SELECT trend_id FROM trends WHERE normalized_title = :title LIMIT 1"
    ), {"title": snapshot.normalized_title}).first() is not None:
        raise SupplyBlocked("TITLE_COLLISION")
    return "NEW"


def _insert_related_articles(
    conn: Connection, trend_id: int, snapshot: InterestSnapshot,
):
    """The caller owns the transaction and has checked the approved snapshot."""
    for article in snapshot.related_articles:
        conn.execute(text(
            "INSERT INTO trend_related_articles "
            "(trend_id, article_url, url_key, publisher, title, published_at, "
            "collected_at, selection_order) VALUES "
            "(:id, :url, :key, :publisher, :title, :published, :collected, :slot)"
        ), {
            "id": trend_id, "url": article.url, "key": article.url_key,
            "publisher": article.publisher, "title": article.title,
            "published": utc(article.published_at_utc).replace(tzinfo=None),
            "collected": utc(snapshot.observed_at_utc).replace(tzinfo=None),
            "slot": article.selection_order,
        })


def _record_writer_failure(
    diagnostic: dict[str, str | int] | None, stage: str, exc: Exception, *,
    r20: bool = False,
) -> None:
    """Report static stage, bounded driver number and R20 session cause."""
    if diagnostic is None:
        return
    diagnostic.clear()
    diagnostic["reason"] = f"WRITER_{stage}_FAILED"
    if (r20 and stage in {"SESSION", "SESSION_RECHECK"}
            and isinstance(exc, (SupplyBlocked, IsolationError))
            and len(exc.args) == 1 and type(exc.args[0]) is str
            and exc.args[0] in r20_diagnostics.SESSION_CAUSES):
        diagnostic["session_cause"] = exc.args[0]
    if (r20 and stage == "CATEGORY_LOCK" and isinstance(exc, FixtureBlocked)
            and len(exc.args) == 1 and type(exc.args[0]) is str
            and exc.args[0] in r20_diagnostics.CATEGORY_CAUSES):
        diagnostic["category_cause"] = exc.args[0]
    if (r20 and stage in {"SNAPSHOT_RECHECK", "PRECOMMIT_CHECK"}
            and isinstance(exc, SupplyBlocked)
            and len(exc.args) == 1 and type(exc.args[0]) is str
            and exc.args[0] in r20_diagnostics.APPROVAL_CAUSES):
        diagnostic["approval_cause"] = exc.args[0]
    if isinstance(exc, DBAPIError):
        args = getattr(exc.orig, "args", ())
        if args and type(args[0]) is int and 1 <= args[0] <= 65535:
            diagnostic["db_error_code"] = args[0]


def _write(
    profile: ApprovedProfile, snapshot: PersistableSnapshot, journal, *,
    diagnostic: dict[str, str | int] | None = None,
) -> str:
    """Caller holds control lock and has independently verified source scope."""
    if (snapshot.profile_id != PROFILE or snapshot.policy_version != VERSION
            or snapshot.target != profile.target or snapshot.proposed_status != "ACTIVE"
            or snapshot.is_primary is not True):
        raise SupplyBlocked("SNAPSHOT_TARGET_MISMATCH")
    _assert_current(profile, snapshot)
    journal.check_ready()
    engine = _make_engine(profile)
    batch_id = "auto-" + sha256(snapshot.candidate_identity.encode()).hexdigest()
    attempt, digest = uuid4().hex, snapshot.content_digest
    claimed = False
    state = "COMMIT_UNKNOWN"
    result = "HOLD"
    stage = "DB_CONNECT"
    try:
        with engine.connect() as conn:
            stage = "SESSION"
            _verify_session(conn, profile)
            stage = "TRANSACTION"
            conn.rollback()
            conn.exec_driver_sql("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
            conn.exec_driver_sql("START TRANSACTION")
            if conn.exec_driver_sql("SELECT @@in_transaction").scalar_one() != 1:
                raise SupplyBlocked("TRANSACTION_NOT_ACTIVE")
            # Parent and child locks stay in the same transaction until commit.
            stage = "CATEGORY_LOCK"
            category_id = _category_id(
                conn, snapshot.parent_code, snapshot.child_name, lock=True,
                **({"detailed": True} if type(profile) is R20Profile else {}),
            )
            stage = "DUPLICATE_CHECK"
            if inspect_snapshot(conn, snapshot) == "SKIP_EXISTING_RELEASE":
                stage = "DUPLICATE_ROLLBACK"
                conn.rollback()
                stage = "CONNECTION_CLOSE"
                return "SKIP_EXISTING_RELEASE"
            stage = "JOURNAL_CLAIM"
            journal.claim(batch_id, digest, attempt)
            claimed = True
            try:
                stage = "SESSION_RECHECK"
                _verify_session(conn, profile)
                if conn.exec_driver_sql("SELECT @@in_transaction").scalar_one() != 1:
                    raise SupplyBlocked("TRANSACTION_NOT_ACTIVE")
                stage = "SNAPSHOT_RECHECK"
                _assert_current(profile, snapshot)
                stage = "PARENT_INSERT"
                trend_id = insert_trend_item(
                    conn, snapshot, category_id=category_id,
                    collected_at=utc(snapshot.observed_at_utc).replace(tzinfo=None),
                    summary=snapshot.summary, is_primary=True,
                    status="ACTIVE", platform=snapshot.platform,
                    thumbnail_url=snapshot.thumbnail_url,
                )
                if (type(snapshot) in (
                    InterestSnapshot, WikidataRelatedInterestSnapshot,
                ) and snapshot.related_articles):
                    stage = "RELATED_INSERT"
                    _insert_related_articles(conn, trend_id, snapshot)
                stage = "PRECOMMIT_CHECK"
                _assert_current(profile, snapshot)
            except Exception as exc:
                _record_writer_failure(diagnostic, stage, exc,
                                       r20=type(profile) is R20Profile)
                stage = "ROLLBACK"
                conn.rollback()
                state = "ROLLED_BACK"
            else:
                stage = "COMMIT"
                conn.commit()
                state, result = "COMMITTED", "COMMITTED"
            stage = "CONNECTION_CLOSE"
    except Exception as exc:
        # Any error after claiming, including lost commit response, stops replay.
        _record_writer_failure(diagnostic, stage, exc,
                               r20=type(profile) is R20Profile)
        state, result = "COMMIT_UNKNOWN", "HOLD"
    finally:
        engine.dispose()
    if claimed:
        journal.finish(batch_id, digest, attempt, state)
        if type(profile) is R20Profile and diagnostic is not None:
            diagnostic["journal_state"] = state
    return result


def run_writer(profile: ApprovedProfile, envelope: dict) -> dict:
    if (type(envelope) is not dict or set(envelope) != {"source_id", "preview"}
            or not isinstance(envelope["source_id"], str)):
        raise SupplyBlocked("SOURCE_ENVELOPE_MISMATCH")
    source = profile.source(envelope["source_id"])
    adapter = _operational_adapter(source, "write")
    news = None
    if (source.source_id == INTEREST_SOURCE_ID
            and source.scope in {
                INTEREST_RELATED_SCOPE, INTEREST_WIKIDATA_RELATED_SCOPE,
            }):
        snapshot, news = adapter.verify_with_news(
            envelope["preview"], now_utc(), rules=source.article_rules,
        )
    else:
        snapshot = adapter.verify(envelope["preview"], now_utc())
    bound = bind_snapshot(snapshot, policy=VERSION, target=profile.target)
    diagnostic: dict[str, str | int] = {}
    result = _write(
        profile, bound, OperationalJournal(profile), diagnostic=diagnostic,
    )
    outcome = {"status": result, "candidate_identity": snapshot.candidate_identity}
    if result == "HOLD":
        outcome.update(diagnostic)
    if news is not None:
        outcome["related_news_status"] = news.status
        if news.status == "RATE_LIMITED":
            outcome["retry_not_before"] = news.retry_not_before
    return outcome


def collect_envelope(
    source: ApprovedSource, *, after_game_id=None, after_case_key=None,
    opportunity=None,
) -> dict:
    """Collector-only output; no candidate is not a publication authorization."""
    if after_game_id is not None and (
        source.source_id != IGDB_SOURCE_ID
        or type(after_game_id) is not int
        or not 1 <= after_game_id < 10**20
    ):
        raise SupplyBlocked("GAME_CURSOR_INVALID")
    hybrid = (
        source.source_id == INTEREST_SOURCE_ID
        and source.scope in {
            INTEREST_HYBRID_SCOPE, INTEREST_WIKIDATA_SCOPE,
            INTEREST_WIKIDATA_RELATED_SCOPE,
        }
    )
    wikidata = hybrid and source.scope in {
        INTEREST_WIKIDATA_SCOPE, INTEREST_WIKIDATA_RELATED_SCOPE,
    }
    if (wikidata and (type(opportunity) is not int or not 1 <= opportunity <= 10**18)
            or not wikidata and opportunity is not None):
        raise SupplyBlocked("INVALID_INTEREST_OPPORTUNITY")
    if after_case_key is not None and not hybrid:
        raise SupplyBlocked("INTEREST_CURSOR_INVALID")
    adapter = _operational_adapter(source, "collect")
    if source.source_id == IGDB_SOURCE_ID:
        preview = adapter.collect_preview(after_game_id=after_game_id)
    elif wikidata:
        preview = adapter.collect_preview(
            after_case_key=after_case_key, opportunity=opportunity,
        )
    elif hybrid:
        preview = adapter.collect_preview(after_case_key=after_case_key)
    else:
        preview = adapter.collect_preview()
    diagnostics = (
        {"diagnostics": adapter.diagnostics}
        if hybrid or (source.source_id == IGDB_SOURCE_ID and source.scope in {
            IGDB_DIVERSITY_SCOPE, IGDB_DIVERSITY_IMAGE_SCOPE,
        }) else {}
    )
    if preview is None:
        if source.source_id not in {
            IGDB_SOURCE_ID, SEARCHAPI_SOURCE_ID, INTEREST_SOURCE_ID,
        }:
            raise SupplyBlocked("SOURCE_PREVIEW_MISSING")
        return {
            "source_id": source.source_id, "status": "NO_ELIGIBLE_CANDIDATE",
            **diagnostics,
        }
    if type(preview) is not dict:
        raise SupplyBlocked("SOURCE_PREVIEW_INVALID")
    return {"source_id": source.source_id, "preview": preview, **diagnostics}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("role", choices=("collect", "write"))
    parser.add_argument("--source-id")
    parser.add_argument("--after-game-id", type=int)
    parser.add_argument("--after-case-key")
    parser.add_argument("--opportunity", type=int)
    args = parser.parse_args()
    if args.role == "write" and (
        args.source_id is not None or args.after_game_id is not None
        or args.after_case_key is not None or args.opportunity is not None
    ):
        parser.error("source and cursor arguments are for collect only")
    try:
        envelope = _json(_bounded(sys.stdin.buffer)) if args.role == "write" else None
        with approved_cycle(args.role) as profile:
            if args.role == "collect":
                source = profile.source(args.source_id)
                cursor = (
                    {"after_case_key": args.after_case_key}
                    if args.after_case_key is not None else {}
                )
                if args.opportunity is not None:
                    cursor["opportunity"] = args.opportunity
                result = collect_envelope(
                    source, after_game_id=args.after_game_id, **cursor,
                )
                profile.validate_time(now_utc())
                print(json.dumps(result, ensure_ascii=False))
                return 0
            result = run_writer(profile, envelope)
    except WikidataRateLimited as exc:
        result = {"status": "HOLD", "reason": str(exc),
                  "retry_not_before": exc.retry_not_before}
    except RateLimited as exc:
        result = {"status": "HOLD", "reason": "RATE_LIMITED",
                  "retry_not_before": exc.retry_not_before}
    except (
        CollectionError, SupplyBlocked, JournalBlocked, IgdbBlocked,
        SearchApiClientError, SearchApiDiscoveryError,
    ) as exc:
        result = {"status": "HOLD", "reason": str(exc)}
    except Exception:
        # Do not print raw config, SQL, credentials or upstream content.
        result = {"status": "HOLD", "reason": "OPERATION_FAILED"}
    print(json.dumps({**result, "profile": PROFILE}))
    return 0 if result["status"] in {"COMMITTED", "SKIP_EXISTING_RELEASE"} else 2


if __name__ == "__main__":
    raise SystemExit(main())
