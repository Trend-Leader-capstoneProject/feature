"""R20 diagnostics: static codes, never arbitrary exception text.

Diagnostics convey observations, not permission to retry or a commit verdict.
Keep this allowlist reviewed when introducing new error codes.
"""

import json
import subprocess

from app.trend_collection.searchapi_client import SearchApiClientError

REASONS = frozenset({
    "ADMIN_LINUX_ROOT_REQUIRED",
    "APPROVAL_CHANGED",
    "APPROVAL_EVIDENCE_MISSING",
    "APPROVAL_OUTSIDE_VALIDITY",
    "APPROVAL_SCHEMA_MISMATCH",
    "APPROVAL_VERSION_MISMATCH",
    "BATCH_DUPLICATE_OR_ORDER",
    "BATCH_POLICY_MISMATCH",
    "CHILD_CLEANUP_FAILED",
    "CHILD_LAUNCH_FAILED",
    "CHILD_PROTOCOL_INVALID",
    "CHILD_TIMEOUT",
    "CLOCK_REVERSED",
    "CONTROL_FILE_MISSING",
    "CONTROL_IO_FAILED",
    "CONTROL_LOCK_BUSY",
    "CONTROL_PERMISSION_DENIED",
    "DUPLICATE_JSON_KEY",
    "EXECUTION_PRINCIPAL_INVALID",
    "EXECUTION_PRINCIPAL_MISMATCH",
    "EXPLORE_FOLLOWUP_ISSUANCE_MISMATCH",
    "EXPLORE_FOLLOWUP_RESERVATION_MISMATCH",
    "INCOMPLETE_WRITER_OUTCOMES",
    "INPUT_SIZE_INVALID",
    "INTEREST_CATALOG_INVALID",
    "INTEREST_CATALOG_UNAVAILABLE",
    "INVALID_BATCH_FIELDS",
    "INVALID_BATCH_SIZE",
    "INVALID_CANDIDATE_FIELDS",
    "INVALID_CANDIDATE_IDENTITY",
    "INVALID_CANDIDATE_TIME",
    "INVALID_CLOCK",
    "INVALID_COLLECTOR_IDENTITY",
    "INVALID_COLLECTOR_PREVIEW",
    "INVALID_HANDLED_KEYS",
    "INVALID_JSON",
    "INVALID_PREVIEW_TIME",
    "INVALID_TIME",
    "INVALID_TREND_RESPONSE",
    "INVALID_VERIFIED_BATCH",
    "INVALID_WRITER_OUTCOMES",
    "JOURNAL_ANCHOR_INVALID",
    "JOURNAL_BATCH_ALREADY_ATTEMPTED",
    "JOURNAL_CLAIM_INVALID",
    "JOURNAL_CONFIG_INVALID",
    "JOURNAL_FINALIZATION_MISMATCH",
    "JOURNAL_INTEGRITY_OR_IDENTITY_MISMATCH",
    "JOURNAL_MODE_UNEXPECTED",
    "JOURNAL_RECORD_MISMATCH",
    "JOURNAL_TERMINAL_STATE_INVALID",
    "JOURNAL_UNAVAILABLE",
    "JOURNAL_UNAVAILABLE_OR_LOCKED",
    "JOURNAL_UNRESOLVED_ATTEMPT",
    "OPERATIONAL_JOURNAL_ANCHOR_MISMATCH",
    "OPERATION_DISABLED",
    "PREVIEW_EXPIRED",
    "PROTECTED_LINUX_PRINCIPAL_REQUIRED",
    "PUBLIC_GRANTS_PRESENT",
    "R20_ACTIVE_ROLE_SLOT",
    "R20_ADMIN_ACTION_INVALID",
    "R20_ADMIN_CHECK_REQUIRED",
    "R20_ADMIN_RUNTIME_MISMATCH",
    "R20_ALREADY_ISSUED",
    "R20_ALREADY_ISSUED_OR_ACTIVE",
    "R20_ANCHOR_INVALID",
    "R20_ANCHOR_MISMATCH",
    "R20_APPROVAL_CHANGED",
    "R20_APPROVAL_INVALID",
    "R20_APPROVAL_TOO_SHORT",
    "R20_BUDGET_EXHAUSTED",
    "R20_CANDIDATE_INVALID",
    "R20_CATALOG_CHANGED",
    "R20_CHILD_INPUT_INVALID",
    "R20_CHILD_MODE_MISMATCH",
    "R20_CHILD_OUTCOME_UNKNOWN",
    "R20_CHILD_OUTPUT_INVALID",
    "R20_CLOCK_REVERSED",
    "R20_COOLDOWN_ACTIVE",
    "R20_CREDIT_RESERVE_INSUFFICIENT",
    "R20_EVENT_INVALID",
    "R20_EXCLUSIVE_SCOPE_REQUIRED",
    "R20_INITIAL_MODE_INVALID",
    "R20_ISSUANCE_BINDING_MISMATCH",
    "R20_ISSUANCE_CLOCK_REVERSED",
    "R20_ISSUANCE_INVALID",
    "R20_ISSUANCE_PATH_MISMATCH",
    "R20_ISSUANCE_PROBE_MISMATCH",
    "R20_ISSUANCE_SEAL_MISMATCH",
    "R20_LAUNCHER_MISMATCH",
    "R20_LEDGER_BINDING_MISMATCH",
    "R20_LEDGER_COOLDOWN_MISMATCH",
    "R20_MARKER_INVALID",
    "R20_MARKER_PERSIST_FAILED",
    "R20_MARKER_SEQUENCE_INVALID",
    "R20_NO_ELIGIBLE_CANDIDATE",
    "R20_NO_VERIFIED_CANDIDATE",
    "R20_OPERATION_APPROVAL_CHANGED",
    "R20_OPERATION_APPROVAL_INVALID",
    "R20_OPERATION_APPROVAL_OUTSIDE_VALIDITY",
    "R20_OPERATION_APPROVAL_TOO_SHORT",
    "R20_OPERATION_BINDING_MISMATCH",
    "R20_OPERATION_EVIDENCE_MISSING",
    "R20_OPERATION_MODE_MISMATCH",
    "R20_OUTCOME_INVALID",
    "R20_PENDING_MISMATCH",
    "R20_PENDING_RESTART_BLOCKED",
    "R20_PREDECESSOR_BINDING_MISMATCH",
    "R20_PREDECESSOR_COOLDOWN",
    "R20_PREDECESSOR_JOURNAL_COLLISION",
    "R20_PREDECESSOR_JOURNAL_UNRESOLVED",
    "R20_PREDECESSOR_NOT_REVOKED",
    "R20_PREDECESSOR_ORDINAL_INVALID",
    "R20_PREDECESSOR_RESERVATION_MISMATCH",
    "R20_PREDECESSOR_SLOT_ACTIVE",
    "R20_PREDECESSOR_STATE_CHANGED_OR_PENDING",
    "R20_PREDECESSOR_UNIT_ACTIVE",
    "R20_PREVIEW_BINDING_MISMATCH",
    "R20_PROBE_NOT_COMPLETE",
    "R20_RATE_DEADLINE_UNKNOWN",
    "R20_RESERVATION_BLOCKED",
    "R20_RETIREMENT_BINDING_MISMATCH",
    "R20_RETIREMENT_INVALID",
    "R20_RETIREMENT_TIME_INVALID",
    "R20_REVOKED_APPROVAL_ARCHIVE_MISMATCH",
    "R20_ROLE_ALREADY_CLAIMED",
    "R20_ROLE_ALREADY_ENTERED",
    "R20_ROLE_CLAIM_MISMATCH",
    "R20_ROLE_GROUP_MISMATCH",
    "R20_ROLE_INVALID",
    "R20_ROLE_LAUNCH_ALREADY_CONSUMED",
    "R20_ROLE_LAUNCH_BLOCKED",
    "R20_RUNTIME_CONTENT_MISMATCH",
    "R20_RUNTIME_FILE_MISSING",
    "R20_RUNTIME_FILE_TOO_LARGE",
    "R20_RUNTIME_MANIFEST_INVALID",
    "R20_RUNTIME_UNEXPECTED_FILE",
    "R20_RUN_HOLD",
    "R20_RUN_MODE_MISMATCH",
    "R20_RUN_PENDING",
    "R20_SCOPE_NOT_APPROVED",
    "R20_SLOT_BINDING_MISMATCH",
    "R20_SLOT_CHANGED",
    "R20_SLOT_EXPIRED",
    "R20_SLOT_INVALID",
    "R20_SLOT_PAYLOAD_INVALID",
    "R20_SNAPSHOT_EXPIRED",
    "R20_SNAPSHOT_INVALID",
    "R20_UNIT_STATE_INVALID",
    "R20_UNPROTECTED_DIRECTORY",
    "R20_UNPROTECTED_MARKER",
    "R20_WRITE_NOT_APPROVED",
    "SEARCHAPI_CREDENTIALS_INVALID",
    "SEARCHAPI_CREDENTIALS_UNAVAILABLE",
    "SEARCHAPI_CREDENTIAL_SCOPE_INVALID",
    "SEARCHAPI_ENGINE_NOT_ALLOWED",
    "SEARCHAPI_EXECUTION_ROLE_INVALID",
    "SEARCHAPI_INVALID_JSON",
    "SEARCHAPI_KEY_INVALID",
    "SEARCHAPI_NETWORK_ERROR",
    "SEARCHAPI_RATE_LIMITED",
    "SEARCHAPI_REDIRECT_BLOCKED",
    "SEARCHAPI_REQUEST_BUDGET",
    "SEARCHAPI_REQUEST_POLICY_INVALID",
    "SEARCHAPI_RESPONSE_TOO_LARGE",
    "SEARCHAPI_UNCONFIRMED_RESPONSE",
    "SEARCHAPI_UNEXPECTED_STATUS",
    "SNAPSHOT_TARGET_MISMATCH",
    "SOURCE_IDENTITY_COLLISION",
    "SOURCE_SCOPE_NOT_APPROVED",
    "SOURCE_URL_CHANGED",
    "TARGET_NOT_APPROVED",
    "TITLE_COLLISION",
    "TRANSACTION_NOT_ACTIVE",
    "TRIAL_PUBLICATION_BLOCKED",
    "UNKNOWN_FAILURE",
    "UNPROTECTED_CONTROL_DIRECTORY",
    "UNPROTECTED_CONTROL_FILE",
    "V2_ROW_LIMIT",
    "V2_ROW_OUTCOME_INVALID",
    "WRITER_CATEGORY_LOCK_FAILED",
    "WRITER_CLOCK_REVERSED",
    "WRITER_COMMIT_FAILED",
    "WRITER_CONNECTION_CLOSE_FAILED",
    "WRITER_DB_CONNECT_FAILED",
    "WRITER_DUPLICATE_CHECK_FAILED",
    "WRITER_DUPLICATE_ROLLBACK_FAILED",
    "WRITER_JOURNAL_CLAIM_FAILED",
    "WRITER_PARENT_INSERT_FAILED",
    "WRITER_PRECOMMIT_CHECK_FAILED",
    "WRITER_RELATED_INSERT_FAILED",
    "WRITER_RESULT_UNKNOWN",
    "WRITER_ROLLBACK_FAILED",
    "WRITER_SECRET_INVALID",
    "WRITER_SECRET_SCOPE_INVALID",
    "WRITER_SESSION_FAILED",
    "WRITER_SESSION_MISMATCH",
    "WRITER_SESSION_RECHECK_FAILED",
    "WRITER_SNAPSHOT_RECHECK_FAILED",
    "WRITER_STORAGE_MISMATCH",
    "WRITER_TRANSACTION_FAILED",
    "WRONG_TREND_SCOPE",
})
STAGES = frozenset({
    "ADMIN_PREFLIGHT", "ISSUANCE", "CYCLE", "ROLE_LAUNCH",
    "ROLE_EXECUTION", "ROLE_PROTOCOL", "ROLE_CLEANUP",
    "CHILD_INPUT", "CHILD_EXECUTION", "CHILD_OUTPUT", "WRITER",
})
SESSION_CAUSES = frozenset({
    "GRANT_PROFILE_MISMATCH", "GRANT_FORMAT_UNRECOGNIZED", "GRANT_DUPLICATE",
    "GRANT_SCOPE_OR_FORMAT_UNRECOGNIZED", "WRITER_SESSION_MISMATCH",
    "PUBLIC_GRANTS_PRESENT", "WRITER_STORAGE_MISMATCH",
})
CATEGORY_CAUSES = frozenset({
    "CATEGORY_MISSING", "CATEGORY_AMBIGUOUS", "CATEGORY_INACTIVE",
    "CATEGORY_STRUCTURE_MISMATCH",
})
APPROVAL_CAUSES = frozenset({
    "APPROVAL_CHANGED", "APPROVAL_OUTSIDE_VALIDITY", "OPERATION_DISABLED",
    "R20_OPERATION_APPROVAL_CHANGED", "R20_OPERATION_BINDING_MISMATCH",
    "R20_OPERATION_APPROVAL_OUTSIDE_VALIDITY", "R20_SLOT_EXPIRED",
    "R20_SLOT_INVALID", "R20_SLOT_BINDING_MISMATCH", "R20_SLOT_PAYLOAD_INVALID",
    "R20_WRITE_NOT_APPROVED", "R20_SCOPE_NOT_APPROVED", "R20_SNAPSHOT_INVALID",
    "R20_SNAPSHOT_EXPIRED", "R20_ROLE_GROUP_MISMATCH", "R20_LAUNCHER_MISMATCH",
    "EXECUTION_PRINCIPAL_MISMATCH", "PROTECTED_LINUX_PRINCIPAL_REQUIRED",
})
JOURNAL_STATES = frozenset({
    "NOT_CLAIMED", "ROLLED_BACK", "COMMITTED", "COMMIT_UNKNOWN",
})


