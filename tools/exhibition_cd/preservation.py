"""Read-only snapshot of exhibition trend tables and independent visibility.

Only counts, digests, and numeric IDs leave the container. No user tables,
provider calls, raw row content, URL, environment or credential values emitted.
"""

import inspect
import json
import re
from datetime import datetime, timedelta

import audit
from contract import Hold

TABLES = {
    "categories": "category_id",
    "trends": "trend_id",
    "trend_sources": "source_id",
    "trend_category_map": "trend_category_id",
    "trend_related_articles": "article_id",
}
ROW_LIMIT = 4096
MAX_BYTES = 8 * 1024 * 1024
SNAPSHOT_STAGES = {
    "SNAPSHOT_ENV", "SNAPSHOT_DB_CONNECT", "SNAPSHOT_DB_IDENTITY",
    "SNAPSHOT_TRANSACTION", "SNAPSHOT_DB_CLOCK", "SNAPSHOT_TABLE_READ",
    "SNAPSHOT_TABLE_SERIALIZE", "SNAPSHOT_VISIBILITY_INPUT",
    "SNAPSHOT_EXPLORE_COUNT", "SNAPSHOT_VISIBILITY", "SNAPSHOT_FINISH",
}


def require(ok, code):
    if not ok:
        raise Hold(code)


def visible_ids(trends, sources, now, *, explore):
    """Mirror reviewed query ordering and expired-source exclusion.
    UTC-naive DB values; Explore includes a future-time exclusion.
    """
    expired = set()
    for trend_id, platform, external_id, collected_at in sources:
        if platform != "ETC" or not external_id:
            continue
        if external_id.startswith("igdb-game:"):
            stale = collected_at <= now - timedelta(days=30)
        elif external_id.startswith("searchapi-interest:"):
            stale = collected_at <= now - timedelta(hours=24)
        elif explore and external_id.startswith("searchapi-explore-topic:"):
            stale = (collected_at <= now - timedelta(hours=48) or collected_at > now)
        else:
            stale = False
        if stale:
            expired.add(trend_id)
    return [row[0] for row in sorted(trends, key=lambda r: (r[2], r[0]), reverse=True)
            if row[1] == "ACTIVE" and row[0] not in expired]


PROBE = r'''
import hashlib
import os
import sys
from pathlib import Path
from sqlalchemy import text

stage = "SNAPSHOT_ENV"
try:
    env = dict(os.fsdecode(kv).split("=", 1) for kv in
               Path("/proc/1/environ").read_bytes().split(b"\0") if b"=" in kv)
    if not env.get("JWT_SECRET_KEY"):
        raise ValueError()
    os.environ.clear()
    os.environ.update(env)
    stage = "SNAPSHOT_DB_CONNECT"
    from app.db.session import engine
    result = {"tables": {}}
    with engine.connect() as conn:
        stage = "SNAPSHOT_DB_IDENTITY"
        db, user = conn.execute(text("SELECT DATABASE(), CURRENT_USER()")).one()
        require(db == "trend_leader_exhibition" and user == "tl_exhibition_" + ROLE + "@%",
                "DB_TARGET_MISMATCH")
        stage = "SNAPSHOT_TRANSACTION"
        conn.rollback()
        conn.exec_driver_sql("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        conn.exec_driver_sql("START TRANSACTION READ ONLY")
        stage = "SNAPSHOT_DB_CLOCK"
        now = conn.exec_driver_sql("SELECT UTC_TIMESTAMP(6)").scalar_one()
        require(type(now) is datetime and now.tzinfo is None, "DB_CLOCK")
        for table, pk in TABLES.items():
            stage = "SNAPSHOT_TABLE_READ"
            rows = conn.exec_driver_sql(
                f"SELECT * FROM {table} ORDER BY {pk} LIMIT {ROW_LIMIT + 1}")
            columns = list(rows.keys())
            fetched = rows.fetchall()
            require(len(fetched) <= ROW_LIMIT, "SNAPSHOT_ROW_LIMIT")
            stage = "SNAPSHOT_TABLE_SERIALIZE"
            def encode(value):
                if isinstance(value, datetime):
                    return {"datetime": value.isoformat()}
                raise ValueError()
            data = json.dumps([columns, [list(r) for r in fetched]], default=encode,
                              ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()
            require(len(data) <= MAX_BYTES, "SNAPSHOT_BYTE_LIMIT")
            result["tables"][table] = {"count": len(fetched),
                                        "digest": hashlib.sha256(data).hexdigest()}
        stage = "SNAPSHOT_VISIBILITY_INPUT"
        trends = conn.exec_driver_sql(
            "SELECT trend_id, status, last_collected_at FROM trends").all()
        sources = conn.exec_driver_sql(
            "SELECT trend_id, platform, external_id, collected_at FROM trend_sources").all()
        # SQL collation semantics match the database namespace comparison.
        stage = "SNAPSHOT_EXPLORE_COUNT"
        result["explore_source_count"] = conn.execute(text(
            "SELECT COUNT(*) FROM trend_sources WHERE platform = 'ETC' "
            "AND external_id LIKE :pattern"),
            {"pattern": "searchapi-explore-topic:%"}).scalar_one()
        stage = "SNAPSHOT_VISIBILITY"
        # For a bounded window, check visibility on both sides. A TTL boundary
        # during checks is HOLD rather than falsely reporting lost data.
        for policy in ("legacy", "explore"):
            before = visible_ids(trends, sources, now - timedelta(seconds=30),
                                 explore=policy == "explore")
            after = visible_ids(trends, sources, now + timedelta(seconds=30),
                                explore=policy == "explore")
            require(before == after and len(before) <= 50, "VISIBILITY_UNSTABLE_OR_PAGED")
            result[policy] = before
        stage = "SNAPSHOT_FINISH"
        conn.rollback()
    engine.dispose()
    print(json.dumps(result, sort_keys=True))
except Exception:
    # A fixed phase marker only; never echo raw SQL, parameters or errors.
    print(stage)
    raise SystemExit(2)
'''


