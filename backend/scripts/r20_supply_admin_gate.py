"""Protected, action-specific administrator evidence for R20.

Dashboard balance, rights, WSL and grant review references are attestations,
not live provider/remote host checks. The local backend manifest is checked
against actual protected files; its association with a Git revision is an
administrator review assertion, not a signed remote attestation.
"""

import os
import re
from dataclasses import asdict
from hashlib import sha256
from pathlib import Path

from app.trend_collection.r20_supply_budget import (
    MAX_CYCLES,
    REQUESTS_PER_CYCLE,
)
from app.trend_collection.searchapi_interest_candidate_v2 import _digest
from app.trend_collection.supply_adapter import utc
from scripts import (
    auto_supply_control as legacy,
    r20_supply_transition as transition,
    run_auto_supply as base,
)

AUTH_NAME = "r20-operation-approval.json"
MANIFEST_NAME = "r20-runtime-manifest.json"
DEMO_RESERVE = 12
MAX_RUNTIME_FILE = 16 * 1024 * 1024
HASH = re.compile(r"[a-f0-9]{64}\Z")
REVISION = re.compile(r"[a-f0-9]{40}\Z")
REQUIRED_FILES = frozenset({
    "scripts/r20_supply_control.py",
    "scripts/r20_supply_admin_gate.py",
    "scripts/r20_supply_issuance.py",
    "scripts/r20_supply_ipc.py",
    "scripts/r20_supply_transition.py",
    "scripts/r20_supply_roles.py",
    "scripts/run_r20_supply.py",
    "scripts/run_auto_supply.py",
    "app/trend_collection/r20_supply_budget.py",
    "app/trend_collection/r20_supply_cycle.py",
    "app/trend_collection/r20_supply_diagnostics.py",
})


class AdminBlocked(RuntimeError):
    """Missing or mismatched operation-specific evidence."""


def _ref(value):
    return (type(value) is str and 1 <= len(value.strip()) <= 500
            and value.strip().upper() not in {"PASS", "TRUE", "ALLOWED", "TODO"})


def _hash(value, pattern=HASH):
    return type(value) is str and pattern.fullmatch(value) is not None


def _count(value):
    return type(value) is int and 0 <= value < 10**12


def verify_runtime(manifest_ref):
    """Exact backend file inventory/content; no symlink or writable files.

    No cache exclusions: an unexpected file in the reviewed runtime blocks.
    The venv/dependencies and deployment provenance require separate review.
    """
    raw = transition._read(base.CONTROL / MANIFEST_NAME)
    if (type(raw) is not dict or set(raw) != {"version", "revision", "files"}
            or type(raw["version"]) is not int or raw["version"] != 1
            or not _hash(raw["revision"], REVISION)
            or type(raw["files"]) is not dict
            or not REQUIRED_FILES <= raw["files"].keys()
            or not all(_hash(value) for value in raw["files"].values())
            or _digest(raw) != manifest_ref):
        raise AdminBlocked("R20_RUNTIME_MANIFEST_INVALID")
    root = legacy.RUNTIME / "backend"
    base._root_directory(root)
    seen = set()

    def failed(error):
        raise error

    for directory, dirs, files in os.walk(root, onerror=failed):
        parent = Path(directory)
        base._root_directory(parent)
        for name in dirs:
            base._root_directory(parent / name)
        for name in files:
            path = parent / name
            key = path.relative_to(root).as_posix()
            if key not in raw["files"]:
                raise AdminBlocked("R20_RUNTIME_UNEXPECTED_FILE")
            with base._root_file(path) as stream:
                if os.fstat(stream.fileno()).st_size > MAX_RUNTIME_FILE:
                    raise AdminBlocked("R20_RUNTIME_FILE_TOO_LARGE")
                actual = sha256(stream.read(MAX_RUNTIME_FILE + 1)).hexdigest()
            if actual != raw["files"][key]:
                raise AdminBlocked("R20_RUNTIME_CONTENT_MISMATCH")
            seen.add(key)
    if seen != raw["files"].keys():
        raise AdminBlocked("R20_RUNTIME_FILE_MISSING")
    return raw["revision"]


def validate_authorization(raw, profile, retired, *, action, ordinal,
                           last_clock, now, wsl_ref):
    if (type(raw) is not dict or set(raw) != {
        "version", "action", "ordinal", "mode", "approval_ref",
        "reviewed_at", "valid_until", "approval_evidence_ref",
        "dashboard_ref", "credits_remaining", "rights_ref", "wsl_terminal_ref",
        "runtime_manifest_ref", "runtime_review_ref", "grant_review_ref",
    } or type(raw["version"]) is not int or raw["version"] != 1):
        raise AdminBlocked("R20_OPERATION_APPROVAL_INVALID")
    if (type(profile) is not base.R20Profile
            or action not in ("initialize", "run")
            or raw["action"] != action or type(raw["ordinal"]) is not int
            or raw["ordinal"] != ordinal
            or raw["mode"] != profile.r20_mode
            or raw["approval_ref"] != _digest(asdict(profile))
            or retired.target != profile.target
            or retired.journal_id != profile.journal_id
            or not _hash(raw["runtime_manifest_ref"])):
        raise AdminBlocked("R20_OPERATION_BINDING_MISMATCH")
    if (action == "initialize" and (ordinal != 0 or profile.r20_mode != "probe")
            or action == "run" and (
                not 1 <= ordinal <= MAX_CYCLES
                or (ordinal == 1) != (profile.r20_mode == "probe")
            )):
        raise AdminBlocked("R20_OPERATION_MODE_MISMATCH")
    profile.validate_time(now)
    reviewed, expires = utc(raw["reviewed_at"]), utc(raw["valid_until"])
    if (not utc(profile.approved_at) <= reviewed <= now < expires
            or reviewed.timestamp() < last_clock
            or expires > utc(profile.valid_until)
            or now.timestamp() < retired.not_before):
        raise AdminBlocked("R20_OPERATION_APPROVAL_OUTSIDE_VALIDITY")
    if (raw["rights_ref"] != profile.source(None).rights_ref
            or raw["wsl_terminal_ref"] != wsl_ref
            or not all(_ref(raw[key]) for key in (
                "approval_evidence_ref", "dashboard_ref", "rights_ref",
                "wsl_terminal_ref", "runtime_review_ref", "grant_review_ref",
            ))):
        raise AdminBlocked("R20_OPERATION_EVIDENCE_MISSING")
    # Preserve all unspent R20 reservations, unspent Explore and the separate
    # demonstration reserve. Dashboard balance is operator-supplied evidence.
    used = max(0, ordinal - 1) * REQUESTS_PER_CYCLE
    required = (MAX_CYCLES * REQUESTS_PER_CYCLE - used
                + retired.unspent_requests + DEMO_RESERVE)
    if not _count(raw["credits_remaining"]) or raw["credits_remaining"] < required:
        raise AdminBlocked("R20_CREDIT_RESERVE_INSUFFICIENT")
    return required


def check_authorization(profile, retired, *, action, ordinal, last_clock,
                        expected=None, runtime=True):
    raw = transition._read(base.CONTROL / AUTH_NAME)
    if expected is not None and raw != expected:
        raise AdminBlocked("R20_OPERATION_APPROVAL_CHANGED")
    record = transition._read(base.CONTROL / transition.TRANSITION_NAME)
    required = validate_authorization(
        raw, profile, retired, action=action, ordinal=ordinal,
        last_clock=last_clock, now=base.now_utc(),
        wsl_ref=record["wsl_terminal_ref"],
    )
    if runtime:
        verify_runtime(raw["runtime_manifest_ref"])
    return raw, required