def valid_reason(value):
    if type(value) is not str:
        return False
    if value in REASONS:
        return True
    prefix = "SEARCHAPI_HTTP_"
    suffix = value.removeprefix(prefix)
    return (value.startswith(prefix) and len(suffix) == 3
            and suffix.isascii() and suffix.isdigit()
            and 400 <= int(suffix) <= 599)


def exception_reason(exc):
    if isinstance(exc, subprocess.TimeoutExpired):
        return "CHILD_TIMEOUT"
    if isinstance(exc, BlockingIOError):
        return "CONTROL_LOCK_BUSY"
    if isinstance(exc, FileNotFoundError):
        return "CONTROL_FILE_MISSING"
    if isinstance(exc, PermissionError):
        return "CONTROL_PERMISSION_DENIED"
    if isinstance(exc, OSError):
        return "CONTROL_IO_FAILED"
    if isinstance(exc, (json.JSONDecodeError, UnicodeError)):
        return "INVALID_JSON"
    args = exc.args
    if len(args) == 1 and type(args[0]) is str:
        code = args[0]
        if code in REASONS:
            return code
        if isinstance(exc, SearchApiClientError) and valid_reason(code):
            return code
    return "UNKNOWN_FAILURE"


def validate_diagnostic(raw):
    """Strict internal IPC contract; never copy unknown fields."""
    if (type(raw) is not dict or not {"stage", "reason"} <= raw.keys()
            or not raw.keys() <= {
                "stage", "reason", "role", "db_error_code", "journal_state",
                "session_cause", "category_cause", "approval_cause", "prior_reason",
            }
            or type(raw["stage"]) is not str or raw["stage"] not in STAGES
            or not valid_reason(raw["reason"])):
        raise ValueError("CHILD_PROTOCOL_INVALID")
    if "role" in raw and raw["role"] not in ("collect", "write"):
        raise ValueError("CHILD_PROTOCOL_INVALID")
    if "prior_reason" in raw and (
        raw["stage"] != "ROLE_CLEANUP" or raw["reason"] != "CHILD_CLEANUP_FAILED"
        or raw.get("role") not in ("collect", "write")
        or not valid_reason(raw["prior_reason"])
    ):
        raise ValueError("CHILD_PROTOCOL_INVALID")
    if "db_error_code" in raw and (
        type(raw["db_error_code"]) is not int
        or not 1 <= raw["db_error_code"] <= 65535
        or raw["stage"] != "WRITER" or raw.get("role") != "write"
    ):
        raise ValueError("CHILD_PROTOCOL_INVALID")
    if "session_cause" in raw and (
        type(raw["session_cause"]) is not str
        or raw["session_cause"] not in SESSION_CAUSES
        or raw["stage"] != "WRITER" or raw.get("role") != "write"
        or raw["reason"] not in {"WRITER_SESSION_FAILED",
                                 "WRITER_SESSION_RECHECK_FAILED"}
    ):
        raise ValueError("CHILD_PROTOCOL_INVALID")
    if "category_cause" in raw and (
        type(raw["category_cause"]) is not str
        or raw["category_cause"] not in CATEGORY_CAUSES
        or raw["stage"] != "WRITER" or raw.get("role") != "write"
        or raw["reason"] != "WRITER_CATEGORY_LOCK_FAILED"
        or "journal_state" in raw
    ):
        raise ValueError("CHILD_PROTOCOL_INVALID")
    if "approval_cause" in raw and (
        type(raw["approval_cause"]) is not str
        or raw["approval_cause"] not in APPROVAL_CAUSES
        or raw["stage"] != "WRITER" or raw.get("role") != "write"
        or raw["reason"] not in {"WRITER_SNAPSHOT_RECHECK_FAILED",
                                 "WRITER_PRECOMMIT_CHECK_FAILED"}
    ):
        raise ValueError("CHILD_PROTOCOL_INVALID")
    if "journal_state" in raw and (
        type(raw["journal_state"]) is not str
        or raw["journal_state"] not in JOURNAL_STATES
        or raw["stage"] != "WRITER" or raw.get("role") != "write"
    ):
        raise ValueError("CHILD_PROTOCOL_INVALID")
    return dict(raw)


