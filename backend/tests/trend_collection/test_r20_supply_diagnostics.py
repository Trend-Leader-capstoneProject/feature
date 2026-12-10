"""R20 error boundaries: bounded codes, no secret text or retry authority."""

import json
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.trend_collection import r20_supply_diagnostics as diag
from app.trend_collection.r20_supply_budget import BudgetState
from app.trend_collection.r20_supply_cycle import CycleResult
from app.trend_collection.searchapi_client import SearchApiClientError
from scripts import (
    r20_supply_admin_gate as gate,
    r20_supply_control as control,
    run_auto_supply as base,
    run_r20_supply as child,
)
from scripts.ap3_writer_isolation import IsolationError


def empty_report(*, probe=False):
    summary = {
        "raw_total": 0, "duplicate_groups": 0, "selected_count": 0,
        "pending_evidence_total": 0, "pending_proposed_total": 0,
        "outcomes": {}, "keyword_statuses": {},
        "scope_reasons": {}, "direct_reasons": {}, "direct_methods": {},
        "assessed_by_hint": {}, "multi_tag_total": 0,
        "eligible_by_root": dict.fromkeys(control.ipc.ROOT_ORDER, 0),
    }
    report = {"k1": summary, "k2": summary}
    if probe:
        report["pending_evidence"] = []
    return report


@pytest.mark.parametrize("exc,expected", [
    (gate.AdminBlocked("R20_CREDIT_RESERVE_INSUFFICIENT"),
     "R20_CREDIT_RESERVE_INSUFFICIENT"),
    (SearchApiClientError("SEARCHAPI_HTTP_403"), "SEARCHAPI_HTTP_403"),
    (SearchApiClientError("SEARCHAPI_NETWORK_ERROR"), "SEARCHAPI_NETWORK_ERROR"),
    (SearchApiClientError("SEARCHAPI_HTTP_999"), "UNKNOWN_FAILURE"),
    (RuntimeError("SEARCHAPI_HTTP_403"), "UNKNOWN_FAILURE"),
    (RuntimeError("SECRET_TOKEN_123"), "UNKNOWN_FAILURE"),
    (RuntimeError("password=secret"), "UNKNOWN_FAILURE"),
    (RuntimeError("R20_CREDIT_RESERVE_INSUFFICIENT", "secret"), "UNKNOWN_FAILURE"),
    (FileNotFoundError("secret file path"), "CONTROL_FILE_MISSING"),
    (PermissionError("secret credential path"), "CONTROL_PERMISSION_DENIED"),
    (BlockingIOError("secret lock path"), "CONTROL_LOCK_BUSY"),
    (subprocess.TimeoutExpired("secret command", 120), "CHILD_TIMEOUT"),
])
def test_exception_reason_is_bounded(exc, expected):
    output = diag.failure_output(exc, "ADMIN_PREFLIGHT")
    assert output["reason"] == expected
    assert output["reservation_state"] == "UNVERIFIED"
    assert "reserved_requests" not in output
    assert output["retry_authorized"] is False
    assert "secret" not in json.dumps(output).lower()


@pytest.mark.parametrize("raw", [
    {"stage": "WRITER", "reason": "SECRET_TOKEN_123", "role": "write"},
    {"stage": "SECRET_STAGE", "reason": "UNKNOWN_FAILURE"},
    {"stage": "WRITER", "reason": "UNKNOWN_FAILURE", "role": "admin"},
    {"stage": "WRITER", "reason": "UNKNOWN_FAILURE", "raw": "secret"},
    {"stage": "WRITER", "reason": "UNKNOWN_FAILURE", "role": "write",
     "db_error_code": True},
    {"stage": "WRITER", "reason": "UNKNOWN_FAILURE", "role": "write",
     "db_error_code": 65536},
    {"stage": "WRITER", "reason": "UNKNOWN_FAILURE", "role": "collect",
     "db_error_code": 2003},
    {"stage": "WRITER", "reason": "UNKNOWN_FAILURE", "role": "write",
     "journal_state": "secret"},
])
def test_invalid_diagnostic_is_rejected(raw):
    with pytest.raises(ValueError, match="CHILD_PROTOCOL_INVALID"):
        diag.validate_diagnostic(raw)


def test_child_failure_survives_real_cli_serialization(monkeypatch, capsys):
    monkeypatch.setattr(child.sys, "argv", ["child", "collect"])
    monkeypatch.setattr(child.sys, "stdin", SimpleNamespace(buffer=None))
    monkeypatch.setattr(child.base, "_bounded", lambda _: b"{}")

    def fail(*args):
        raise SearchApiClientError("SEARCHAPI_HTTP_401")

    monkeypatch.setattr(child, "dispatch", fail)
    assert child.main() == 2
    data = json.loads(capsys.readouterr().out)
    with pytest.raises(diag.Failure) as exc:
        control._decode(2, data, "collect", mode="probe")
    assert exc.value.details == {
        "stage": "CHILD_EXECUTION", "role": "collect",
        "reason": "SEARCHAPI_HTTP_401",
    }


