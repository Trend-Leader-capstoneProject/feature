"""Actual least-privilege MariaDB test on the disposable CI service only.

Never run on an operational server. The account is new and the database is
the already migrated CI test database. Allowed inserts are zero-row probes.
No production approval, provider, data publication or journal is used.
"""

import os
import re
import secrets
import subprocess
import sys
from dataclasses import replace
from pathlib import Path

from sqlalchemy import create_engine
from sqlalchemy.engine import URL
from sqlalchemy.exc import DBAPIError
from sqlalchemy.pool import NullPool

DATABASE = "trend_leader_test"
USER = "trend_auto_writer"
ACCOUNT = "'trend_auto_writer'@'%'"
ROLE = "r20_ci_grant_role"
TABLE_IDS = {
    "categories": "category_id",
    "trends": "trend_id",
    "trend_sources": "source_id",
    "trend_category_map": "trend_category_id",
}
WRITE_TABLES = ("trends", "trend_sources", "trend_category_map")
IMAGE = "mariadb:12.3.2"


def admin(container, sql):
    result = subprocess.run(
        ["docker", "exec", "-i", container, "sh", "-c",
         'exec mariadb --user=root --password="$MARIADB_ROOT_PASSWORD" '
         "--batch --skip-column-names"],
        input=sql + ";\n", text=True, capture_output=True, timeout=15,
    )
    if result.returncode != 0:
        # Do not print raw SQL, grant material or subprocess output.
        raise RuntimeError("R20_CI_ADMIN_SQL_FAILED")
    return result.stdout.strip()


def require_isolated():
    container = os.environ.get("R20_CI_MARIADB_ID", "")
    if (sys.platform != "linux" or sys.argv[1:] != ["--isolated-ci"]
            or os.environ.get("RUNNER_ENVIRONMENT") != "github-hosted"
            or not re.fullmatch(r"[a-f0-9]{64}", container)):
        raise RuntimeError("R20_CI_ISOLATION_REQUIRED")
    result = subprocess.run(
        ["docker", "inspect", "--format", "{{.State.Running}} {{.Config.Image}}",
         container], capture_output=True, text=True, check=True, timeout=10,
    )
    if result.stdout.strip() != f"true {IMAGE}":
        raise RuntimeError("R20_CI_IMAGE_MISMATCH")
    port = subprocess.run(
        ["docker", "port", container, "3306/tcp"],
        capture_output=True, text=True, check=True, timeout=10,
    )
    if not port.stdout.splitlines() or not all(
        line.endswith(":3307") for line in port.stdout.splitlines()
    ):
        raise RuntimeError("R20_CI_PORT_MISMATCH")
    if admin(container, f"SELECT COUNT(*) FROM information_schema.SCHEMATA "
             f"WHERE SCHEMA_NAME='{DATABASE}'") != "1":
        raise RuntimeError("R20_CI_DATABASE_MISSING")
    if admin(container, f"SELECT COUNT(*) FROM mysql.user "
             f"WHERE User IN ('{USER}', '{ROLE}')") != "0":
        raise RuntimeError("R20_CI_IDENTITY_ALREADY_EXISTS")
    if admin(container, "SHOW GRANTS FOR PUBLIC"):
        raise RuntimeError("R20_CI_PUBLIC_GRANTS_PREEXIST")
    return container


def denied(conn, sql, expected=(1044, 1142, 1143)):
    try:
        conn.exec_driver_sql(sql)
    except DBAPIError as exc:
        if exc.orig.args[0] not in expected:
            raise AssertionError("R20_CI_UNEXPECTED_DENIAL_CODE") from None
    else:
        raise AssertionError("R20_CI_FORBIDDEN_SQL_ACCEPTED")


