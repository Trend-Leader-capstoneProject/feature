"""R20 policy vs actual seed and MariaDB category resolution in rollback fixtures."""

from collections import Counter
from datetime import datetime, timezone

import pytest
from sqlalchemy import text

from app.db.seeds.category_master import CATEGORY_MASTER, seed_category_master
from app.trend_collection import r20_supply_diagnostics as diag
from app.trend_collection.searchapi_discovery import TrendingLead
from app.trend_collection.searchapi_interest_candidate_v2 import ROOT_ORDER
from app.trend_collection.searchapi_interest_contextual_v2 import (
    TYPE_PAIRS,
    V2_PAIRS,
    classify_v2,
)
from scripts import r20_supply_control as control, run_auto_supply as base
from scripts.ap3_writer_transaction import FixtureBlocked, _category_id

PAIRS = sorted(V2_PAIRS)
PARENT, CHILD = "IT_DIGITAL", "PC·하드웨어"


def test_policy_is_subset_of_seed_and_no_implicit_scope_expansion():
    seed = {
        (root.category_code.value, child)
        for root in CATEGORY_MASTER for child, _ in root.children
    }
    assert set(ROOT_ORDER) == {parent for parent, _ in V2_PAIRS}
    assert V2_PAIRS <= seed
    assert set(TYPE_PAIRS.values()) <= V2_PAIRS
    assert Counter(root for root, _ in V2_PAIRS) == {
        "FASHION": 6, "BEAUTY": 6, "FOOD": 7, "ENTERTAINMENT": 7, "IT_DIGITAL": 4,
    }
    assert {pair for pair in seed - V2_PAIRS if pair[0] != "GAME"} == {
        ("IT_DIGITAL", "플랫폼·서비스"), ("IT_DIGITAL", "기타"),
    }


@pytest.mark.parametrize("parent,child", PAIRS)
def test_approved_catalog_pair_classifies_exactly(parent, child):
    query = "테스트고유명"
    lead = TrendingLead(query, datetime(2026, 12, 7, tzinfo=timezone.utc),
                        "", frozenset({parent}), True)
    decision = classify_v2(lead, {query: (parent, child)})
    assert decision.eligible and (decision.parent_code, decision.child_name) == (
        parent, child,
    )


@pytest.fixture
def seeded(db_session):
    conn = db_session.connection()
    assert conn.exec_driver_sql("SELECT DATABASE()").scalar_one() == "trend_leader_test"
    assert "MariaDB" in conn.exec_driver_sql("SELECT VERSION()").scalar_one()
    # Existing db_session owns the outer rollback transaction; the seed's
    # commit releases only its Session savepoint.
    seed_category_master(db_session)
    return db_session.connection()


@pytest.mark.integration
@pytest.mark.parametrize("parent,child", PAIRS)
def test_all_policy_pairs_resolve_to_real_seed_rows(seeded, parent, child):
    category_id = _category_id(seeded, parent, child, lock=True, detailed=True)
    row = seeded.execute(text(
        "SELECT c.category_name,c.category_code,c.is_active,"
        "p.category_code,p.parent_id,p.is_active "
        "FROM categories c JOIN categories p ON c.parent_id=p.category_id "
        "WHERE c.category_id=:id"
    ), {"id": category_id}).one()
    assert tuple(row) == (child, None, 1, parent, None, 1)
    assert seeded.exec_driver_sql("SELECT @@in_transaction").scalar_one() == 1