def test_child_role_mismatch_rejected():
    data = {"status": "HOLD", "failure": {
        "stage": "CHILD_EXECUTION", "role": "write",
        "reason": "SEARCHAPI_HTTP_403",
    }}
    with pytest.raises(RuntimeError, match="CHILD_PROTOCOL_INVALID"):
        control._decode(2, data, "collect", mode="probe")


def test_writer_failure_preserves_partial_result_and_confirmed_journal():
    keys = ("a" * 64, "b" * 64)
    failure = {"stage": "WRITER", "role": "write",
               "reason": "WRITER_PARENT_INSERT_FAILED", "db_error_code": 1062,
               "journal_state": "ROLLED_BACK"}
    outcomes, report = control._decode(0, {
        "status": "VERIFIED", "outcomes": [
            [keys[0], "COMMITTED"], [keys[1], "HOLD"],
        ], "report": empty_report(), "failure": failure,
    }, "write", mode="supply")
    state = BudgetState(2, "HOLD", 100, 21700, True, handled=(keys[0],))
    result = CycleResult(state, "HOLD", outcomes)
    output = control.cycle_output(result, {"write": report})
    assert output["reason"] == "WRITER_PARENT_INSERT_FAILED"
    assert output["db_error_code"] == 1062
    assert output["journal_state"] == "ROLLED_BACK"
    assert output["outcomes"][0] == (keys[0], "COMMITTED")
    assert output["reserved_requests"] == 4
    assert output["reservation_pending"] is False
    assert output["retry_authorized"] is False


@pytest.mark.parametrize("outcome,with_failure", [
    ("HOLD", False), ("COMMITTED", True),
])
def test_failure_presence_must_match_outcome(outcome, with_failure):
    data = {"status": "VERIFIED", "outcomes": [["a" * 64, outcome]],
            "report": empty_report()}
    if with_failure:
        data["failure"] = {"stage": "WRITER", "role": "write",
                           "reason": "WRITER_RESULT_UNKNOWN"}
    with pytest.raises(RuntimeError, match="CHILD_PROTOCOL_INVALID"):
        control._decode(0, data, "write", mode="supply")


def test_rate_deadline_distinct_from_cycle_cooldown():
    rate, report = control._decode(0, {
        "status": "RATE_LIMITED", "retry_not_before": 300,
    }, "collect", mode="probe")
    state = BudgetState(1, "HOLD", 100, 21700, False)
    output = control.cycle_output(
        CycleResult(state, "RATE_LIMITED", retry_not_before=rate.retry_not_before),
        {"collect": report},
    )
    assert output["reason"] == "SEARCHAPI_RATE_LIMITED"
    assert output["role"] == "collect"
    assert output["retry_not_before"] == 300 and output["not_before"] == 21700
    assert output["retry_authorized"] is False


@pytest.mark.parametrize("stage", ["SESSION", "SESSION_RECHECK"])
@pytest.mark.parametrize("cause", sorted(diag.SESSION_CAUSES))
def test_session_cause_survives_writer_ipc(stage, cause):
    info = {}
    base._record_writer_failure(info, stage, IsolationError(cause), r20=True)
    failure = diag.writer_diagnostic(info)
    outcomes, report = control._decode(0, {
        "status": "VERIFIED", "outcomes": [["a" * 64, "HOLD"]],
        "report": empty_report(), "failure": failure,
    }, "write", mode="supply")
    assert outcomes == (("a" * 64, "HOLD"),)
    assert report["failure"] == {
        "stage": "WRITER", "role": "write",
        "reason": f"WRITER_{stage}_FAILED", "session_cause": cause,
    }


@pytest.mark.parametrize("cause,stage,r20", [
    ("GRANT_PROFILE_MISMATCH", "SESSION", False),
    ("GRANT_PROFILE_MISMATCH", "COMMIT", True),
    ("secret credential", "SESSION", True),
])
def test_session_cause_does_not_expand_legacy_or_leak(cause, stage, r20):
    info = {}
    base._record_writer_failure(info, stage, IsolationError(cause), r20=r20)
    assert info == {"reason": f"WRITER_{stage}_FAILED"}


