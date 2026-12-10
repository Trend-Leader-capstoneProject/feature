"""R20 role and real Writer binding, with synthetic HTTP and no DB access."""

from contextlib import contextmanager
from dataclasses import asdict, replace
from datetime import datetime, timedelta, timezone

import pytest

from app.trend_collection.freshness_policy import validate_snapshot_freshness
from app.trend_collection.searchapi_interest_batch_v2 import collect_batch, verify_batch
from app.trend_collection.searchapi_interest_candidate_v2 import _digest
from app.trend_collection.searchapi_interest_review_v2 import SCOPE
from app.trend_collection.searchapi_interest_snapshot_v2 import (
    R20InterestSnapshot,
    snapshot_from_candidate,
)
from app.trend_collection.supply_adapter import SupplyBlocked
from scripts import r20_supply_roles as roles, run_auto_supply as base

NOW = datetime(2026, 12, 6, 12, tzinfo=timezone.utc)


def approval(mode="supply"):
    return {
        "enabled": True, "profile_id": base.PROFILE,
        "policy_version": base.VERSION,
        "sources": [{"source_id": base.INTEREST_SOURCE_ID, "scope": SCOPE,
                     "rights": base.RIGHTS, "rights_ref": "isolated rights ref"}],
        "environment": "lightsail", "collector_uid": 1001, "writer_uid": 1002,
        "port": 3309, "database": "trend_leader_exhibition",
        "current_user": "trend_auto_writer@localhost",
        "journal_id": "a" * 32, "journal_device": 1, "journal_inode": 2,
        "approved_at": (NOW - timedelta(hours=1)).isoformat(),
        "valid_until": (NOW + timedelta(hours=1)).isoformat(),
        "approved_by": "synthetic administrator", "g5_ref": "isolated g5",
        "g6_ref": "isolated g6", "r20_budget_id": "b" * 64, "r20_mode": mode,
    }


def profile(mode="supply"):
    return base.parse_profile(approval(mode), NOW, r20=True)


def slot(approved, preview=None, role="write"):
    return {
        "ordinal": 1 if approved.r20_mode == "probe" else 2,
        "role": role, "mode": approved.r20_mode,
        "budget_id": approved.r20_budget_id,
        "approval_ref": _digest(asdict(approved)), "operation_ref": "e" * 64,
        "preview_ref": _digest(preview) if role == "write" else None,
        "issued_at": NOW.isoformat(),
        "expires_at": (NOW + timedelta(minutes=15)).isoformat(),
        "launcher_pid": 123, "child_pid": 124, "handled": [],
    }


class Client:
    def __init__(self):
        self.calls = 0

    def trending_now(self):
        self.calls += 1
        return {
            "search_parameters": {"engine": "google_trends_trending_now",
                                  "geo": "KR", "time": "past_24_hours"},
            "trends": [{"query": "RTX 5090 그래픽카드", "categories": ["technology"],
                        "is_active": True, "start_date": NOW.isoformat()}],
        }


def preview():
    return collect_batch(Client(), {}, clock=lambda: NOW).preview


def snapshot():
    data = preview()
    verified = verify_batch(Client(), data, {}, clock=lambda: NOW)
    return snapshot_from_candidate(
        verified.verified[0], verified.observed_at_utc, verified.verified_at_utc,
        preview_ref=_digest(data),
    )


def test_explicit_profile_only():
    assert type(profile()) is base.R20Profile
    for kwargs in ({}, {"explore": True}, {"explore": True, "r20": True}):
        with pytest.raises(SupplyBlocked):
            base.parse_profile(approval(), NOW, **kwargs)
    assert profile("probe").r20_mode == "probe"


@pytest.mark.parametrize("change", [
    {"r20_mode": "both"}, {"r20_budget_id": "bad"}, {"environment": "local"},
    {"valid_until": "2027-01-01T00:00:00+00:00"},
])
def test_invalid_profile(change):
    with pytest.raises(SupplyBlocked):
        base.parse_profile({**approval(), **change}, NOW, r20=True)


def test_snapshot_uses_existing_identity_and_both_clocks():
    item = snapshot()
    assert type(item) is R20InterestSnapshot
    assert item.external_id.startswith("searchapi-interest:")
    assert item.parent_code == "IT_DIGITAL"
    assert item.observed_at_utc == item.preview_observed_at_utc == NOW.isoformat()
    validate_snapshot_freshness(profile(), item, NOW + timedelta(minutes=10))
    with pytest.raises(SupplyBlocked, match="R20_SNAPSHOT_EXPIRED"):
        validate_snapshot_freshness(
            profile(), item, NOW + timedelta(minutes=10, seconds=1),
        )
    with pytest.raises(SupplyBlocked, match="R20_SCOPE_NOT_APPROVED"):
        validate_snapshot_freshness(profile("probe"), item, NOW)


