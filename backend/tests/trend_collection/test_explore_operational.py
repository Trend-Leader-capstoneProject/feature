"""Protected scope and role-bound slots, no real secrets or operational DB."""

from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from unittest.mock import Mock

import pytest

from app.trend_collection.publication_policy import _digest
from app.trend_collection.supply_adapter import SupplyBlocked
from scripts import run_auto_supply as base, run_explore_supply as explore
from scripts.ap3_writer_isolation import IsolationError
from scripts.ap3_writer_observation import check_table_grants

NOW = datetime(2026, 11, 30, 10, tzinfo=UTC)


def raw_profile():
    return {
        "enabled": True, "profile_id": base.PROFILE,
        "policy_version": base.VERSION,
        "sources": [{
            "source_id": base.EXPLORE_SOURCE_ID, "scope": base.EXPLORE_SCOPE,
            "rights": dict(base.RIGHTS), "rights_ref": "fixture-search",
            "evidence_rights_ref": "fixture-wiki", "game_rights_ref": "fixture-game",
        }],
        "environment": "local", "collector_uid": 101, "writer_uid": 102,
        "port": 3309, "database": "trend_leader",
        "current_user": "trend_auto_writer@host",
        "journal_id": "a" * 32, "journal_device": 1, "journal_inode": 2,
        "approved_at": (NOW - timedelta(days=1)).isoformat(),
        "valid_until": (NOW + timedelta(days=1)).isoformat(),
        "approved_by": "fixture-operator", "g5_ref": "fixture-g5",
        "g6_ref": "fixture-g6",
    }


def profile():
    return base.parse_profile(raw_profile(), NOW, explore=True)


def slot_data(role="write"):
    return {
        "ordinal": 1, "root": "IT_DIGITAL", "role": role,
        "issued_at": NOW.isoformat(),
        "expires_at": (NOW + timedelta(minutes=10)).isoformat(),
        "approval_digest": _digest(asdict(profile())), "launcher_pid": 1234,
    }


def test_explore_scope_not_accepted_in_legacy():
    raw = raw_profile()
    assert profile().sources[0].scope == base.EXPLORE_SCOPE
    with pytest.raises(SupplyBlocked):
        base.parse_profile(raw, NOW)
    raw["sources"][0]["game_rights_ref"] = "TODO"
    with pytest.raises(SupplyBlocked, match="APPROVAL_EVIDENCE_MISSING"):
        base.parse_profile(raw, NOW, explore=True)


@pytest.mark.parametrize("change", [
    {"ordinal": True}, {"ordinal": 5}, {"root": "OTHER"}, {"role": "collect"},
    {"approval_digest": "0" * 64}, {"expires_at": NOW.isoformat()},
    {"launcher_pid": True}, {"launcher_pid": 1},
])
def test_slot_binding_rejects_tampering(change):
    with pytest.raises(SupplyBlocked):
        explore.parse_slot({**slot_data(), **change}, profile(), "write", NOW)


def grants():
    principal = " TO 'trend_auto_writer'@'host'"
    prefix = "\x60trend_leader\x60."
    return [
        "GRANT USAGE ON *.*" + principal,
        "GRANT SELECT ON " + prefix + "\x60categories\x60" + principal,
        "GRANT SELECT, INSERT, UPDATE (last_collected_at, summary) ON "
        + prefix + "\x60trends\x60" + principal,
        "GRANT SELECT, INSERT, UPDATE (collected_at) ON "
        + prefix + "\x60trend_sources\x60" + principal,
        "GRANT SELECT, INSERT ON "
        + prefix + "\x60trend_category_map\x60" + principal,
    ]


def test_exact_explore_grants_not_legacy():
    args = (grants(), "trend_leader", "trend_auto_writer@host")
    check_table_grants(*args, explore=True)
    with pytest.raises(IsolationError):
        check_table_grants(*args)


@pytest.mark.parametrize("replacement", [
    "UPDATE", "UPDATE (last_collected_at, summary, status)",
    "UPDATE (summary)", "UPDATE (last_collected_at, summary), DELETE",
])
def test_broad_or_incomplete_grants_blocked(replacement):
    rows = grants()
    rows[2] = rows[2].replace("UPDATE (last_collected_at, summary)", replacement)
    with pytest.raises(IsolationError):
        check_table_grants(rows, "trend_leader", "trend_auto_writer@host", explore=True)


def test_invalid_envelope_before_provider_call(monkeypatch):
    slot = explore.parse_slot(slot_data(), profile(), "write", NOW)
    monkeypatch.setattr(explore, "_assert_current", Mock())
    monkeypatch.setattr(base, "OperationalJournal", Mock())
    adapter = Mock()
    monkeypatch.setattr(explore, "_adapter", adapter)
    with pytest.raises(SupplyBlocked, match="EXPLORE_ENVELOPE_INVALID"):
        explore.run_role(profile(), slot, {"slot": 2})
    adapter.assert_not_called()


def test_role_bound_adapter_uses_fixed_provider_mode(monkeypatch):
    search = Mock()
    wiki = Mock()
    game = Mock()
    monkeypatch.setattr(base, "_searchapi_client", search)
    monkeypatch.setattr(base, "_wikidata_client", wiki)
    monkeypatch.setattr(base, "_igdb_query", game)
    slot = explore.parse_slot(slot_data("collect"), profile(), "collect", NOW)
    explore._adapter(slot)
    search.assert_called_once_with("collect", explore_root="IT_DIGITAL")
    game.assert_not_called()
    wiki.assert_not_called()


def test_direct_role_replay_rejected(monkeypatch):
    slot = explore.parse_slot(slot_data(), profile(), "write", NOW)
    monkeypatch.setattr(explore.sys, "platform", "linux")
    monkeypatch.setattr(explore.os, "getppid", lambda: 4567)
    with pytest.raises(SupplyBlocked, match="EXPLORE_LAUNCHER_MISMATCH"):
        explore._assert_launcher(slot)


def test_launcher_must_be_root(monkeypatch):
    slot = explore.parse_slot(slot_data(), profile(), "write", NOW)
    monkeypatch.setattr(explore.sys, "platform", "linux")
    monkeypatch.setattr(explore.os, "getppid", lambda: slot.launcher_pid)
    path = Mock()
    monkeypatch.setattr(explore, "Path", path)
    path.return_value.read_text.return_value = "Uid:\t101\t101\t101\t101\n"
    with pytest.raises(SupplyBlocked, match="EXPLORE_LAUNCHER_MISMATCH"):
        explore._assert_launcher(slot)
    path.return_value.read_text.return_value = "Uid:\t0\t0\t0\t0\n"
    explore._assert_launcher(slot)