@pytest.mark.parametrize("override", [
    {"session_cause": "secret"},
    {"session_cause": ["GRANT_PROFILE_MISMATCH"]},
    {"role": "collect"},
    {"stage": "CHILD_EXECUTION"},
    {"reason": "WRITER_COMMIT_FAILED"},
])
def test_session_cause_requires_writer_session_failure(override):
    raw = {"stage": "WRITER", "role": "write",
           "reason": "WRITER_SESSION_FAILED",
           "session_cause": "GRANT_PROFILE_MISMATCH"}
    with pytest.raises(ValueError, match="CHILD_PROTOCOL_INVALID"):
        diag.validate_diagnostic({**raw, **override})


@pytest.mark.parametrize("stage", ["SNAPSHOT_RECHECK", "PRECOMMIT_CHECK"])
@pytest.mark.parametrize("cause", sorted(diag.APPROVAL_CAUSES))
def test_approval_cause_survives_writer_ipc(stage, cause):
    info = {}
    base._record_writer_failure(info, stage, base.SupplyBlocked(cause), r20=True)
    info["journal_state"] = "ROLLED_BACK"
    failure = diag.writer_diagnostic(info)
    outcomes, report = control._decode(0, {
        "status": "VERIFIED", "outcomes": [["a" * 64, "HOLD"]],
        "report": empty_report(), "failure": failure,
    }, "write", mode="supply")
    assert outcomes == (("a" * 64, "HOLD"),)
    assert report["failure"] == {
        "stage": "WRITER", "role": "write",
        "reason": f"WRITER_{stage}_FAILED", "approval_cause": cause,
        "journal_state": "ROLLED_BACK",
    }


@pytest.mark.parametrize("override", [
    {"approval_cause": "secret"},
    {"approval_cause": ["R20_SLOT_EXPIRED"]},
    {"role": "collect"},
    {"stage": "CHILD_EXECUTION"},
    {"reason": "WRITER_COMMIT_FAILED"},
])
def test_approval_cause_requires_writer_recheck_failure(override):
    raw = {"stage": "WRITER", "role": "write",
           "reason": "WRITER_PRECOMMIT_CHECK_FAILED",
           "approval_cause": "R20_SLOT_EXPIRED"}
    with pytest.raises(ValueError, match="CHILD_PROTOCOL_INVALID"):
        diag.validate_diagnostic({**raw, **override})


@pytest.mark.parametrize("cause,stage,r20", [
    ("R20_SLOT_EXPIRED", "PRECOMMIT_CHECK", False),
    ("R20_SLOT_EXPIRED", "COMMIT", True),
    ("secret credential", "PRECOMMIT_CHECK", True),
])
def test_approval_cause_does_not_expand_legacy_or_leak(cause, stage, r20):
    info = {}
    base._record_writer_failure(info, stage, base.SupplyBlocked(cause), r20=r20)
    assert info == {"reason": f"WRITER_{stage}_FAILED"}


@pytest.mark.parametrize("override", [
    {"prior_reason": "secret"},
    {"prior_reason": ["CHILD_TIMEOUT"]},
    {"stage": "ROLE_EXECUTION"},
    {"reason": "UNKNOWN_FAILURE"},
    {"role": "admin"},
])
def test_prior_reason_only_allowed_for_cleanup(override):
    raw = {"stage": "ROLE_CLEANUP", "role": "collect",
           "reason": "CHILD_CLEANUP_FAILED", "prior_reason": "CHILD_TIMEOUT"}
    with pytest.raises(ValueError, match="CHILD_PROTOCOL_INVALID"):
        diag.validate_diagnostic({**raw, **override})


def test_admin_cli_preserves_safe_preflight_reason(monkeypatch, capsys):
    root = Path(control.__file__).resolve().parent.parent
    monkeypatch.chdir(root)
    monkeypatch.setattr(control.legacy, "RUNTIME", root.parent)
    monkeypatch.setattr(control.sys, "executable", str(root.parent / "venv/bin/python"))
    monkeypatch.setattr(control.sys, "flags", SimpleNamespace(
        ignore_environment=True, no_user_site=True, dont_write_bytecode=True,
    ))
    monkeypatch.setattr(control.sys, "argv", ["control", "check"])
    monkeypatch.setattr(control, "_require_admin", lambda: None)

    def fail():
        raise gate.AdminBlocked("R20_CREDIT_RESERVE_INSUFFICIENT")

    monkeypatch.setattr(control, "check", fail)
    assert control.main() == 2
    output = json.loads(capsys.readouterr().out)
    assert output == {
        "status": "HOLD", "stage": "ADMIN_PREFLIGHT",
        "reason": "R20_CREDIT_RESERVE_INSUFFICIENT",
        "reservation_state": "UNVERIFIED", "retry_authorized": False,
    }
