"""F-5 real MariaDB + SQLite journal; invoked only by guarded CI grants smoke.

The host approval, credential loading and root-ancestor check are substituted.
Commit reply loss and journal finalization failure are deliberate injections.
"""

import os
import sqlite3
import tempfile
from contextlib import closing, contextmanager
from dataclasses import asdict, replace
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from sqlalchemy import create_engine, event, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session
from sqlalchemy.pool import NullPool

from app.db.seeds.category_master import seed_category_master
from app.trend_collection.r20_supply_budget import (
    BudgetAnchor,
    BudgetBlocked,
    BudgetLedger,
)
from app.trend_collection.r20_supply_cycle import apply_verified, run_cycle
from app.trend_collection.searchapi_interest_batch_v2 import collect_batch, verify_batch
from app.trend_collection.searchapi_interest_candidate_v2 import _digest
from app.trend_collection.searchapi_interest_snapshot_v2 import snapshot_from_candidate
from app.trend_collection.supply_adapter import bind_snapshot
from scripts import r20_supply_roles as roles, run_auto_supply as base
from scripts.ap3_writer_journal import JournalBlocked, SyntheticJournal

NOW = datetime(2026, 12, 7, 8, tzinfo=timezone.utc)
AT = int(NOW.timestamp())


class Client:
    def __init__(self, queries):
        self.queries = queries
        self.calls = 0

    def trending_now(self):
        self.calls += 1
        return {
            "search_parameters": {"engine": "google_trends_trending_now",
                                  "geo": "KR", "time": "past_24_hours"},
            "trends": [
                {"query": query, "categories": [category], "is_active": True,
                 "start_date": NOW.isoformat()}
                for query, category in self.queries
            ],
        }


def attempts(path):
    with closing(sqlite3.connect(path)) as conn:
        return dict(conn.execute("SELECT batch_id,state FROM attempts"))


def batch_id(item):
    return "auto-" + sha256(item.candidate_identity.encode()).hexdigest()


def rows(engine, item):
    with engine.connect() as conn:
        return [tuple(row) for row in conn.execute(text(
            "SELECT t.trend_id,t.title,t.status,t.last_collected_at,"
            "s.external_id,s.source_key,s.source_url,m.is_primary,"
            "p.category_code,c.category_name FROM trends t "
            "LEFT JOIN trend_sources s ON s.trend_id=t.trend_id "
            "LEFT JOIN trend_category_map m ON m.trend_id=t.trend_id "
            "LEFT JOIN categories c ON m.category_id=c.category_id "
            "LEFT JOIN categories p ON c.parent_id=p.category_id "
            "WHERE t.normalized_title=:title"
        ), {"title": item.normalized_title}).all()]


@contextmanager
def fail_map(engine):
    def inject(conn, cursor, statement, params, context, many):
        if statement.startswith("INSERT INTO trend_category_map "):
            # Real FK violation after the parent and source INSERT.
            params = dict(params)
            params["category"] = -1
        return statement, params

    event.listen(engine, "before_cursor_execute", inject, retval=True)
    try:
        yield
    finally:
        event.remove(engine, "before_cursor_execute", inject)


