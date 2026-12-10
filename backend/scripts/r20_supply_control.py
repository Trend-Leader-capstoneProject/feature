"""Administrator check, issue or launch exactly one approved R20 cycle.

Never switches approvals, changes grants, deploys runtime or enables timers.
"""

import json
import os
import subprocess
import sys
import time
from contextlib import contextmanager
from dataclasses import asdict
from datetime import timedelta
from pathlib import Path

from app.trend_collection import r20_supply_diagnostics as diagnostics
from app.trend_collection.r20_supply_budget import MAX_CYCLES
from app.trend_collection.r20_supply_cycle import RateHold, run_cycle
from app.trend_collection.searchapi_interest_candidate_v2 import _digest
from app.trend_collection.supply_adapter import utc
from scripts import (
    auto_supply_control as legacy,
    r20_supply_admin_gate as gate,
    r20_supply_ipc as ipc,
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


def _slot(profile, ordinal, role, child_pid, now, preview_ref, handled, *,
          authorization):
    expires = min(now + timedelta(minutes=15), utc(profile.valid_until),
                  utc(authorization["valid_until"]))
    if expires - now < timedelta(seconds=CHILD_TIMEOUT):
        raise RuntimeError("R20_OPERATION_APPROVAL_TOO_SHORT")
    raw = {
        "ordinal": ordinal, "role": role, "mode": profile.r20_mode,
        "budget_id": profile.r20_budget_id,
        "approval_ref": _digest(asdict(profile)), "preview_ref": preview_ref,
        "issued_at": now.isoformat(), "expires_at": expires.isoformat(),
        "launcher_pid": os.getpid(), "child_pid": child_pid,
        "handled": sorted(handled), "operation_ref": _digest(authorization),
    }
    roles.validate_slot(raw, profile, role, now,
                        launcher_pid=os.getpid(), child_pid=child_pid)
    roles.validate_operation_binding(authorization, profile, raw, now)
    return raw


def _decode(code, data, role, *, mode):
    if (code == 2 and type(data) is dict and set(data) == {"status", "failure"}
            and data["status"] == "HOLD"):
        failure = diagnostics.validate_diagnostic(data["failure"])
        if (failure.get("role") != role or failure["stage"] not in {
                "CHILD_INPUT", "CHILD_EXECUTION", "CHILD_OUTPUT",
        } or set(failure) != {"stage", "reason", "role"}):
            raise RuntimeError("CHILD_PROTOCOL_INVALID")
        raise diagnostics.Failure(failure)
    if code != 0 or type(data) is not dict:
        raise RuntimeError("R20_CHILD_OUTCOME_UNKNOWN")
    if (set(data) == {"status", "retry_not_before"}
            and data["status"] == "RATE_LIMITED"):
        deadline = data["retry_not_before"]
        if type(deadline) is not int or not 0 <= deadline < 10**12:
            raise RuntimeError("R20_RATE_DEADLINE_UNKNOWN")
        return RateHold(deadline), {"failure": {
            "stage": "ROLE_EXECUTION", "role": role,
            "reason": "SEARCHAPI_RATE_LIMITED",
        }}
    if (role == "collect" and set(data) == {"status", "preview", "report"}
            and data["status"] == "COLLECTED"
            and (data["preview"] is None or type(data["preview"]) is dict)
            and type(data["report"]) is dict
            and "failure" not in data["report"]):
        return data["preview"], ipc.validate_report(data["report"], mode)
    if (role == "write" and set(data) in (
            {"status", "outcomes", "report"},
            {"status", "outcomes", "report", "failure"},
        ) and data["status"] == "VERIFIED" and type(data["outcomes"]) is list
            and all(type(item) is list and len(item) == 2
                    for item in data["outcomes"])
            and type(data["report"]) is dict
            and "failure" not in data["report"]):
        outcomes = tuple(tuple(item) for item in data["outcomes"])
        report = dict(ipc.validate_report(data["report"], mode))
        hold = bool(outcomes and outcomes[-1][1] == "HOLD")
        if hold != ("failure" in data):
            raise RuntimeError("CHILD_PROTOCOL_INVALID")
        if hold:
            failure = diagnostics.validate_diagnostic(data["failure"])
            if failure["stage"] != "WRITER" or failure.get("role") != role:
                raise RuntimeError("CHILD_PROTOCOL_INVALID")
            report["failure"] = failure
        return outcomes, report
    raise RuntimeError("R20_CHILD_OUTCOME_UNKNOWN")


class RoleLauncher:
    """One live scheduler instance; never resume an earlier reservation."""

    def __init__(self, profile, ledger, authorization):
        self.profile = profile
        self.ledger = ledger
        self.authorization = authorization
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
        raw, ordinal, last_clock = self.authorization
        gate.check_authorization(
            self.profile, retired, action="run", ordinal=ordinal,
            last_clock=last_clock, expected=raw, runtime=False,
        )

    def record(self, event):
        with _lock("control.lock"):
            # Revocation can prevent new work, but cannot erase an observed
            # outcome. Persist finish even if approval expired meanwhile.
            if event["kind"] != "finish":
                self._check_locked()
            return self.ledger.record(event)

    def invoke(self, ordinal, mode, role, *, preview=None, handled=frozenset()):
        try:
            return self._invoke(ordinal, mode, role, preview=preview, handled=handled)
        except diagnostics.Failure:
            raise
        except Exception as exc:
            raise diagnostics.Failure(
                diagnostics.diagnostic(exc, "ROLE_LAUNCH", role),
            ) from None

    def _invoke(self, ordinal, mode, role, *, preview, handled):
        _require_admin()
        if (mode != self.profile.r20_mode or role not in ("collect", "write")
                or (ordinal, role) in self._issued
                or (role == "collect" and preview is not None)
                or (role == "write" and type(preview) is not dict)):
            raise RuntimeError("R20_ROLE_LAUNCH_BLOCKED")
        ref = _digest(preview) if role == "write" else None
        uid = (self.profile.collector_uid if role == "collect"
               else self.profile.writer_uid)
        account = roles.role_accounts(self.profile)[role]
        data = json.dumps({"mode": mode, "preview": preview},
                          ensure_ascii=False, allow_nan=False).encode()
        if len(data) > base.MAX_INPUT:
            raise RuntimeError("R20_CHILD_INPUT_INVALID")
        child = None
        stage = "ROLE_LAUNCH"
        try:
            with _lock("control.lock"):
                self._check_locked()
                # A protected deployment may have changed between roles.
                gate.verify_runtime(self.authorization[0]["runtime_manifest_ref"])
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
                             base.now_utc(), ref, handled,
                             authorization=self.authorization[0])
                legacy.atomic_json(base.CONTROL / roles.SLOT_NAME, slot, 0o644)
            stage = "ROLE_EXECUTION"
            output = ipc.exchange(child, data, limit=base.MAX_INPUT,
                                  timeout=CHILD_TIMEOUT)
            stage = "ROLE_PROTOCOL"
            result, report = _decode(child.returncode, base._json(output), role,
                                     mode=mode)
            self.reports[role] = report
            return result
        except diagnostics.Failure:
            raise
        except Exception as exc:
            raise diagnostics.Failure(
                diagnostics.diagnostic(exc, stage, role),
            ) from None
        finally:
            if child is not None:
                prior = sys.exc_info()[1]
                try:
                    try:
                        ipc.reap(child)
                    finally:
                        with _lock("control.lock"):
                            legacy.atomic_json(base.CONTROL / roles.SLOT_NAME,
                                               DISABLED, 0o644)
                except Exception:
                    details = {
                        "stage": "ROLE_CLEANUP", "role": role,
                        "reason": "CHILD_CLEANUP_FAILED",
                    }
                    if isinstance(prior, diagnostics.Failure):
                        details["prior_reason"] = prior.details["reason"]
                    raise diagnostics.Failure(details) from None