def capture(role="reader"):
    # Auth is allowed only for recovery when the Reader is unavailable.
    # Both use the same fixed read-only transaction, never user tables.
    require(role in {"reader", "auth"}, "DATA_ROLE_INVALID")
    source = ("import json\nfrom datetime import datetime, timedelta\n"
              "class Hold(ValueError): pass\n"
              + "\n".join(f"{key} = {value!r}" for key, value in (
                  ("TABLES", TABLES), ("ROW_LIMIT", ROW_LIMIT), ("MAX_BYTES", MAX_BYTES),
                  ("ROLE", role)))
              + "\n" + inspect.getsource(require) + "\n" + inspect.getsource(visible_ids)
              + "\n" + PROBE)
    result = audit.run_fixed(["/usr/bin/docker", "--host", "unix:///var/run/docker.sock",
                              "exec", audit.NAMES[role], "python", "-B", "-c", source])
    if result.returncode != 0:
        marker = result.stdout.strip()
        raise Hold(marker if result.returncode == 2 and marker in SNAPSHOT_STAGES
                   else "DATA_SNAPSHOT_HOLD")
    require(len(result.stdout) <= 16384, "DATA_SNAPSHOT_HOLD")
    raw = json.loads(result.stdout)
    require(type(raw) is dict and set(raw) == {"tables", "legacy", "explore", "explore_source_count"}
            and set(raw["tables"]) == set(TABLES), "DATA_SNAPSHOT_SHAPE")
    for table in raw["tables"].values():
        require(type(table) is dict and set(table) == {"count", "digest"}
                and type(table["count"]) is int and 0 <= table["count"] <= ROW_LIMIT
                and isinstance(table["digest"], str)
                and re.fullmatch(r"[0-9a-f]{64}", table["digest"]), "DATA_DIGEST_INVALID")
    count = raw["explore_source_count"]
    require(type(count) is int and 0 <= count <= raw["tables"]["trend_sources"]["count"],
            "EXPLORE_COUNT_INVALID")
    for policy in ("legacy", "explore"):
        ids = raw[policy]
        require(type(ids) is list and len(ids) <= 50 and
                all(type(i) is int and i > 0 for i in ids) and len(set(ids)) == len(ids),
                "DATA_VISIBILITY_INVALID")
    return raw


def require_legacy_safe(snapshot):
    # Even a currently eligible or hidden Explore row can later become visible
    # without its 48h gate in the legacy API. Never activate that policy over it.
    require(type(snapshot.get("explore_source_count")) is int and
            snapshot["explore_source_count"] == 0, "LEGACY_EXPLORE_POLICY_HOLD")


def same_data(before, after):
    require(before["tables"] == after["tables"], "TREND_DATA_DRIFT")


def verify_page(response, expected):
    data = audit.success_data(*response)
    require(data.get("has_next") is False and data.get("next_cursor") is None
            and type(data.get("items")) is list, "PAGE_INCOMPLETE")
    require([row["trend_id"] for row in data["items"]] == expected,
            "VISIBLE_TRENDS_MISMATCH")