def category_lock_smoke(engine, profile, base):
    """Prove real parent/child share locks under the SELECT-only account."""
    from sqlalchemy import text
    from sqlalchemy.engine import make_url

    from scripts.ap3_writer_transaction import _category_id

    # Independently compare the existing CI migration account's fixed target.
    url = make_url(os.environ["TEST_DATABASE_URL"])
    if (url.drivername, url.host, url.port, url.database, url.username) != (
        "mysql+pymysql", "127.0.0.1", 3307, DATABASE, "trend_ci",
    ) or not url.password or url.query != {"charset": "utf8mb4"}:
        raise RuntimeError("R20_CI_CATEGORY_TARGET_MISMATCH")
    maintainer = create_engine(url, poolclass=NullPool, hide_parameters=True,
                               connect_args={"connect_timeout": 5, "read_timeout": 5})
    created = []
    try:
        # Only add missing test rows; never edit an existing master fixture.
        with maintainer.begin() as conn:
            assert conn.exec_driver_sql(
                "SELECT DATABASE(), CURRENT_USER()"
            ).one() == (DATABASE, "trend_ci@%")
            parent = conn.exec_driver_sql(
                "SELECT category_id FROM categories WHERE category_code='IT_DIGITAL'"
            ).scalar_one_or_none()
            if parent is None:
                parent = conn.exec_driver_sql(
                    "INSERT INTO categories "
                    "(category_code,category_name,sort_order,is_active) "
                    "VALUES ('IT_DIGITAL','IT/디지털',6,1)"
                ).lastrowid
                created.append(parent)
            child = conn.execute(text(
                "SELECT category_id FROM categories "
                "WHERE parent_id=:parent AND category_name='PC·하드웨어'"
            ), {"parent": parent}).scalar_one_or_none()
            if child is None:
                child = conn.execute(text(
                    "INSERT INTO categories "
                    "(category_name,parent_id,sort_order,is_active) "
                    "VALUES ('PC·하드웨어',:parent,3,1)"
                ), {"parent": parent}).lastrowid
                created.append(child)
        with engine.connect() as writer, maintainer.connect() as other:
            base._verify_session(writer, profile)
            writer.rollback()
            writer.exec_driver_sql("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
            writer.exec_driver_sql("START TRANSACTION")
            assert _category_id(writer, "IT_DIGITAL", "PC·하드웨어",
                                lock=True, detailed=True) == child
            assert writer.exec_driver_sql("SELECT @@in_transaction").scalar_one() == 1
            other.exec_driver_sql("SET SESSION innodb_lock_wait_timeout=1")
            update = text("UPDATE categories SET is_active=0 WHERE category_id=:id")
            for category_id in (parent, child):
                try:
                    other.execute(update, {"id": category_id})
                except DBAPIError as exc:
                    assert exc.orig.args[0] == 1205
                    other.rollback()
                else:
                    other.rollback()
                    raise AssertionError("R20_CATEGORY_LOCK_NOT_HELD")
            writer.rollback()
            for category_id in (parent, child):
                assert other.execute(update, {"id": category_id}).rowcount == 1
            other.rollback()
            assert _category_id(writer, "IT_DIGITAL", "PC·하드웨어",
                                detailed=True) == child
        print("R20_MARIADB_CATEGORY_LOCK_PASS: parent and child blocked until rollback")
    finally:
        try:
            with maintainer.begin() as conn:
                for category_id in reversed(created):
                    conn.execute(text("DELETE FROM categories WHERE category_id=:id"),
                                 {"id": category_id})
        finally:
            maintainer.dispose()


def smoke(container):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    from app.trend_collection import r20_supply_diagnostics as diag
    from scripts import run_auto_supply as base
    from scripts.ap3_writer_isolation import IsolationError

    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from r20_mariadb_transaction_smoke import transaction_smoke

    # Deliberately constructed TEST profile; production parser disallows
    # test database names and port 3307. This is never an operational approval.
    profile = base.R20Profile(
        sources=(base.ApprovedSource(base.INTEREST_SOURCE_ID, base.R20_SCOPE,
                                     "isolated CI"),),
        environment="lightsail", collector_uid=1001, writer_uid=1002,
        port=3307, database=DATABASE, current_user=f"{USER}@%",
        journal_id="a" * 32, journal_device=1, journal_inode=2,
        approved_at="2026-12-07T01:00:00+00:00",
        valid_until="2026-12-15T00:00:00+00:00",
        approved_by="isolated CI", g5_ref="isolated CI", g6_ref="isolated CI",
        r20_budget_id="b" * 64, r20_mode="supply",
    )

    def reject(conn, expected, *, target=profile, stage="SESSION"):
        try:
            base._verify_session(conn, target)
        except (base.SupplyBlocked, IsolationError) as exc:
            if exc.args != (expected,):
                observed = (exc.args[0] if len(exc.args) == 1
                            and type(exc.args[0]) is str
                            and exc.args[0] in diag.SESSION_CAUSES else "UNKNOWN")
                raise AssertionError(
                    f"R20_CI_WRONG_SESSION_CAUSE: {expected} != {observed}",
                ) from None
            info = {}
            base._record_writer_failure(info, stage, exc, r20=True)
            assert diag.writer_diagnostic(info) == {
                "stage": "WRITER", "role": "write",
                "reason": f"WRITER_{stage}_FAILED", "session_cause": expected,
            }
        else:
            raise AssertionError("R20_CI_SESSION_UNEXPECTEDLY_ACCEPTED")

    password = secrets.token_hex(24)
    created = role_created = public_granted = False
    engine = None
    try:
        admin(container, f"CREATE USER {ACCOUNT} IDENTIFIED BY '{password}'")
        created = True
        for table in TABLE_IDS:
            privileges = "SELECT, INSERT" if table in WRITE_TABLES else "SELECT"
            admin(container, f"GRANT {privileges} ON {DATABASE}.{table} TO {ACCOUNT}")
        engine = create_engine(
            URL.create("mysql+pymysql", username=USER, password=password,
                       host="127.0.0.1", port=3307, database=DATABASE),
            poolclass=NullPool, hide_parameters=True,
            connect_args={"connect_timeout": 5, "read_timeout": 5,
                          "write_timeout": 5, "charset": "utf8mb4"},
        )
        with engine.connect() as conn:
            base._verify_session(conn, profile)
            for table, column in TABLE_IDS.items():
                conn.exec_driver_sql(f"SELECT {column} FROM {table} LIMIT 0")
                if table in WRITE_TABLES:
                    result = conn.exec_driver_sql(
                        f"INSERT INTO {table} SELECT * FROM {table} WHERE 1=0",
                    )
                    assert result.rowcount == 0
                else:
                    denied(conn, f"INSERT INTO {table} SELECT * FROM {table} WHERE 1=0")
                denied(conn, f"UPDATE {table} SET {column}={column} WHERE 1=0")
                denied(conn, f"DELETE FROM {table} WHERE 1=0")
            for table in ("users", "trend_related_articles", "trend_rank_snapshots"):
                denied(conn, f"SELECT * FROM {table} LIMIT 0")
            denied(conn, "CREATE TEMPORARY TABLE r20_ci_denied (id INT)")
            conn.rollback()
            reject(conn, "WRITER_SESSION_MISMATCH",
                   target=replace(profile, current_user=f"{USER}@localhost"))
            reject(conn, "WRITER_SESSION_MISMATCH",
                   target=replace(profile, database="not_the_test_database"))
            for variable in ("foreign_key_checks", "unique_checks"):
                conn.exec_driver_sql(f"SET SESSION {variable}=0")
                reject(conn, "WRITER_STORAGE_MISMATCH", stage="SESSION_RECHECK")
                conn.exec_driver_sql(f"SET SESSION {variable}=1")
            base._verify_session(conn, profile)
        print("R20_MARIADB_MINIMAL_GRANTS_PASS: 4 SELECT, 3 INSERT probes, denial")
        print("R20_MARIADB_SESSION_PASS: identity, engine and integrity checks")
        category_lock_smoke(engine, profile, base)

        # Use fresh sessions after every privilege change. No production
        # account exists on this service, and the test account is disposable.
        changes = (
            ("REVOKE INSERT ON {db}.trends FROM {a}",
             "GRANT INSERT ON {db}.trends TO {a}", "GRANT_PROFILE_MISMATCH"),
            ("GRANT UPDATE ON {db}.trends TO {a}",
             "REVOKE UPDATE ON {db}.trends FROM {a}", "GRANT_PROFILE_MISMATCH"),
            ("GRANT DELETE ON {db}.trend_sources TO {a}",
             "REVOKE DELETE ON {db}.trend_sources FROM {a}", "GRANT_PROFILE_MISMATCH"),
            ("GRANT SELECT ON {db}.* TO {a}",
             "REVOKE SELECT ON {db}.* FROM {a}", "GRANT_SCOPE_OR_FORMAT_UNRECOGNIZED"),
            ("GRANT UPDATE (summary) ON {db}.trends TO {a}",
             "REVOKE UPDATE (summary) ON {db}.trends FROM {a}",
             "GRANT_PROFILE_MISMATCH"),
            ("GRANT SELECT ON {db}.trend_related_articles TO {a}",
             "REVOKE SELECT ON {db}.trend_related_articles FROM {a}",
             "GRANT_PROFILE_MISMATCH"),
        )
        for change, restore, reason in changes:
            admin(container, change.format(db=DATABASE, a=ACCOUNT))
            try:
                with engine.connect() as conn:
                    reject(conn, reason)
            finally:
                admin(container, restore.format(db=DATABASE, a=ACCOUNT))
            with engine.connect() as conn:
                base._verify_session(conn, profile)
        print("R20_MARIADB_GRANT_DRIFT_PASS: missing, extra, broad, column, article")

        admin(container, f"CREATE ROLE {ROLE}")
        role_created = True
        admin(container, f"GRANT {ROLE} TO {ACCOUNT}")
        with engine.connect() as conn:
            reject(conn, "GRANT_SCOPE_OR_FORMAT_UNRECOGNIZED")
            conn.exec_driver_sql(f"SET ROLE {ROLE}")
            reject(conn, "WRITER_SESSION_MISMATCH")
        admin(container, f"REVOKE {ROLE} FROM {ACCOUNT}")
        admin(container, f"GRANT SELECT ON {DATABASE}.users TO PUBLIC")
        public_granted = True
        with engine.connect() as conn:
            # Reproduce why the previous order reported a generic GRANT
            # mismatch. Never print SHOW GRANTS authentication material.
            try:
                base.check_table_grants(
                    conn.exec_driver_sql("SHOW GRANTS").scalars().all(),
                    profile.database, profile.current_user,
                )
            except IsolationError as exc:
                assert exc.args[0] in diag.SESSION_CAUSES
            else:
                raise AssertionError("R20_CI_PUBLIC_INHERITANCE_NOT_OBSERVED")
            assert conn.exec_driver_sql("SHOW GRANTS FOR PUBLIC").all()
            reject(conn, "PUBLIC_GRANTS_PRESENT")
        print("R20_MARIADB_PUBLIC_INHERITANCE_PASS: cause identified before parser")
        admin(container, f"REVOKE SELECT ON {DATABASE}.users FROM PUBLIC")
        public_granted = False
        with engine.connect() as conn:
            base._verify_session(conn, profile)
        print("R20_MARIADB_ROLE_PUBLIC_PASS: inactive role, active role, PUBLIC")
        transaction_smoke(engine, profile)
    finally:
        if engine is not None:
            engine.dispose()
        if public_granted:
            admin(container, f"REVOKE SELECT ON {DATABASE}.users FROM PUBLIC")
        if created:
            admin(container, f"DROP USER {ACCOUNT}")
        if role_created:
            admin(container, f"DROP ROLE {ROLE}")
    assert not admin(container, "SHOW GRANTS FOR PUBLIC")
    assert admin(container, f"SELECT COUNT(*) FROM mysql.user "
                 f"WHERE User IN ('{USER}', '{ROLE}')") == "0"
    print("R20_MARIADB_GRANTS_SMOKE_PASS: test-only identity removed")


if __name__ == "__main__":
    smoke(require_isolated())
