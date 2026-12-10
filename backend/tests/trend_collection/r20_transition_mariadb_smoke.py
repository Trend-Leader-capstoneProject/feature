"""A04 retirement -> exact grants on disposable hosted CI only.

Real protected files, flock, OperationalJournal and MariaDB sessions.
Predecessor/WSL attestations, clock and systemd properties are fixtures.
No operational activation, budget issuance, supplier or trend DML.
"""

import json
import os
import secrets
import sys
import tempfile
from dataclasses import asdict, replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from sqlalchemy import create_engine
from sqlalchemy.engine import URL
from sqlalchemy.pool import NullPool

NOW = datetime(2026, 12, 7, 12, tzinfo=timezone.utc)
AT = int(NOW.timestamp())


def record(path, value):
    path.write_text(json.dumps(value), encoding="utf-8")
    path.chmod(0o600)


def quiescent(unit, keys):
    if unit.endswith(".timer"):
        return {"LoadState": "loaded", "ActiveState": "inactive",
                "UnitFileState": "disabled"}
    return {"LoadState": "loaded", "ActiveState": "failed",
            "MainPID": "0", "ControlPID": "0"}


def exercise(root, engine, change_grants):
    from app.trend_collection.explore_followup_budget import (
        FOLLOWUP_SCOPE,
        issuance,
        reservation,
        reservation_name,
    )
    from app.trend_collection.publication_policy import _digest
    from app.trend_collection.searchapi_explore_snapshot import field_batch_id
    from scripts import (
        explore_supply_control as explore,
        r20_supply_control as control,
        r20_supply_transition as transition,
        run_auto_supply as base,
    )
    from scripts.ap3_writer_isolation import IsolationError
    from scripts.ap3_writer_journal import SyntheticJournal

    def session(profile, *, previous, accepted):
        # Map only at the CI DB boundary, never in production parsing.
        target = replace(profile, port=3307, database="trend_leader_test",
                         current_user="trend_auto_writer@%")
        with engine.connect() as conn:
            try:
                base._verify_session(conn, target, explore=previous)
            except IsolationError as exc:
                assert not accepted and exc.args == ("GRANT_PROFILE_MISMATCH",)
            else:
                assert accepted, "wrong grant contract accepted"

    def fixture(scenario):
        directory = root / scenario
        directory.mkdir(mode=0o700)
        controls = directory / "control"
        controls.mkdir(mode=0o700)
        journal_dir = directory / "journal"
        journal_dir.mkdir(mode=0o700)
        path = journal_dir / "journal.sqlite3"
        SyntheticJournal(path, "a" * 32).initialize_for_synthetic_test()
        os.chown(journal_dir, 1002, 1002)
        os.chown(path, 1002, 1002)
        common = {
            "enabled": True, "profile_id": base.PROFILE,
            "policy_version": base.VERSION, "environment": "lightsail",
            "collector_uid": 1001, "writer_uid": 1002, "port": 3309,
            "database": "isolated", "current_user": "trend_auto_writer@local",
            "journal_id": "a" * 32, "journal_device": path.stat().st_dev,
            "journal_inode": path.stat().st_ino, "approved_by": "CI fixture",
            "g5_ref": "CI fixture rights", "g6_ref": "CI fixture review",
            "valid_until": (NOW + timedelta(days=1)).isoformat(),
        }
        old = {
            **common, "approved_at": (NOW - timedelta(days=2)).isoformat(),
            "sources": [{"source_id": base.EXPLORE_SOURCE_ID,
                         "scope": FOLLOWUP_SCOPE, "rights": base.RIGHTS,
                         "rights_ref": "CI fixture rights",
                         "evidence_rights_ref": "CI fixture evidence",
                         "game_rights_ref": "CI fixture game"}],
            "followup_budget": {
                "budget_id": "b" * 32, "start_ordinal": 4, "max_ordinal": 6,
                "requests_per_cycle": 6, "wsl_not_before": AT - 48 * 3600,
                "wsl_terminal_ref": "CI fixture WSL retirement",
            },
        }
        staged = {
            **common, "approved_at": (NOW - timedelta(minutes=30)).isoformat(),
            "sources": [{"source_id": base.INTEREST_SOURCE_ID,
                         "scope": base.R20_SCOPE, "rights": base.RIGHTS,
                         "rights_ref": "CI fixture rights"}],
            "r20_budget_id": "c" * 64, "r20_mode": "probe",
        }
        historical = base.parse_profile(old, NOW, explore=True)
        profile = base.parse_profile(staged, NOW, r20=True)
        digest = _digest(asdict(historical))
        previous = {"pending": scenario == "pending",
                    "not_before": AT - 3600, "rate_failures": 0}
        state = {
            "version": 2, "journal_id": historical.journal_id,
            "target": historical.target, "budget_id": "b" * 32,
            "approval_digest": digest, "ordinal": 5, "next_group": 1,
            "pending": False, "not_before": AT - 60,
            "last_clock": AT - 12 * 3600 - 60, "rate_failures": 1,
            "outcomes": [{"root": "IT_DIGITAL", "status": "RATE",
                          "inserted": 0, "refreshed": 0, "skipped": 0}],
        }
        revoked = {**old, "enabled": False}
        retirement = {
            "version": 1, "previous_approval": revoked,
            "legacy_state_ref": _digest(previous), "explore_state_ref": _digest(state),
            "retired_at": AT - 3600, "retirement_ref": "CI fixture retirement",
            "wsl_terminal_ref": old["followup_budget"]["wsl_terminal_ref"],
            "supplier_not_before": transition.SUPPLIER_COOLDOWN_FLOOR,
            "budget_id": profile.r20_budget_id,
        }
        files = {
            "approval.json": old if scenario == "not_revoked" else revoked,
            transition.TRANSITION_NAME: retirement,
            transition.NEXT_APPROVAL_NAME: staged,
            "scheduler-state.json": previous, explore.STATE_NAME: state,
            explore.SLOT_NAME: {"disabled": True},
            transition.ISSUANCE_NAME: issuance(historical, digest),
            reservation_name(5): reservation(historical, digest, 5),
        }
        for name, value in files.items():
            record(controls / name, value)
        for name in ("scheduler.lock", "control.lock"):
            (controls / name).touch(mode=0o600)
        return controls, path, historical, profile

    cases = (
        ("not_revoked", "R20_REVOKED_APPROVAL_ARCHIVE_MISMATCH"),
        ("pending", "R20_PREDECESSOR_STATE_CHANGED_OR_PENDING"),
        ("started", "R20_PREDECESSOR_JOURNAL_UNRESOLVED"),
        ("unknown", "R20_PREDECESSOR_JOURNAL_UNRESOLVED"),
        ("slot6", "R20_PREDECESSOR_JOURNAL_COLLISION"),
        ("ready", None),
    )
    for scenario, expected in cases:
        controls, path, historical, profile = fixture(scenario)
        with (patch.object(base, "CONTROL", controls),
              patch.object(base, "JOURNAL_PATH", path),
              patch.object(base, "now_utc", return_value=NOW),
              patch.object(transition, "_unit_properties", quiescent)):
            journal = base.OperationalJournal(profile)
            batch = field_batch_id("FOOD", 5)
            journal.claim(batch, "d" * 64, "e" * 32)
            journal.finish(batch, "d" * 64, "e" * 32, "COMMITTED")
            if scenario in {"started", "unknown", "slot6"}:
                extra = field_batch_id("FOOD", 6) if scenario == "slot6" else (
                    field_batch_id("GAME", 5)
                )
                journal.claim(extra, "f" * 64, "1" * 32)
                if scenario != "started":
                    terminal = "COMMITTED" if scenario == "slot6" else "COMMIT_UNKNOWN"
                    journal.finish(extra, "f" * 64, "1" * 32, terminal)
            before = {p.name: p.read_bytes() for p in controls.iterdir()}
            with journal._locked() as conn:
                journal_before = conn.execute("SELECT * FROM attempts").fetchall()

            session(historical, previous=True, accepted=True)
            session(profile, previous=False, accepted=False)
            with control._lock("scheduler.lock"), control._lock("control.lock"):
                try:
                    result = transition.check_before_switch()
                except transition.TransitionBlocked as exc:
                    assert expected is not None and exc.args == (expected,)
                else:
                    assert expected is None
                    assert result.ordinal == 5
                    assert result.reserved_requests == result.unspent_requests == 6
                    assert result.not_before == AT - 60
                    # Separate CI-only administrator step, not a gate side effect.
                    session(historical, previous=True, accepted=True)
                    change_grants()
                    session(profile, previous=False, accepted=True)
                    session(historical, previous=True, accepted=False)
                    assert transition.check_before_switch() == result
            assert {p.name: p.read_bytes() for p in controls.iterdir()} == before
            with journal._locked() as conn:
                after = conn.execute("SELECT * FROM attempts").fetchall()
                assert after == journal_before
            assert not (controls / reservation_name(6)).exists()
            if expected:
                session(historical, previous=True, accepted=True)
                session(profile, previous=False, accepted=False)
                print(f"R20_A04_{scenario.upper()}_PASS: blocked, grants preserved")
            else:
                print("R20_A04_SWITCH_PASS: new grants, retired records preserved")


