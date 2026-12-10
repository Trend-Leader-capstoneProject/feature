"""R20 predecessor retirement checks, never switches approvals or grants.

The administrator must archive the actual revoked Explore approval and obtain
independent WSL retirement evidence. A reference records that attestation; it
does not remotely inspect WSL. Run under scheduler.lock and control.lock.
"""

import json
import os
import subprocess
import sys
from dataclasses import asdict, dataclass
from datetime import datetime

from app.trend_collection.explore_followup_budget import (
    ISSUANCE_NAME,
    reservation_name,
    validate_issuance,
    validate_reservation,
)
from app.trend_collection.publication_policy import _digest
from app.trend_collection.searchapi_explore import GROUPS
from app.trend_collection.searchapi_explore_snapshot import field_batch_id
from app.trend_collection.supply_adapter import utc
from scripts import (
    auto_supply_control as legacy,
    explore_supply_control as explore,
    run_auto_supply as base,
)

TRANSITION_NAME = "r20-transition.json"
NEXT_APPROVAL_NAME = "r20-next-approval.json"
# Last user-reported R17-06 probe retry deadline. Later evidence may extend it.
SUPPLIER_COOLDOWN_FLOOR = 1796546186
UNIT = "trend-leader-auto-supply"


class TransitionBlocked(RuntimeError):
    """No execution or repair on an unconfirmed predecessor."""


@dataclass(frozen=True, slots=True)
class RetiredPredecessor:
    target: str
    journal_id: str
    ordinal: int
    reserved_requests: int
    unspent_requests: int
    not_before: int


def _time(value):
    return type(value) is int and 0 <= value < 10**12


def _ref(value):
    return (type(value) is str and 1 <= len(value.strip()) <= 500
            and value.strip().upper() not in {"PASS", "TRUE", "ALLOWED", "TODO"})


def _anchor(profile):
    return (profile.target, profile.journal_id, profile.journal_device,
            profile.journal_inode, profile.collector_uid, profile.writer_uid)


def validate_retirement(
    record, profile, previous, state, issuance, reservations, *, now: datetime,
):
    """Validate archived predecessor against actual current state records."""
    if type(record) is not dict or set(record) != {
        "version", "previous_approval", "legacy_state_ref", "explore_state_ref",
        "retired_at", "retirement_ref", "wsl_terminal_ref",
        "supplier_not_before", "budget_id",
    } or type(record["version"]) is not int or record["version"] != 1:
        raise TransitionBlocked("R20_RETIREMENT_INVALID")
    raw = record["previous_approval"]
    if type(raw) is not dict or raw.get("enabled") is not False:
        raise TransitionBlocked("R20_PREDECESSOR_NOT_REVOKED")
    if (type(profile) is not base.R20Profile
            or record["budget_id"] != profile.r20_budget_id
            or not _ref(record["retirement_ref"])):
        raise TransitionBlocked("R20_RETIREMENT_BINDING_MISMATCH")
    historical = base.parse_profile(
        {**raw, "enabled": True}, utc(raw["approved_at"]), explore=True,
    )
    if (type(historical) is not base.FollowupProfile
            or _anchor(historical) != _anchor(profile)
            or record["wsl_terminal_ref"] != historical.followup_budget.wsl_terminal_ref
            or not _ref(record["wsl_terminal_ref"])):
        raise TransitionBlocked("R20_PREDECESSOR_BINDING_MISMATCH")
    digest = _digest(asdict(historical))
    validate_issuance(issuance, historical, digest)
    state = explore.validate_state(state, historical)
    if (previous["pending"] or state["pending"]
            or record["legacy_state_ref"] != _digest(previous)
            or record["explore_state_ref"] != _digest(state)):
        raise TransitionBlocked("R20_PREDECESSOR_STATE_CHANGED_OR_PENDING")
    ordinal = state["ordinal"]
    # Only the issued Lightsail follow-up (slots 5 and 6) is retired here.
    if ordinal not in (5, 6) or type(reservations) is not dict:
        raise TransitionBlocked("R20_PREDECESSOR_ORDINAL_INVALID")
    if set(reservations) != set(range(5, ordinal + 1)):
        raise TransitionBlocked("R20_PREDECESSOR_RESERVATION_MISMATCH")
    for number, marker in reservations.items():
        validate_reservation(marker, historical, digest, number)
    retired, supplier = record["retired_at"], record["supplier_not_before"]
    if (now.utcoffset() is None or not _time(retired) or not _time(supplier)
            or supplier < SUPPLIER_COOLDOWN_FLOOR
            or retired < state["last_clock"]
            or retired > now.timestamp()
            or utc(profile.approved_at).timestamp() < retired):
        raise TransitionBlocked("R20_RETIREMENT_TIME_INVALID")
    floor = max(previous["not_before"], state["not_before"],
                historical.followup_budget.wsl_not_before, supplier, retired)
    if now.timestamp() < floor:
        raise TransitionBlocked("R20_PREDECESSOR_COOLDOWN")
    return RetiredPredecessor(
        profile.target, profile.journal_id, ordinal, (ordinal - 4) * 6,
        (6 - ordinal) * 6, floor,
    )