@pytest.mark.parametrize("change", [
    {"child_name": "인공지능"}, {"summary": "unverified"}, {"external_id": "bad"},
    {"thumbnail_url": "https://example.invalid"}, {"preview_ref": "c" * 64},
    {"started_at_utc": "2026-12-05T10:00:00+00:00"},
])
def test_snapshot_tampering(change):
    with pytest.raises(SupplyBlocked):
        validate_snapshot_freshness(profile(), replace(snapshot(), **change), NOW)


@pytest.mark.parametrize("change", [
    {"ordinal": 1}, {"mode": "probe"}, {"role": "collect"},
    {"budget_id": "d" * 64}, {"approval_ref": "d" * 64},
    {"operation_ref": "invalid"},
    {"preview_ref": "bad"}, {"launcher_pid": 456}, {"child_pid": 456},
    {"expires_at": NOW.isoformat()}, {"handled": ["d" * 64]},
])
def test_slot_binding(change):
    approved = profile()
    raw = slot(approved, preview())
    assert roles.validate_slot(raw, approved, "write", NOW,
                               launcher_pid=123, child_pid=124) == raw
    with pytest.raises(SupplyBlocked):
        roles.validate_slot({**raw, **change}, approved, "write", NOW,
                            launcher_pid=123, child_pid=124)


@pytest.mark.parametrize("mode", ["probe", "supply"])
@pytest.mark.parametrize("writer_status", ["COMMITTED", "HOLD"])
def test_real_role_binding_to_existing_writer(monkeypatch, mode, writer_status):
    approved, data = profile(mode), preview()
    raw = slot(approved, data)

    @contextmanager
    def protected(role):
        assert role == "write"
        yield approved, raw

    client = Client()
    calls = []
    monkeypatch.setattr(roles, "approved_role", protected)
    monkeypatch.setattr(roles, "_current", lambda *args: raw)
    monkeypatch.setattr(base, "_interest_topics", lambda: {})
    monkeypatch.setattr(base, "now_utc", lambda: NOW)

    def make_client(role, **kwargs):
        assert role == "write" and kwargs == {"trending_only": True}
        return client

    def write(approved_profile, item, journal, *, diagnostic):
        assert approved_profile == approved
        assert item.target == approved.target and item.policy_version == base.VERSION
        assert type(item) is R20InterestSnapshot
        base._assert_current(approved_profile, item)
        calls.append(item)
        if writer_status == "HOLD":
            diagnostic.update(reason="WRITER_DB_CONNECT_FAILED", db_error_code=2003)
        return writer_status

    monkeypatch.setattr(base, "_searchapi_client", make_client)
    monkeypatch.setattr(base, "OperationalJournal", lambda p: object())
    monkeypatch.setattr(base, "_write", write)
    failure = {}
    verified, outcomes = roles.write_role(data, failure=failure)
    assert len(verified.verified) == 1 and client.calls == 1
    assert len(calls) == int(mode == "supply")
    assert outcomes[0][1] == (writer_status if mode == "supply" else "VERIFIED_REVIEW")
    if mode == "supply" and writer_status == "HOLD":
        assert failure == {"stage": "WRITER", "role": "write",
                           "reason": "WRITER_DB_CONNECT_FAILED", "db_error_code": 2003}
    else:
        assert failure == {}


def test_wrong_preview_blocked_before_client(monkeypatch):
    approved = profile()
    raw = slot(approved, preview())

    @contextmanager
    def protected(role):
        yield approved, raw

    monkeypatch.setattr(roles, "approved_role", protected)
    monkeypatch.setattr(base, "_searchapi_client",
                        lambda *a, **k: pytest.fail("no HTTP client"))
    with pytest.raises(SupplyBlocked, match="R20_PREVIEW_BINDING_MISMATCH"):
        roles.write_role({"wrong": "preview"})


def test_existing_writer_rejects_ordinary_snapshot_for_r20_profile():
    with pytest.raises(SupplyBlocked, match="R20_SCOPE_NOT_APPROVED"):
        base._assert_current(profile(), object())


def test_later_probe_slot_is_bound_to_probe_profile():
    approved = profile("probe")
    raw = {**slot(approved, preview()), "ordinal": 2}
    assert roles.validate_slot(raw, approved, "write", NOW,
                               launcher_pid=123, child_pid=124) == raw
    with pytest.raises(SupplyBlocked):
        roles.validate_slot({**raw, "mode": "supply"}, approved, "write", NOW,
                            launcher_pid=123, child_pid=124)