def diagnostic(exc, stage, role=None):
    raw = {"stage": stage, "reason": exception_reason(exc)}
    if role in ("collect", "write"):
        raw["role"] = role
    return validate_diagnostic(raw)


def writer_diagnostic(raw):
    result = {"stage": "WRITER", "role": "write",
              "reason": raw.get("reason", "WRITER_RESULT_UNKNOWN")}
    for key in ("db_error_code", "journal_state", "session_cause", "category_cause",
                "approval_cause"):
        if key in raw:
            result[key] = raw[key]
    return validate_diagnostic(result)


class Failure(RuntimeError):
    """A sanitized observation with optional verified reservation state."""

    def __init__(self, details, *, state=None):
        self.details = validate_diagnostic(details)
        self.state = state
        super().__init__(self.details["reason"])


def state_fields(state):
    if state is None:
        return {"reservation_state": "UNVERIFIED"}
    return {
        "reservation_state": "OBSERVED",
        "ordinal": state.ordinal,
        "phase": state.phase,
        "reserved_requests": state.reserved_requests,
        "reservation_pending": state.phase in {"RESERVED", "COLLECT", "WRITE"},
        "not_before": state.not_before,
    }


def failure_output(exc, stage):
    details = exc.details if isinstance(exc, Failure) else diagnostic(exc, stage)
    state = exc.state if isinstance(exc, Failure) else None
    return {"status": "HOLD", **details, **state_fields(state),
            "retry_authorized": False}
