"""FR-R18-A01 against the existing explicitly approved test MariaDB only."""

from dataclasses import replace
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from uuid import uuid4

import pytest
from sqlalchemy import text

from app.trend_collection.publication_policy import PopularitySnapshot
from app.trend_collection.searchapi_explore_snapshot import (
    PREFIX,
    ExploreItem,
    source_url,
)
from app.trend_collection.supply_adapter import SupplyBlocked
from scripts import auto_supply_control as control, run_auto_supply as base
from scripts.explore_writer_transaction import _process_item

NOW = datetime(2026, 12, 7, 12, tzinfo=timezone.utc)
pytestmark = pytest.mark.integration


def key(identity):
    return sha256(f"ETC:{identity}".encode()).hexdigest()


@pytest.fixture
def game(db_session):
    conn = db_session.connection()
    assert conn.execute(text("SELECT DATABASE()")).scalar_one() == "trend_leader_test"
    assert "MariaDB" in conn.execute(text("SELECT VERSION()")).scalar_one()
    tag = uuid4().hex
    game_id = str(10**18 + int(tag[:14], 16))
    root = conn.execute(text(
        "SELECT category_id FROM categories WHERE category_code='GAME'"
    )).scalar_one_or_none()
    if root is None:
        root = conn.execute(text(
            "INSERT INTO categories "
            "(category_code,category_name,sort_order,is_active) "
            "VALUES ('GAME',:name,0,1)"
        ), {"name": f"Game root {tag}"}).lastrowid
    child = conn.execute(text(
        "INSERT INTO categories (category_name,parent_id,sort_order,is_active) "
        "VALUES (:name,:parent,0,1)"
    ), {"name": f"Game fixture {tag}", "parent": root}).lastrowid
    topic = PREFIX + sha256(tag.encode()).hexdigest()
    entity = "igdb:" + game_id
    external = f"{topic}:{entity}"
    explore = ExploreItem(
        candidate_identity=topic, entity_key=entity, external_id=external,
        source_key=key(external), title=f"Explore {tag}", normalized_title=tag,
        source_url=source_url("GAME"), summary="Synthetic observation",
        child_name="PC 게임", evidence_ref="a" * 64,
    )
    identity = "igdb-game:" + game_id
    legacy = PopularitySnapshot(
        profile_id=base.PROFILE, policy_version=base.VERSION, target="fixture",
        candidate_identity=identity, evidence_ref="b" * 64,
        title=f"IGDB alias {tag}", normalized_title=tag + "-alias",
        summary="Synthetic visits observation",
        source_url="https://www.igdb.com/games/fixture",
        external_id=identity, source_key=key(identity), platform="ETC",
        parent_code="GAME", child_name="PC 게임", observed_at_utc=NOW.isoformat(),
        calculated_at_utc=NOW.isoformat(), rank=1, metric_id=1,
        proposed_status="ACTIVE",
    )
    return conn, child, explore, legacy


def insert(conn, child, item, *, status="ACTIVE", age=0):
    return base.insert_trend_item(
        conn, item, category_id=child,
        collected_at=(NOW - timedelta(hours=age)).replace(tzinfo=None),
        summary=item.summary, is_primary=True, status=status, platform="ETC",
    )


@pytest.mark.parametrize("status,age", [("ACTIVE", 0), ("HIDDEN", 0), ("ACTIVE", 72)])
def test_reverse_same_game_alias_is_nonwriting_skip(game, status, age):
    conn, child, explore, legacy = game
    trend_id = insert(conn, child, explore, status=status, age=age)
    before = conn.execute(text(
        "SELECT status,last_collected_at,summary FROM trends WHERE trend_id=:id"
    ), {"id": trend_id}).one()
    result = base.inspect_snapshot(conn, legacy)
    assert result == "SKIP_EXISTING_RELEASE"
    assert conn.execute(text(
        "SELECT status,last_collected_at,summary FROM trends WHERE trend_id=:id"
    ), {"id": trend_id}).one() == before
    assert conn.execute(text(
        "SELECT count(*) FROM trend_sources WHERE external_id=:id"
    ), {"id": legacy.external_id}).scalar_one() == 0
    assert control._confirmed_igdb_game(
        {"candidate_identity": legacy.candidate_identity},
        {"candidate_identity": legacy.candidate_identity, "status": result},
    ) == int(legacy.external_id.split(":")[1])


@pytest.mark.parametrize("status", ["ACTIVE", "HIDDEN"])
def test_forward_legacy_same_game_no_insert_or_refresh(game, status):
    conn, child, explore, legacy = game
    trend_id = insert(conn, child, legacy, status=status, age=72)
    before = conn.execute(text(
        "SELECT last_collected_at FROM trends WHERE trend_id=:id"
    ), {"id": trend_id}).scalar_one()
    assert _process_item(conn, explore, child, NOW.replace(tzinfo=None),
                         lock=True) == "SKIP"
    assert conn.execute(text(
        "SELECT last_collected_at FROM trends WHERE trend_id=:id"
    ), {"id": trend_id}).scalar_one() == before
    assert conn.execute(text(
        "SELECT count(*) FROM trend_sources WHERE external_id=:id"
    ), {"id": explore.external_id}).scalar_one() == 0


@pytest.mark.parametrize("kind", ["key", "multiple", "both", "title", "url"])
def test_reverse_ambiguous_cross_supplier_identity_holds(game, kind):
    conn, child, explore, legacy = game
    if kind == "key":
        explore = replace(explore, source_key="c" * 64)
    if kind == "url":
        explore = replace(explore, source_url=source_url("FOOD"))
    insert(conn, child, explore)
    if kind == "multiple":
        topic = PREFIX + "d" * 64
        external = f"{topic}:{explore.entity_key}"
        insert(conn, child, replace(
            explore, candidate_identity=topic, external_id=external,
            source_key=key(external), title="Other " + explore.title,
            normalized_title=explore.normalized_title + "-other",
        ))
    elif kind == "both":
        insert(conn, child, legacy)
    elif kind == "title":
        identity = "fixture-other:" + uuid4().hex
        insert(conn, child, replace(
            legacy, candidate_identity=identity, external_id=identity,
            source_key=key(identity),
        ))
    with pytest.raises(SupplyBlocked):
        base.inspect_snapshot(conn, legacy)


def test_different_game_does_not_match_suffix(game):
    conn, child, explore, legacy = game
    entity = explore.entity_key + "1"
    external = f"{explore.candidate_identity}:{entity}"
    insert(conn, child, replace(explore, entity_key=entity,
                               external_id=external, source_key=key(external)))
    assert base.inspect_snapshot(conn, legacy) == "NEW"