def _prepare_initialize_locked():
    issuance.assert_unissued()
    retired = transition.check_before_switch()
    profile = issuance._initial_profile(base.now_utc())
    raw, required = gate.check_authorization(
        profile, retired, action="initialize", ordinal=0, last_clock=0,
    )
    return profile, raw, required


def _prepare_run_locked():
    profile = base._read_r20_profile()
    retired = transition.check_transition(profile)
    _assert_disabled()
    ledger = issuance.open_issued(profile, retired)
    state = ledger.state()
    now = base.now_utc()
    ordinal = state.ordinal + 1
    reason = None
    if state.phase in {"RESERVED", "COLLECT", "WRITE"}:
        reason = "R20_RUN_PENDING"
    elif state.phase != "IDLE":
        reason = "R20_RUN_HOLD"
    elif ordinal > MAX_CYCLES:
        reason = "R20_BUDGET_EXHAUSTED"
    elif now.timestamp() < state.last_clock:
        reason = "R20_CLOCK_REVERSED"
    elif now.timestamp() < state.not_before:
        reason = "R20_COOLDOWN_ACTIVE"
    elif profile.r20_mode != state.next_mode:
        reason = "R20_RUN_MODE_MISMATCH"
    if reason is not None:
        raise diagnostics.Failure({"stage": "ADMIN_PREFLIGHT", "reason": reason},
                                  state=state)
    if utc(profile.valid_until) - now < timedelta(seconds=2 * CHILD_TIMEOUT):
        raise gate.AdminBlocked("R20_APPROVAL_TOO_SHORT")
    raw, required = gate.check_authorization(
        profile, retired, action="run", ordinal=ordinal,
        last_clock=state.last_clock,
    )
    if utc(raw["valid_until"]) - now < timedelta(seconds=2 * CHILD_TIMEOUT):
        raise gate.AdminBlocked("R20_OPERATION_APPROVAL_TOO_SHORT")
    return profile, ledger, (raw, ordinal, state.last_clock), required


