"""Explore field DML and isolated journal orchestration.

No operational entry point, credential lookup, profile or permission changes.
A future protected Writer must independently verify its role, grants, slot,
source rights and revocation lock, then call the shared DML in one transaction.
"""

from dataclasses import dataclass
from datetime import datetime
from uuid import uuid4

from sqlalchemy import text
from sqlalchemy.engine import Connection, Engine

from app.trend_collection.searchapi_explore_snapshot import (
    PREFIX,
    ExploreField,
    project_field,
)
from scripts.ap3_writer_journal import JournalBlocked, SyntheticJournal
from scripts.ap3_writer_transaction import (
    FixtureBlocked,
    _category_id,
    _verify_memory_database,
    insert_trend_item,
)


@dataclass(frozen=True, slots=True)
class FieldCounts:
    inserted: int = 0
    refreshed: int = 0
    skipped: int = 0


@dataclass(frozen=True, slots=True)
class FieldResult:
    status: str
    counts: FieldCounts | None = None


def _datetime(value):
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value)
        except ValueError:
            raise FixtureBlocked("EXPLORE_STORED_TIME_INVALID") from None
    if not isinstance(value, datetime) or value.tzinfo is not None:
        raise FixtureBlocked("EXPLORE_STORED_TIME_INVALID")
    return value


def _process_item(conn, item, category_id, at, *, lock):
    suffix = " FOR UPDATE" if lock else ""
    # Across roots and aliases: a Topic cannot change its entity and a known
    # entity cannot get a second Explore row. IGDB legacy ID is also checked.
    legacy = (
        "igdb-game:" + item.entity_key.split(":")[1]
        if item.entity_key.startswith("igdb:") else item.external_id
    )
    rows = conn.execute(text(
        "SELECT source_id, trend_id, external_id, source_key, source_url, "
        "collected_at, source_title, platform FROM trend_sources "
        "WHERE external_id = :legacy OR source_key = :key "
        "OR external_id LIKE :topic OR external_id LIKE :entity "
        "LIMIT 2" + suffix
    ), {
        "legacy": legacy, "key": item.source_key,
        "topic": item.candidate_identity + ":%",
        "entity": PREFIX + "%:" + item.entity_key,
    }).all()
    if not rows:
        if conn.execute(text(
            "SELECT trend_id FROM trends WHERE normalized_title = :title "
            "LIMIT 2" + suffix
        ), {"title": item.normalized_title}).first() is not None:
            return "SKIP"
        insert_trend_item(
            conn, item, category_id=category_id, collected_at=at,
            summary=item.summary, is_primary=True, status="ACTIVE", platform="ETC",
        )
        return "INSERT"
    if len(rows) != 1:
        return "SKIP"
    source_id, trend_id, ident, key, url, collected, title, platform = rows[0]
    if (ident, key, url, title, platform) != (
        item.external_id, item.source_key, item.source_url, None, "ETC",
    ):
        return "SKIP"
    # Only a single-source, single-category Explore-owned trend is refreshed.
    # Legacy/manual/mixed ownership is not inferred from a matching title.
    parent = conn.execute(text(
        "SELECT title, normalized_title, status, last_collected_at, "
        "first_collected_at FROM trends WHERE trend_id = :id" + suffix
    ), {"id": trend_id}).one_or_none()
    if parent is None:
        raise FixtureBlocked("EXPLORE_PARENT_MISSING")
    if tuple(parent[:3]) != (item.title, item.normalized_title, "ACTIVE"):
        return "SKIP"
    sources = conn.execute(text(
        "SELECT source_id FROM trend_sources WHERE trend_id = :id "
        "LIMIT 2" + suffix
    ), {"id": trend_id}).all()
    links = conn.execute(text(
        "SELECT category_id, is_primary FROM trend_category_map "
        "WHERE trend_id = :id LIMIT 2" + suffix
    ), {"id": trend_id}).all()
    if [tuple(row) for row in sources] != [(source_id,)] or [
        tuple(row) for row in links
    ] != [(category_id, 1)]:
        return "SKIP"
    previous = _datetime(collected)
    if (previous != _datetime(parent[3])
            or _datetime(parent[4]) > previous or previous >= at):
        return "SKIP"
    # Immutable predicates plus monotonic timestamps. Any unexpected rowcount
    # rolls back the entire field, including the first UPDATE.
    source = conn.execute(text(
        "UPDATE trend_sources SET collected_at = :at "
        "WHERE source_id = :source AND trend_id = :id AND platform = 'ETC' "
        "AND external_id = :external AND source_key = :key "
        "AND source_url = :url AND source_title IS NULL AND collected_at = :old"
    ), {"at": at, "source": source_id, "id": trend_id,
        "external": ident, "key": key, "url": url, "old": previous})
    if source.rowcount != 1:
        raise FixtureBlocked("EXPLORE_REFRESH_SOURCE_CONFLICT")
    trend = conn.execute(text(
        "UPDATE trends SET last_collected_at = :at, summary = :summary "
        "WHERE trend_id = :id AND status = 'ACTIVE' "
        "AND title = :title AND normalized_title = :normalized "
        "AND last_collected_at = :old"
    ), {"at": at, "summary": item.summary, "id": trend_id,
        "title": item.title, "normalized": item.normalized_title, "old": previous})
    if trend.rowcount != 1:
        raise FixtureBlocked("EXPLORE_REFRESH_TREND_CONFLICT")
    return "REFRESH"