def transaction_smoke(engine, profile):
    url = make_url(os.environ["TEST_DATABASE_URL"])
    if (url.drivername, url.host, url.port, url.database, url.username) != (
        "mysql+pymysql", "127.0.0.1", 3307, "trend_leader_test", "trend_ci",
    ) or not url.password or url.query != {"charset": "utf8mb4"}:
        raise RuntimeError("R20_CI_TRANSACTION_TARGET_MISMATCH")
    if (profile.port, profile.database, profile.current_user) != (
        3307, "trend_leader_test", "trend_auto_writer@%",
    ) or engine.url.host != "127.0.0.1":
        raise RuntimeError("R20_CI_WRITER_TARGET_MISMATCH")
    maintainer = create_engine(url, poolclass=NullPool, hide_parameters=True)
    tag = "R20" + uuid4().hex[:12]
    titles = []
    created = []
    try:
        with maintainer.connect() as conn:
            assert conn.exec_driver_sql(
                "SELECT DATABASE(), CURRENT_USER()"
            ).one() == ("trend_leader_test", "trend_ci@%")
            before = set(conn.exec_driver_sql(
                "SELECT category_id FROM categories"
            ).scalars())
        with Session(maintainer) as session:
            seed_category_master(session)
        with maintainer.connect() as conn:
            created = sorted(set(conn.exec_driver_sql(
                "SELECT category_id FROM categories"
            ).scalars()) - before)

        with tempfile.TemporaryDirectory(prefix="r20-transaction-") as directory:
            root = Path(directory)

            @contextmanager
            def setup(label, *, multi=False):
                folder = root / label
                folder.mkdir(mode=0o700)
                path = folder / "journal.sqlite3"
                seed = SyntheticJournal(path, profile.journal_id)
                seed.initialize_for_synthetic_test()
                info = path.stat()
                target = replace(profile, writer_uid=os.geteuid(),
                                 journal_device=info.st_dev, journal_inode=info.st_ino)
                queries = [(f"{tag}{label} 그래픽카드", "technology")]
                if multi:
                    queries = [(f"{tag}{label} 떡볶이", "food_and_drink"),
                               (f"{tag}{label} 운동화", "beauty_and_fashion"), *queries]
                collector, writer = Client(queries), Client(queries)
                preview = collect_batch(collector, {}, clock=lambda: NOW).preview
                verified = verify_batch(writer, preview, {}, clock=lambda: NOW)
                assert collector.calls == writer.calls == 1
                assert len(verified.verified) == len(queries)
                items = []
                for candidate in verified.verified:
                    item = snapshot_from_candidate(
                        candidate, verified.observed_at_utc, verified.verified_at_utc,
                        preview_ref=_digest(preview),
                    )
                    items.append(bind_snapshot(item, policy=base.VERSION,
                                               target=target.target))
                    titles.append(item.normalized_title)
                with (patch.object(base, "JOURNAL_PATH", path),
                      patch.object(roles, "_current",
                                   return_value={"preview_ref": _digest(preview)})):
                    yield target, path, base.OperationalJournal(target), items, (
                        preview, verified,
                    )

            def parent_guard(path):
                assert path == root and root.stat().st_mode & 0o077 == 0

            def write(target, item, journal, info):
                return base._write(target, item, journal, diagnostic=info)

            def blocked(target, item, journal):
                with patch.object(base, "_make_engine",
                                  side_effect=AssertionError("DB must not open")):
                    try:
                        write(target, item, journal, {})
                    except JournalBlocked as exc:
                        assert exc.args == ("JOURNAL_UNRESOLVED_ATTEMPT",)
                    else:
                        raise AssertionError("unresolved journal accepted")

            with (patch.object(base, "_root_directory", parent_guard),
                  patch.object(base, "_make_engine", return_value=engine),
                  patch.object(base, "_interest_topics", return_value={}),
                  patch.object(base, "now_utc", return_value=NOW)):
                with setup("commit") as (target, path, journal, items, _):
                    item = items[0]
                    info = {}
                    assert write(target, item, journal, info) == "COMMITTED"
                    assert info == {"journal_state": "COMMITTED"}
                    assert attempts(path) == {batch_id(item): "COMMITTED"}
                    actual = rows(engine, item)
                    assert len(actual) == 1 and actual[0][1:3] == (item.title, "ACTIVE")
                    assert actual[0][4:] == (
                        item.external_id, item.source_key, item.source_url, 1,
                        item.parent_code, item.child_name,
                    )
                    assert write(target, item, journal, {}) == "SKIP_EXISTING_RELEASE"
                    assert rows(engine, item) == actual
                    with maintainer.begin() as conn:
                        conn.execute(text(
                            "UPDATE trends SET status='HIDDEN', "
                            "last_collected_at='2000-01-01' WHERE trend_id=:id"
                        ), {"id": actual[0][0]})
                    old = rows(engine, item)
                    assert write(target, item, journal, {}) == "SKIP_EXISTING_RELEASE"
                    assert rows(engine, item) == old and old[0][2] == "HIDDEN"
                    with maintainer.begin() as conn:
                        conn.execute(text(
                            "UPDATE trend_sources SET external_id='r20-ci-other' "
                            "WHERE trend_id=:id"
                        ), {"id": actual[0][0]})
                    info = {}
                    changed = rows(engine, item)
                    assert write(target, item, journal, info) == "HOLD"
                    assert info["reason"] == "WRITER_DUPLICATE_CHECK_FAILED"
                    assert rows(engine, item) == changed
                    with maintainer.begin() as conn:
                        conn.execute(text(
                            "DELETE FROM trend_sources WHERE trend_id=:id"
                        ), {"id": actual[0][0]})
                    changed = rows(engine, item)
                    assert write(target, item, journal, {}) == "HOLD"
                    assert rows(engine, item) == changed
                    assert attempts(path) == {batch_id(item): "COMMITTED"}
                print("R20_TX_COMMIT_DUPLICATE_PASS: insert, hidden/stale, conflicts")

                with setup("rollback") as (target, path, journal, items, _):
                    item, info = items[0], {}
                    with fail_map(engine):
                        assert write(target, item, journal, info) == "HOLD"
                    assert info == {
                        "reason": "WRITER_PARENT_INSERT_FAILED", "db_error_code": 1452,
                        "journal_state": "ROLLED_BACK",
                    }
                    assert rows(engine, item) == []
                    assert attempts(path) == {batch_id(item): "ROLLED_BACK"}
                    info = {}
                    assert write(target, item, journal, info) == "HOLD"
                    assert info["reason"] == "WRITER_JOURNAL_CLAIM_FAILED"
                    assert rows(engine, item) == []
                    assert attempts(path) == {batch_id(item): "ROLLED_BACK"}
                print("R20_TX_ROLLBACK_PASS: actual FK error 1452, replay denied")

                with setup("expired") as (target, path, journal, items, data):
                    item, info = items[0], {}
                    preview, _ = data
                    now = NOW
                    expiry = NOW + timedelta(seconds=1)
                    auth = {
                        "action": "run", "ordinal": 2, "mode": "supply",
                        "approval_ref": _digest(asdict(target)),
                        "reviewed_at": NOW.isoformat(),
                        "valid_until": expiry.isoformat(),
                    }
                    slot = {
                        "ordinal": 2, "approval_ref": auth["approval_ref"],
                        "operation_ref": _digest(auth),
                        "preview_ref": _digest(preview),
                        "issued_at": NOW.isoformat(), "expires_at": expiry.isoformat(),
                    }

                    def current(profile, role):
                        assert role == "write"
                        roles.validate_operation_binding(auth, profile, slot, now)
                        return slot

                    def expire(conn, cursor, statement, params, context, many):
                        nonlocal now
                        if statement.startswith("INSERT INTO trend_category_map "):
                            now = expiry

                    event.listen(engine, "after_cursor_execute", expire)
                    try:
                        with (patch.object(roles, "_current", current),
                              patch.object(base, "now_utc", lambda: now)):
                            assert write(target, item, journal, info) == "HOLD"
                    finally:
                        event.remove(engine, "after_cursor_execute", expire)
                    assert info == {
                        "reason": "WRITER_PRECOMMIT_CHECK_FAILED",
                        "approval_cause": "R20_OPERATION_APPROVAL_OUTSIDE_VALIDITY",
                        "journal_state": "ROLLED_BACK",
                    }
                    assert rows(engine, item) == []
                    assert attempts(path) == {batch_id(item): "ROLLED_BACK"}
                print("R20_TX_EXPIRY_PASS: DML rolled back at precommit expiry")

                with setup("unknown") as (target, path, journal, items, _):
                    item, info = items[0], {}
                    original = engine.dialect.do_commit

                    def lost_reply(connection):
                        original(connection)
                        raise OSError("synthetic lost commit reply")

                    with patch.object(engine.dialect, "do_commit", lost_reply):
                        assert write(target, item, journal, info) == "HOLD"
                    assert info == {"reason": "WRITER_COMMIT_FAILED",
                                    "journal_state": "COMMIT_UNKNOWN"}
                    assert len(rows(engine, item)) == 1
                    assert attempts(path) == {batch_id(item): "COMMIT_UNKNOWN"}
                    blocked(target, item, base.OperationalJournal(target))
                print("R20_TX_UNKNOWN_PASS: real commit, reply loss, no replay")

                with setup("finalization") as (target, path, journal, items, _):
                    item = items[0]
                    with patch.object(journal, "finish", side_effect=JournalBlocked(
                        "JOURNAL_FINALIZATION_MISMATCH",
                    )):
                        try:
                            write(target, item, journal, {})
                        except JournalBlocked:
                            pass
                        else:
                            raise AssertionError("unconfirmed journal accepted")
                    assert len(rows(engine, item)) == 1
                    assert attempts(path) == {batch_id(item): "STARTED"}
                    blocked(target, item, base.OperationalJournal(target))
                print("R20_TX_FINALIZATION_PASS: real commit, STARTED blocks restart")

                with setup("partial", multi=True) as fixture:
                    target, path, journal, items, data = fixture
                    preview, verified = data
                    assert [item.parent_code for item in items] == [
                        "FOOD", "FASHION", "IT_DIGITAL",
                    ]
                    folder = root / "budget"
                    folder.mkdir(mode=0o700)
                    ledger = BudgetLedger(folder, BudgetAnchor(
                        target.r20_budget_id, target.target, target.journal_id,
                        AT - 21600,
                    ))
                    ledger.initialize()
                    # Fixture-only probe completion; actual probe verified in F-2.
                    probe = run_cycle(
                        ledger, mode="probe", approval_ref="a"*64,
                        clock=lambda: AT-21600, check_current=journal.check_ready,
                        invoke_collect=lambda *args: preview,
                        invoke_write=lambda *args: verified.outcomes,
                    )
                    assert probe.status == "PROBE_COMPLETE" and attempts(path) == {}
                    failure, called = {}, []

                    def write_one(candidate, *_):
                        item = next(x for x in items if
                                    x.candidate_identity.endswith(candidate.case_key))
                        called.append(item)
                        info = {}
                        if len(called) == 2:
                            with fail_map(engine):
                                result = write(target, item, journal, info)
                        else:
                            result = write(target, item, journal, info)
                        if result == "HOLD":
                            failure.update(base.r20_diagnostics.writer_diagnostic(info))
                        return result

                    result = run_cycle(
                        ledger, mode="supply", approval_ref="b"*64, clock=lambda: AT,
                        check_current=journal.check_ready,
                        invoke_collect=lambda *args: preview,
                        invoke_write=lambda *args: apply_verified(
                            verified, mode="supply", check_current=journal.check_ready,
                            write_one=write_one, clock=lambda: NOW, failure=failure,
                        ),
                    )
                    assert result.status == result.state.phase == "HOLD"
                    assert len(called) == 2 and result.state.reserved_requests == 4
                    assert [status for _, status in result.outcomes] == [
                        "COMMITTED", "HOLD",
                    ]
                    assert result.state.handled == (verified.verified[0].case_key,)
                    assert failure["journal_state"] == "ROLLED_BACK"
                    assert attempts(path) == {
                        batch_id(items[0]): "COMMITTED",
                        batch_id(items[1]): "ROLLED_BACK",
                    }
                    assert [len(rows(engine, item)) for item in items] == [1, 0, 0]
                    try:
                        run_cycle(
                            ledger, mode="supply", approval_ref="b"*64,
                            clock=lambda: AT+21600, check_current=journal.check_ready,
                            invoke_collect=lambda *a: None, invoke_write=lambda *a: (),
                        )
                    except BudgetBlocked:
                        pass
                    else:
                        raise AssertionError("HOLD reservation replayed")
                    assert ledger.state() == result.state
                print("R20_TX_PARTIAL_PASS: commit, rollback, third not run")
    finally:
        try:
            with maintainer.begin() as conn:
                for title in titles:
                    conn.execute(text(
                        "DELETE FROM trends WHERE normalized_title=:title"
                    ), {"title": title})
                for category_id in reversed(created):
                    conn.execute(text(
                        "DELETE FROM categories WHERE category_id=:id"
                    ), {"id": category_id})
        finally:
            maintainer.dispose()
    print("R20_MARIADB_TRANSACTION_SMOKE_PASS")