def main():
    if os.getuid() != 0 or os.geteuid() != 0:
        raise RuntimeError("R20_CI_ROOT_REQUIRED")
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from r20_mariadb_grants_smoke import (
        ACCOUNT,
        DATABASE,
        TABLE_IDS,
        USER,
        WRITE_TABLES,
        admin,
        require_isolated,
    )

    container = require_isolated()
    password = secrets.token_hex(24)
    created = False
    engine = None
    try:
        admin(container, f"CREATE USER {ACCOUNT} IDENTIFIED BY '{password}'")
        created = True
        for table in TABLE_IDS:
            privileges = "SELECT, INSERT" if table in WRITE_TABLES else "SELECT"
            admin(container, f"GRANT {privileges} ON {DATABASE}.{table} TO {ACCOUNT}")
        admin(container, f"GRANT UPDATE (last_collected_at, summary) "
              f"ON {DATABASE}.trends TO {ACCOUNT}")
        admin(container, f"GRANT UPDATE (collected_at) "
              f"ON {DATABASE}.trend_sources TO {ACCOUNT}")
        engine = create_engine(
            URL.create("mysql+pymysql", username=USER, password=password,
                       host="127.0.0.1", port=3307, database=DATABASE),
            poolclass=NullPool, hide_parameters=True,
            connect_args={"connect_timeout": 5, "read_timeout": 5,
                          "write_timeout": 5, "charset": "utf8mb4"},
        )

        def change_grants():
            admin(container, f"REVOKE UPDATE (last_collected_at, summary) "
                  f"ON {DATABASE}.trends FROM {ACCOUNT}")
            admin(container, f"REVOKE UPDATE (collected_at) "
                  f"ON {DATABASE}.trend_sources FROM {ACCOUNT}")

        with tempfile.TemporaryDirectory(prefix="r20-a04-", dir="/run") as directory:
            exercise(Path(directory), engine, change_grants)
    finally:
        if engine is not None:
            engine.dispose()
        if created:
            admin(container, f"DROP USER {ACCOUNT}")
    count = admin(container, f"SELECT COUNT(*) FROM mysql.user WHERE User='{USER}'")
    assert count == "0"
    assert not admin(container, "SHOW GRANTS FOR PUBLIC")
    print("R20_A04_TRANSITION_MARIADB_SMOKE_PASS: test-only account removed")


if __name__ == "__main__":
    main()
