"""R20 protected role functions; no CLI or administrator grant issuer yet.

The future launcher must reserve a cycle durably before issuing a role slot,
serialize all suppliers, and start exactly one role-local process per slot.
This module never issues slots, creates approvals or changes GRANTs.
"""

import os
import sys
from contextlib import contextmanager
from dataclasses import asdict

from app.trend_collection import (
    r20_supply_diagnostics as diagnostics,
    searchapi_interest_batch_v2 as batch,
)
from app.trend_collection.godot_release_collector import RateLimited
from app.trend_collection.r20_supply_cycle import RateHold, apply_verified
from app.trend_collection.searchapi_interest_candidate_v2 import _digest, policy_ref
from app.trend_collection.searchapi_interest_snapshot_v2 import snapshot_from_candidate
from app.trend_collection.supply_adapter import SupplyBlocked, bind_snapshot, utc
from scripts import run_auto_supply as base

SLOT_NAME = "r20-role.json"
_role_entered = False


def _read_slot():
    with base._root_file(base.CONTROL / SLOT_NAME) as stream:
        return base._json(base._bounded(stream))


def validate_slot(raw, profile, role, now, *, launcher_pid, child_pid):
    """Pure schema and binding validation; caller verifies file/principal."""
    if type(profile) is not base.R20Profile or role not in ("collect", "write"):
        raise SupplyBlocked("R20_ROLE_INVALID")
    if type(raw) is not dict or set(raw) != {
        "ordinal", "role", "mode", "budget_id", "approval_ref", "preview_ref",
        "issued_at", "expires_at", "launcher_pid", "child_pid", "handled",
        "operation_ref",
    }:
        raise SupplyBlocked("R20_SLOT_INVALID")
    profile.validate_time(now)
    if (
        raw["role"] != role or raw["mode"] != profile.r20_mode
        or raw["budget_id"] != profile.r20_budget_id
        or raw["approval_ref"] != _digest(asdict(profile))
        or not batch._hash(raw["operation_ref"])
        or type(raw["ordinal"]) is not int or not 1 <= raw["ordinal"] <= 6
        or (raw["ordinal"] == 1) != (profile.r20_mode == "probe")
        or type(raw["launcher_pid"]) is not int
        or raw["launcher_pid"] <= 1 or raw["launcher_pid"] != launcher_pid
        or type(raw["child_pid"]) is not int or raw["child_pid"] <= 1
        or raw["child_pid"] != child_pid or child_pid == launcher_pid
    ):
        raise SupplyBlocked("R20_SLOT_BINDING_MISMATCH")
    issued, expires = utc(raw["issued_at"]), utc(raw["expires_at"])
    if (not utc(profile.approved_at) <= issued <= now < expires
            or expires > utc(profile.valid_until)
            or (expires - issued).total_seconds() > 900):
        raise SupplyBlocked("R20_SLOT_EXPIRED")
    handled = raw["handled"]
    if (type(handled) is not list or len(handled) > 25
            or not all(batch._hash(key) for key in handled)
            or len(set(handled)) != len(handled)
            or (profile.r20_mode == "probe" and handled)
            or (role == "collect" and raw["preview_ref"] is not None)
            or (role == "write" and (
                handled or not batch._hash(raw["preview_ref"])
            ))):
        raise SupplyBlocked("R20_SLOT_PAYLOAD_INVALID")
    return raw


def validate_operation_binding(raw, profile, slot, now):
    """Recheck the exact parent-validated operation, not new authority."""
    if type(raw) is not dict or _digest(raw) != slot["operation_ref"]:
        raise SupplyBlocked("R20_OPERATION_APPROVAL_CHANGED")
    if (raw.get("action") != "run"
            or type(raw.get("ordinal")) is not int
            or raw["ordinal"] != slot["ordinal"]
            or raw.get("mode") != profile.r20_mode
            or raw.get("approval_ref") != slot["approval_ref"]):
        raise SupplyBlocked("R20_OPERATION_BINDING_MISMATCH")
    reviewed = utc(raw["reviewed_at"])
    expires = utc(raw["valid_until"])
    if (not utc(profile.approved_at) <= reviewed <= utc(slot["issued_at"]) <= now
            < expires <= utc(profile.valid_until)
            or utc(slot["expires_at"]) > expires):
        raise SupplyBlocked("R20_OPERATION_APPROVAL_OUTSIDE_VALIDITY")


def role_accounts(profile):
    import pwd

    collector = pwd.getpwuid(profile.collector_uid)
    writer = pwd.getpwuid(profile.writer_uid)
    if (collector.pw_name != "trend-collector"
            or writer.pw_name != "trend-writer"
            or collector.pw_gid <= 0 or writer.pw_gid <= 0
            or collector.pw_gid == writer.pw_gid):
        raise SupplyBlocked("R20_ROLE_GROUP_MISMATCH")
    return {"collect": collector, "write": writer}