def check():
    """Read-only readiness for the currently staged action, never authority."""
    _require_admin()
    with _lock("scheduler.lock"), _lock("control.lock"):
        raw = _read_record(base.CONTROL / gate.AUTH_NAME)
        action = raw.get("action") if type(raw) is dict else None
        if action == "initialize":
            _, _, required = _prepare_initialize_locked()
            ordinal = 0
        elif action == "run":
            _, _, authorization, required = _prepare_run_locked()
            ordinal = authorization[1]
        else:
            raise gate.AdminBlocked("R20_OPERATION_APPROVAL_INVALID")
    return {"status": "ELIGIBLE_NO_REQUESTS", "action": action,
            "ordinal": ordinal, "required_credits": required,
            "activation_authorized": False, "execution_performed": False}


def initialize_budget():
    """Issue under both locks without activating the staged approval."""
    _require_admin()
    with _lock("scheduler.lock"), _lock("control.lock"):
        _prepare_initialize_locked()
        ledger = issuance.issue_locked()
        slot = base.CONTROL / roles.SLOT_NAME
        if not os.path.lexists(slot):
            legacy.atomic_json(slot, DISABLED, 0o644)
        return ledger


def run_reserved_cycle():
    """Protected single-cycle bridge; never auto-initialize or activate."""
    _require_admin()
    with _lock("scheduler.lock"):
        with _lock("control.lock"):
            profile, ledger, authorization, _ = _prepare_run_locked()
        launcher = RoleLauncher(profile, ledger, authorization)
        try:
            result = run_cycle(
                ledger, mode=profile.r20_mode, approval_ref=_digest(asdict(profile)),
                clock=lambda: int(time.time()), check_current=launcher.check_current,
                invoke_collect=lambda n, m, h: launcher.invoke(
                    n, m, "collect", handled=h,
                ),
                invoke_write=lambda n, m, p: launcher.invoke(
                    n, m, "write", preview=p,
                ),
                record_event=launcher.record,
            )
        except Exception as exc:
            details = (exc.details if isinstance(exc, diagnostics.Failure)
                       else diagnostics.diagnostic(exc, "CYCLE"))
            state = None
            try:
                with _lock("control.lock"):
                    state = ledger.state()
            except Exception:
                pass  # Never assert a reservation state we could not read.
            raise diagnostics.Failure(details, state=state) from None
        return result, launcher.reports


def cycle_output(result, reports):
    output = {"status": result.status, **diagnostics.state_fields(result.state),
              "outcomes": result.outcomes, "reports": reports,
              "retry_authorized": False}
    if result.status == "RATE_LIMITED":
        output["retry_not_before"] = result.retry_not_before
    if result.status in {"HOLD", "RATE_LIMITED"}:
        for role in ("write", "collect"):
            report = reports.get(role)
            if type(report) is dict and "failure" in report:
                output.update(diagnostics.validate_diagnostic(report["failure"]))
                break
        else:
            output.update(stage="CYCLE", reason="R20_NO_VERIFIED_CANDIDATE")
    elif result.status == "EMPTY":
        output.update(stage="CYCLE", reason="R20_NO_ELIGIBLE_CANDIDATE")
    elif result.status == "NO_MATCH":
        output.update(stage="CYCLE", reason="R20_NO_VERIFIED_CANDIDATE")
    return output


def main():
    stage = "ADMIN_PREFLIGHT"
    try:
        _require_admin()
        root = legacy.RUNTIME / "backend"
        if (Path(__file__).resolve().parent.parent != root
                or Path.cwd() != root
                or Path(sys.executable) != legacy.RUNTIME / "venv/bin/python"
                or not (sys.flags.ignore_environment and sys.flags.no_user_site
                        and sys.flags.dont_write_bytecode)):
            raise gate.AdminBlocked("R20_ADMIN_RUNTIME_MISMATCH")
        if sys.argv[1:] == ["check"]:
            output, code = check(), 0
        elif sys.argv[1:] == ["initialize"]:
            stage = "ISSUANCE"
            ledger = initialize_budget()
            output, code = {
                "status": "ISSUED_NO_REQUESTS",
                "reserved_requests": ledger.state().reserved_requests,
                "activation_authorized": False, "execution_performed": False,
            }, 0
        elif sys.argv[1:] == ["run"]:
            result, reports = run_reserved_cycle()
            state = result.state
            output = cycle_output(result, reports)
            code = 0 if state.phase == "IDLE" else 2
            if result.status == "RATE_LIMITED":
                code = 2
        else:
            raise gate.AdminBlocked("R20_ADMIN_ACTION_INVALID")
        print(json.dumps(output, ensure_ascii=False, allow_nan=False))
        return code
    except Exception as exc:
        # No raw exception, preview, credentials or provider response.
        print(json.dumps(diagnostics.failure_output(exc, stage)))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