def _read(path):
    with base._root_file(path) as stream:
        return base._json(base._bounded(stream))


def _unit_properties(unit, keys):
    result = subprocess.run(
        ["/usr/bin/systemctl", "show", unit,
         *[f"--property={key}" for key in keys]],
        env={"PATH": "/usr/bin:/bin", "LANG": "C"},
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        check=True, timeout=10,
    )
    if len(result.stdout) > 4096:
        raise TransitionBlocked("R20_UNIT_STATE_INVALID")
    pairs = [line.split("=", 1) for line in result.stdout.decode().splitlines()]
    if any(len(pair) != 2 for pair in pairs):
        raise TransitionBlocked("R20_UNIT_STATE_INVALID")
    properties = dict(pairs)
    if len(pairs) != len(keys) or set(properties) != set(keys):
        raise TransitionBlocked("R20_UNIT_STATE_INVALID")
    return properties


def check_quiescent_units():
    timer = _unit_properties(UNIT + ".timer",
                             ("LoadState", "ActiveState", "UnitFileState"))
    service = _unit_properties(UNIT + ".service",
                               ("LoadState", "ActiveState", "MainPID", "ControlPID"))
    if (timer != {"LoadState": "loaded", "ActiveState": "inactive",
                  "UnitFileState": "disabled"}
            or service["LoadState"] != "loaded"
            or service["ActiveState"] not in {"inactive", "failed"}
            or service["MainPID"] != "0" or service["ControlPID"] != "0"):
        raise TransitionBlocked("R20_PREDECESSOR_UNIT_ACTIVE")


def check_transition(profile):
    """Local live checks only; no initialization, network, DB or state edits."""
    base._root_directory(base.CONTROL)
    record = _read(base.CONTROL / TRANSITION_NAME)
    previous = legacy.load_state(base.CONTROL / "scheduler-state.json", _read)
    state = _read(base.CONTROL / explore.STATE_NAME)
    if _read(base.CONTROL / explore.SLOT_NAME) != {"disabled": True}:
        raise TransitionBlocked("R20_PREDECESSOR_SLOT_ACTIVE")
    reservations = {
        ordinal: _read(base.CONTROL / reservation_name(ordinal))
        for ordinal in (5, 6)
        if os.path.lexists(base.CONTROL / reservation_name(ordinal))
    }
    retired = validate_retirement(
        record, profile, previous, state, _read(base.CONTROL / ISSUANCE_NAME),
        reservations, now=base.now_utc(),
    )
    check_quiescent_units()
    # No unresolved attempt or journal activity for an unspent Explore slot.
    # All records are read from the existing protected journal; no repair.
    future = [
        field_batch_id(root, number)
        for number in range(retired.ordinal + 1, 7)
        for group in GROUPS for root in group
    ]
    with base.OperationalJournal(profile)._locked() as conn:
        if conn.execute(
            "SELECT 1 FROM attempts WHERE state IN "
            "('STARTED','COMMIT_UNKNOWN') LIMIT 1"
        ).fetchone():
            raise TransitionBlocked("R20_PREDECESSOR_JOURNAL_UNRESOLVED")
        if future and conn.execute(
            "SELECT 1 FROM attempts WHERE batch_id IN ("
            + ",".join("?" for _ in future) + ") LIMIT 1", future,
        ).fetchone():
            raise TransitionBlocked("R20_PREDECESSOR_JOURNAL_COLLISION")
    return retired


def check_before_switch():
    """Compare the actual revoked profile before any approval replacement.

    The staged profile and retirement attestation are administrator-owned
    inputs. This check does not create them or authorize the switch.
    """
    record = _read(base.CONTROL / TRANSITION_NAME)
    active = _read(base.CONTROL / "approval.json")
    if (type(active) is not dict or active.get("enabled") is not False
            or type(record) is not dict or record.get("previous_approval") != active):
        raise TransitionBlocked("R20_REVOKED_APPROVAL_ARCHIVE_MISMATCH")
    staged = base.parse_profile(
        _read(base.CONTROL / NEXT_APPROVAL_NAME), base.now_utc(), r20=True,
    )
    if staged.r20_mode != "probe":
        raise TransitionBlocked("R20_INITIAL_MODE_INVALID")
    return check_transition(staged)


def main():
    """Read-only transition preflight; no activation/provision/run action."""
    try:
        if (sys.platform != "linux" or os.getuid() != 0 or os.geteuid() != 0
                or sys.argv[1:] != ["check"]):
            raise TransitionBlocked("R20_ADMIN_CHECK_REQUIRED")
        import fcntl

        base._root_directory(base.CONTROL)
        with base._root_file(base.CONTROL / "scheduler.lock") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            with explore._control_lock():
                retired = check_before_switch()
        print(json.dumps({
            "status": "PREDECESSOR_CHECKED_NO_REQUESTS",
            "ordinal": retired.ordinal,
            "reserved_requests": retired.reserved_requests,
            "unspent_requests": retired.unspent_requests,
            "not_before": retired.not_before,
            "activation_authorized": False,
        }))
        return 0
    except Exception:
        print('{"status":"HOLD","reason":"R20_TRANSITION_CHECK_FAILED"}')
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
