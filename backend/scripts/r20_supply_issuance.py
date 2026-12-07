"""One-time R20 issuance under the shared scheduler and control locks.

Issuance is not activation: no approval replacement, provider call, DB
write or GRANT change. A partial issue is deliberately nonrecoverable
through this path. Host-admin rollback of all records is out of scope.
"""

import os
from dataclasses import asdict

from app.trend_collection.r20_supply_budget import BudgetAnchor, BudgetLedger
from app.trend_collection.searchapi_interest_candidate_v2 import _digest
from app.trend_collection.supply_adapter import utc
from scripts import (
    explore_supply_control as explore,
    r20_supply_roles as roles,
    r20_supply_transition as transition,
    run_auto_supply as base,
)

LEDGER_NAME = "r20-budget"
ISSUANCE_NAME = "r20-budget-issued.json"
SEAL_NAME = "r20-budget-sealed.json"


class IssuanceBlocked(RuntimeError):
    """Missing, inconsistent or already consumed issuance authority."""


def _binding(profile):
    return (
        profile.r20_budget_id, profile.target, profile.journal_id,
        profile.journal_device, profile.journal_inode,
        profile.collector_uid, profile.writer_uid,
    )


def _initial_profile(issued_at):
    return base.parse_profile(
        transition._read(base.CONTROL / transition.NEXT_APPROVAL_NAME),
        issued_at, r20=True,
    )


def _anchor(profile, retired, issued_at):
    if (profile.r20_mode != "probe" or retired.target != profile.target
            or retired.journal_id != profile.journal_id
            or issued_at.timestamp() < retired.not_before):
        raise IssuanceBlocked("R20_ISSUANCE_BINDING_MISMATCH")
    return BudgetAnchor(
        profile.r20_budget_id, profile.target, profile.journal_id,
        max(retired.not_before, int(issued_at.timestamp())),
    )


def _record(profile, retired, issued_at):
    return {
        "version": 1,
        "anchor": asdict(_anchor(profile, retired, issued_at)),
        "initial_approval_ref": _digest(asdict(profile)),
        "transition_ref": _digest(
            transition._read(base.CONTROL / transition.TRANSITION_NAME),
        ),
        "retired": asdict(retired),
        "issued_at": issued_at.isoformat(),
        "max_cycles": 6,
        "requests_per_cycle": 2,
    }


def _seal(ledger, record):
    directory = ledger.path.lstat()
    anchor = (ledger.path / "00.json").lstat()
    return {
        "version": 1,
        "issuance_ref": _digest(record),
        "directory": [directory.st_dev, directory.st_ino],
        "anchor_file": [anchor.st_dev, anchor.st_ino, anchor.st_ctime_ns],
    }


def assert_unissued():
    marker = base.CONTROL / ISSUANCE_NAME
    seal = base.CONTROL / SEAL_NAME
    path = base.CONTROL / LEDGER_NAME
    slot = base.CONTROL / roles.SLOT_NAME
    if (any(os.path.lexists(item) for item in (marker, seal, path))
            or (os.path.lexists(slot)
                and transition._read(slot) != {"disabled": True})):
        raise IssuanceBlocked("R20_ALREADY_ISSUED_OR_ACTIVE")


def issue_locked():
    """Internal admin action; caller holds both protected locks.

    Existing active approval must still be the revoked predecessor. Keep
    the staged probe approval and transition record for future validation.
    """
    assert_unissued()
    marker = base.CONTROL / ISSUANCE_NAME
    seal = base.CONTROL / SEAL_NAME
    path = base.CONTROL / LEDGER_NAME
    retired = transition.check_before_switch()
    now = base.now_utc()
    initial = _initial_profile(now)
    record = _record(initial, retired, now)
    ledger = BudgetLedger(path, _anchor(initial, retired, now))

    # Persist intent before creating anything that could reserve requests.
    # Never remove either artifact or retry a partially completed issue.
    explore._write_issuance_once(marker, record)
    path.mkdir(mode=0o700)
    ledger.initialize()
    ledger.state()
    explore._write_issuance_once(seal, _seal(ledger, record))
    return ledger


def open_issued(profile, retired):
    """Reopen only the sealed ledger; never create or repair it."""
    record = transition._read(base.CONTROL / ISSUANCE_NAME)
    if type(record) is not dict or type(record.get("anchor")) is not dict:
        raise IssuanceBlocked("R20_ISSUANCE_INVALID")
    ledger = BudgetLedger(base.CONTROL / LEDGER_NAME,
                          BudgetAnchor(**record["anchor"]))
    verify_issued(profile, ledger, retired)
    return ledger


def verify_issued(profile, ledger, retired):
    """Require the same completed issue before every reservation/role."""
    if ledger.path != base.CONTROL / LEDGER_NAME:
        raise IssuanceBlocked("R20_ISSUANCE_PATH_MISMATCH")
    record = transition._read(base.CONTROL / ISSUANCE_NAME)
    if type(record) is not dict or type(record.get("issued_at")) is not str:
        raise IssuanceBlocked("R20_ISSUANCE_INVALID")
    issued_at = utc(record["issued_at"])
    now = base.now_utc()
    if issued_at > now:
        raise IssuanceBlocked("R20_ISSUANCE_CLOCK_REVERSED")
    initial = _initial_profile(issued_at)
    expected = _record(initial, retired, issued_at)
    if (_digest(record) != _digest(expected)
            or _binding(profile) != _binding(initial)
            or ledger.anchor != _anchor(initial, retired, issued_at)
            or (profile.r20_mode == "probe" and profile != initial)):
        raise IssuanceBlocked("R20_ISSUANCE_BINDING_MISMATCH")

    state = ledger.state()
    if _digest(transition._read(base.CONTROL / SEAL_NAME)) != _digest(
        _seal(ledger, expected),
    ):
        raise IssuanceBlocked("R20_ISSUANCE_SEAL_MISMATCH")
    if (state.ordinal and ledger.probe_approval_ref()
            != expected["initial_approval_ref"]):
        raise IssuanceBlocked("R20_ISSUANCE_PROBE_MISMATCH")
    if profile.r20_mode == "supply" and not state.probe_complete:
        raise IssuanceBlocked("R20_PROBE_NOT_COMPLETE")
