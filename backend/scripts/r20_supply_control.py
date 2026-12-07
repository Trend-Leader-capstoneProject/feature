"""Administrator role-launch and issuance bridge; no activation CLI.

The transition gate and completed issue are required before role launch.
Neither this module nor the child grants DB permissions.
"""

import json
import os
import subprocess
import sys
import time
from contextlib import contextmanager
from dataclasses import asdict
from datetime import timedelta

from app.trend_collection.r20_supply_budget import BudgetLedger
from app.trend_collection.r20_supply_cycle import RateHold, run_cycle
from app.trend_collection.searchapi_interest_candidate_v2 import _digest
from app.trend_collection.supply_adapter import utc
from scripts import (
    auto_supply_control as legacy,
    r20_supply_issuance as issuance,
    r20_supply_roles as roles,
    r20_supply_transition as transition,
    run_auto_supply as base,
)

CHILD_TIMEOUT = 120
LEDGER_NAME = issuance.LEDGER_NAME
DISABLED = {"disabled": True}


@contextmanager
def _lock(name):
    import fcntl

    with base._root_file(base.CONTROL / name) as stream:
        fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def _read_record(path):
    with base._root_file(path) as stream:
        return base._json(base._bounded(stream))


def _assert_disabled():
    if _read_record(base.CONTROL / roles.SLOT_NAME) != DISABLED:
        raise RuntimeError("R20_ACTIVE_ROLE_SLOT")


def _require_admin():
    if sys.platform != "linux" or os.getuid() != 0 or os.geteuid() != 0:
        raise RuntimeError("ADMIN_LINUX_ROOT_REQUIRED")
    base._root_directory(base.CONTROL)
    base._root_directory(legacy.RUNTIME / "backend")


def _slot(profile, ordinal, role, child_pid, now, preview_ref, handled):
    expires = min(now + timedelta(minutes=15), utc(profile.valid_until))
    if expires - now < timedelta(seconds=CHILD_TIMEOUT):
        raise RuntimeError("R20_APPROVAL_TOO_SHORT")
    raw = {
        "ordinal": ordinal, "role": role, "mode": profile.r20_mode,
        "budget_id": profile.r20_budget_id,
        "approval_ref": _digest(asdict(profile)), "preview_ref": preview_ref,
        "issued_at": now.isoformat(), "expires_at": expires.isoformat(),
        "launcher_pid": os.getpid(), "child_pid": child_pid,
        "handled": sorted(handled),
    }
    return roles.validate_slot(raw, profile, role, now,
                               launcher_pid=os.getpid(), child_pid=child_pid)


def _decode(code, data, role):
    if code != 0 or type(data) is not dict:
        raise RuntimeError("R20_CHILD_OUTCOME_UNKNOWN")
    if (set(data) == {"status", "retry_not_before"}
            and data["status"] == "RATE_LIMITED"):
        deadline = data["retry_not_before"]
        if type(deadline) is not int or not 0 <= deadline < 10**12:
            raise RuntimeError("R20_RATE_DEADLINE_UNKNOWN")
        return RateHold(deadline), None
    if (role == "collect" and set(data) == {"status", "preview", "report"}
            and data["status"] == "COLLECTED"
            and (data["preview"] is None or type(data["preview"]) is dict)
            and type(data["report"]) is dict):
        return data["preview"], data["report"]
    if (role == "write" and set(data) == {"status", "outcomes", "report"}
            and data["status"] == "VERIFIED" and type(data["outcomes"]) is list
            and all(type(item) is list and len(item) == 2
                    for item in data["outcomes"])
            and type(data["report"]) is dict):
        return tuple(tuple(item) for item in data["outcomes"]), data["report"]
    raise RuntimeError("R20_CHILD_OUTCOME_UNKNOWN")