@pytest.mark.integration
@pytest.mark.parametrize("change,cause", [
    ("missing_child", "CATEGORY_MISSING"),
    ("missing_parent", "CATEGORY_MISSING"),
    ("inactive_child", "CATEGORY_INACTIVE"),
    ("inactive_parent", "CATEGORY_INACTIVE"),
    ("duplicate_active", "CATEGORY_AMBIGUOUS"),
    ("duplicate_inactive", "CATEGORY_AMBIGUOUS"),
    ("nested_root", "CATEGORY_STRUCTURE_MISMATCH"),
    ("coded_child", "CATEGORY_STRUCTURE_MISMATCH"),
])
def test_category_drift_fails_closed(seeded, change, cause):
    child_id = _category_id(seeded, PARENT, CHILD, lock=True, detailed=True)
    parent_id = seeded.execute(text(
        "SELECT parent_id FROM categories WHERE category_id=:id"
    ), {"id": child_id}).scalar_one()
    params = {"child": child_id, "parent": parent_id, "name": CHILD}
    if change == "missing_child":
        seeded.execute(text(
            "UPDATE categories SET category_name='R20 absent fixture' "
            "WHERE category_id=:child"
        ), params)
    elif change == "missing_parent":
        seeded.execute(text(
            "UPDATE categories SET category_code=NULL WHERE category_id=:parent"
        ), params)
    elif change == "inactive_child":
        seeded.execute(text(
            "UPDATE categories SET is_active=0 WHERE category_id=:child"
        ), params)
    elif change == "inactive_parent":
        seeded.execute(text(
            "UPDATE categories SET is_active=0 WHERE category_id=:parent"
        ), params)
    elif change.startswith("duplicate"):
        seeded.execute(text(
            "INSERT INTO categories (category_name,parent_id,is_active) "
            "VALUES (:name,:parent,:active)"
        ), {**params, "active": int(change == "duplicate_active")})
    elif change == "nested_root":
        other = seeded.execute(text(
            "SELECT category_id FROM categories WHERE category_code='FOOD'"
        )).scalar_one()
        seeded.execute(text(
            "UPDATE categories SET parent_id=:other WHERE category_id=:parent"
        ), {**params, "other": other})
    else:
        seeded.exec_driver_sql(
            "UPDATE categories SET category_code=NULL WHERE category_code='GAME'"
        )
        seeded.execute(text(
            "UPDATE categories SET category_code='GAME' WHERE category_id=:child"
        ), params)
    with pytest.raises(FixtureBlocked, match=f"^{cause}$") as exc:
        _category_id(seeded, PARENT, CHILD, lock=True, detailed=True)
    with pytest.raises(FixtureBlocked, match="FIXTURE_CATEGORY_MISSING_OR_AMBIGUOUS"):
        _category_id(seeded, PARENT, CHILD, lock=True)
    info = {}
    base._record_writer_failure(info, "CATEGORY_LOCK", exc.value, r20=True)
    failure = diag.writer_diagnostic(info)
    assert failure == {
        "stage": "WRITER", "role": "write",
        "reason": "WRITER_CATEGORY_LOCK_FAILED", "category_cause": cause,
    }


@pytest.mark.integration
def test_same_child_name_under_different_roots_is_not_ambiguous(seeded):
    ids = {
        _category_id(seeded, root, "기타", lock=True, detailed=True)
        for root in ("FOOD", "BEAUTY", "FASHION", "ENTERTAINMENT")
    }
    assert len(ids) == 4


@pytest.mark.parametrize("override", [
    {"category_cause": "secret"},
    {"category_cause": ["CATEGORY_MISSING"]},
    {"role": "collect"},
    {"stage": "CHILD_EXECUTION"},
    {"reason": "WRITER_COMMIT_FAILED"},
    {"journal_state": "ROLLED_BACK"},
])
def test_category_diagnostic_rejects_invalid_context(override):
    raw = {"stage": "WRITER", "role": "write",
           "reason": "WRITER_CATEGORY_LOCK_FAILED",
           "category_cause": "CATEGORY_MISSING"}
    with pytest.raises(ValueError, match="CHILD_PROTOCOL_INVALID"):
        diag.validate_diagnostic({**raw, **override})


def test_category_diagnostic_preserves_legacy_and_passes_ipc():
    info = {}
    exc = FixtureBlocked("CATEGORY_MISSING")
    base._record_writer_failure(info, "CATEGORY_LOCK", exc)
    assert info == {"reason": "WRITER_CATEGORY_LOCK_FAILED"}
    base._record_writer_failure(info, "CATEGORY_LOCK", exc, r20=True)
    summary = {
        "raw_total": 0, "duplicate_groups": 0, "selected_count": 0,
        "pending_evidence_total": 0, "pending_proposed_total": 0,
        "outcomes": {}, "keyword_statuses": {},
        "scope_reasons": {}, "direct_reasons": {}, "direct_methods": {},
        "assessed_by_hint": {}, "multi_tag_total": 0,
        "eligible_by_root": dict.fromkeys(ROOT_ORDER, 0),
    }
    outcomes, report = control._decode(0, {
        "status": "VERIFIED", "outcomes": [["a" * 64, "HOLD"]],
        "report": {"k1": summary, "k2": summary},
        "failure": diag.writer_diagnostic(info),
    }, "write", mode="supply")
    assert outcomes == (("a" * 64, "HOLD"),)
    assert report["failure"]["category_cause"] == "CATEGORY_MISSING"