def _current(profile, role):
    if (sys.platform != "linux" or os.geteuid() == 0
            or os.getuid() != os.geteuid()):
        raise SupplyBlocked("PROTECTED_LINUX_PRINCIPAL_REQUIRED")
    base._root_directory(base.CONTROL)
    if base._read_r20_profile() != profile:
        raise SupplyBlocked("APPROVAL_CHANGED")
    uid = profile.collector_uid if role == "collect" else profile.writer_uid
    if os.geteuid() != uid:
        raise SupplyBlocked("EXECUTION_PRINCIPAL_MISMATCH")
    account = role_accounts(profile)[role]
    if (os.getgid() != account.pw_gid or os.getegid() != account.pw_gid
            or os.getgroups()):
        raise SupplyBlocked("R20_ROLE_GROUP_MISMATCH")
    parent = os.getppid()
    if parent <= 1 or os.stat(f"/proc/{parent}").st_uid != 0:
        raise SupplyBlocked("R20_LAUNCHER_MISMATCH")
    from scripts.r20_supply_admin_gate import AUTH_NAME

    now = base.now_utc()
    slot = validate_slot(_read_slot(), profile, role, now,
                         launcher_pid=parent, child_pid=os.getpid())
    with base._root_file(base.CONTROL / AUTH_NAME) as stream:
        operation = base._json(base._bounded(stream))
    validate_operation_binding(operation, profile, slot, base.now_utc())
    return slot


@contextmanager
def approved_role(role):
    """The existing control lock orders role execution and admin revocation."""
    global _role_entered
    if _role_entered:
        raise SupplyBlocked("R20_ROLE_ALREADY_ENTERED")
    if sys.platform != "linux":
        raise SupplyBlocked("PROTECTED_LINUX_PRINCIPAL_REQUIRED")
    import fcntl

    base._root_directory(base.CONTROL)
    with base._root_file(base.CONTROL / "control.lock") as stream:
        fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        profile = base._read_r20_profile()
        slot = _current(profile, role)
        _role_entered = True
        yield profile, slot


def _assert_slot(profile, role, slot):
    if _current(profile, role) != slot:
        raise SupplyBlocked("R20_SLOT_CHANGED")


def assert_write_current(profile, snapshot):
    """Invoked by the existing Writer before DML and immediately precommit."""
    slot = _current(profile, "write")
    if (profile.r20_mode != "supply"
            or slot["preview_ref"] != snapshot.preview_ref
            or snapshot.classification_policy_ref != policy_ref(
                base._interest_topics(),
            )):
        raise SupplyBlocked("R20_WRITE_NOT_APPROVED")


def collect_role():
    with approved_role("collect") as (profile, slot):
        topics = base._interest_topics()
        _assert_slot(profile, "collect", slot)
        try:
            result = batch.collect_batch(
                base._searchapi_client("collect", trending_only=True),
                topics, clock=base.now_utc, handled=frozenset(slot["handled"]),
            )
        except RateLimited as exc:
            _assert_slot(profile, "collect", slot)
            return RateHold(exc.retry_not_before)
        _assert_slot(profile, "collect", slot)
        return result


def write_role(preview, *, failure=None):
    with approved_role("write") as (profile, slot):
        if _digest(preview) != slot["preview_ref"]:
            raise SupplyBlocked("R20_PREVIEW_BINDING_MISMATCH")
        topics = base._interest_topics()
        _assert_slot(profile, "write", slot)
        try:
            verified = batch.verify_batch(
                base._searchapi_client("write", trending_only=True),
                preview, topics, clock=base.now_utc,
            )
        except RateLimited as exc:
            _assert_slot(profile, "write", slot)
            return RateHold(exc.retry_not_before)

        def check():
            _assert_slot(profile, "write", slot)
            if base._interest_topics() != topics:
                raise SupplyBlocked("R20_CATALOG_CHANGED")

        def write_one(item, preview_at, observed):
            snapshot = snapshot_from_candidate(
                item, preview_at, observed, preview_ref=slot["preview_ref"],
            )
            bound = bind_snapshot(
                snapshot, policy=base.VERSION, target=profile.target,
            )
            info = {}
            result = base._write(
                profile, bound, base.OperationalJournal(profile), diagnostic=info,
            )
            if result == "HOLD" and failure is not None:
                failure.update(diagnostics.writer_diagnostic(info))
            return result

        check()
        outcomes = apply_verified(
            verified, mode=profile.r20_mode, check_current=check,
            write_one=write_one, clock=base.now_utc, failure=failure,
        )
        return verified, outcomes