class RoleLauncher:
    """One live scheduler instance; never resume an earlier reservation."""

    def __init__(self, profile, ledger):
        self.profile = profile
        self.ledger = ledger
        self._issued = set()
        self.reports = {}

    def check_current(self):
        _require_admin()
        with _lock("control.lock"):
            self._check_locked()

    def _check_locked(self):
        if base._read_r20_profile() != self.profile:
            raise RuntimeError("R20_APPROVAL_CHANGED")
        anchor = self.ledger.anchor
        if (anchor.target != self.profile.target
                or anchor.journal_id != self.profile.journal_id
                or anchor.budget_id != self.profile.r20_budget_id
                or self.ledger.path != base.CONTROL / LEDGER_NAME):
            raise RuntimeError("R20_LEDGER_BINDING_MISMATCH")
        _assert_disabled()
        retired = transition.check_transition(self.profile)
        if anchor.not_before < retired.not_before:
            raise RuntimeError("R20_LEDGER_COOLDOWN_MISMATCH")
        issuance.verify_issued(self.profile, self.ledger, retired)

    def invoke(self, ordinal, mode, role, *, preview=None, handled=frozenset()):
        import pwd

        _require_admin()
        if (mode != self.profile.r20_mode or role not in ("collect", "write")
                or (ordinal, role) in self._issued
                or (role == "collect" and preview is not None)
                or (role == "write" and type(preview) is not dict)):
            raise RuntimeError("R20_ROLE_LAUNCH_BLOCKED")
        ref = _digest(preview) if role == "write" else None
        uid = (self.profile.collector_uid if role == "collect"
               else self.profile.writer_uid)
        account = pwd.getpwuid(uid)
        expected = "trend-collector" if role == "collect" else "trend-writer"
        if account.pw_name != expected:
            raise RuntimeError("EXECUTION_PRINCIPAL_MISMATCH")
        data = json.dumps({"mode": mode, "preview": preview},
                          ensure_ascii=False, allow_nan=False).encode()
        if len(data) > base.MAX_INPUT:
            raise RuntimeError("R20_CHILD_INPUT_INVALID")
        child = None
        try:
            with _lock("control.lock"):
                self._check_locked()
                self.ledger.claim_role_launch(
                    ordinal=ordinal, role=role,
                    approval_ref=_digest(asdict(self.profile)), preview_ref=ref,
                    handled=handled,
                )
                self._issued.add((ordinal, role))
                # Child waits for complete stdin; issue slot only after obtaining
                # the actual PID, while the shared control lock is held.
                child = subprocess.Popen(
                    [str(legacy.RUNTIME / "venv/bin/python"), "-E", "-s", "-B",
                     "-m", "scripts.run_r20_supply", role],
                    cwd=legacy.RUNTIME / "backend",
                    user=uid, group=account.pw_gid, extra_groups=[],
                    env={"PATH": "/usr/bin:/bin", "HOME": "/nonexistent",
                         "LANG": "C.UTF-8"},
                    stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                )
                slot = _slot(self.profile, ordinal, role, child.pid,
                             base.now_utc(), ref, handled)
                legacy.atomic_json(base.CONTROL / roles.SLOT_NAME, slot, 0o644)
            output, _ = child.communicate(input=data, timeout=CHILD_TIMEOUT)
            if len(output) > base.MAX_INPUT:
                raise RuntimeError("R20_CHILD_OUTPUT_INVALID")
            result, report = _decode(child.returncode, base._json(output), role)
            self.reports[role] = report
            return result
        finally:
            if child is not None:
                try:
                    if child.poll() is None:
                        child.kill()
                    child.communicate()
                finally:
                    with _lock("control.lock"):
                        legacy.atomic_json(base.CONTROL / roles.SLOT_NAME,
                                           DISABLED, 0o644)


def initialize_budget():
    """Issue under both locks without activating the staged approval."""
    _require_admin()
    with _lock("scheduler.lock"), _lock("control.lock"):
        return issuance.issue_locked()


def run_reserved_cycle(ledger: BudgetLedger):
    """Protected bridge; completed issue required, no auto-initialization.

    Operator CLI and actual environment verification are still required.
    Do not call this function as a manual entrypoint.
    """
    _require_admin()
    with _lock("scheduler.lock"):
        with _lock("control.lock"):
            profile = base._read_r20_profile()
        launcher = RoleLauncher(profile, ledger)
        result = run_cycle(
            ledger, mode=profile.r20_mode, approval_ref=_digest(asdict(profile)),
            clock=lambda: int(time.time()), check_current=launcher.check_current,
            invoke_collect=lambda n, m, h: launcher.invoke(
                n, m, "collect", handled=h,
            ),
            invoke_write=lambda n, m, p: launcher.invoke(
                n, m, "write", preview=p,
            ),
        )
        return result, launcher.reports