def _stage_field(conn: Connection, field: ExploreField, *, lock: bool):
    """Caller owns authorization and transaction; no commit in this helper."""
    if type(field) is not ExploreField or not conn.in_transaction():
        raise FixtureBlocked("EXPLORE_TRANSACTION_REQUIRED")
    if lock:
        if (conn.dialect.name not in {"mysql", "mariadb"}
                or conn.exec_driver_sql(
                    "SELECT @@in_transaction",
                ).scalar_one() != 1):
            raise FixtureBlocked("EXPLORE_TRANSACTION_REQUIRED")
    else:
        _verify_memory_database(conn)
    at = field.observed_at.replace(tzinfo=None)
    # Lock each category in deterministic order before any candidate DML.
    categories = {
        child: _category_id(conn, field.root, child, lock=lock)
        for child in sorted({item.child_name for item in field.items})
    }
    counts = {"INSERT": 0, "REFRESH": 0, "SKIP": 0}
    for item in field.items:
        result = _process_item(conn, item, categories[item.child_name], at, lock=lock)
        counts[result] += 1
    return FieldCounts(counts["INSERT"], counts["REFRESH"], counts["SKIP"])


def run_synthetic_field(
    engine: Engine, journal: SyntheticJournal, batch, *, slot, now,
):
    """SQLite memory test orchestration; never connects to an operational DB."""
    url = engine.url
    if url.drivername not in {"sqlite", "sqlite+pysqlite"} or (
        url.database not in {None, "", ":memory:"} or url.query
    ) or type(journal) is not SyntheticJournal:
        return FieldResult("BLOCKED_NON_SYNTHETIC_TARGET")
    field = project_field(batch, slot=slot, now=now)
    journal.check_ready()
    attempt = uuid4().hex
    journal.claim(field.batch_id, field.digest, attempt)
    state, counts = "COMMIT_UNKNOWN", None
    try:
        with engine.connect() as conn:
            tx = conn.begin()
            try:
                counts = _stage_field(conn, field, lock=False)
            except Exception:
                tx.rollback()
                state = "ROLLED_BACK"
            else:
                tx.commit()
                state = "COMMITTED"
    except Exception:
        state = "COMMIT_UNKNOWN"
    # BaseException leaves STARTED; neither uncertain commit nor journal
    # finalization failure may trigger automatic replay.
    try:
        journal.finish(field.batch_id, field.digest, attempt, state)
    except JournalBlocked:
        return FieldResult("HOLD_JOURNAL_FINALIZATION")
    return FieldResult(state, counts if state == "COMMITTED" else None)
