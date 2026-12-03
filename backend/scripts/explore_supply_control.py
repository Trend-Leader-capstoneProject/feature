"""Root-only Explore scheduler; no automatic activation or state replacement."""

import argparse
import json
import os
import subprocess
import sys
import time
from contextlib import contextmanager
from dataclasses import asdict
from datetime import UTC, datetime, timedelta

from app.trend_collection.explore_followup_budget import (
    ISSUANCE_NAME,
    bounds,
    followup,
    issuance,
    reservation,
    reservation_name,
    slot_allowed,
    validate_issuance,
    validate_reservation,
)
from app.trend_collection.publication_policy import _digest
from app.trend_collection.searchapi_explore import (
    GROUPS,
    SEARCHAPI_CYCLE_RESERVATION,
)
from app.trend_collection.searchapi_explore_diagnostics import validate_diagnostics
from app.trend_collection.searchapi_explore_snapshot import field_batch_id
from app.trend_collection.supply_adapter import utc
from scripts import auto_supply_control as legacy, run_auto_supply as base

INTERVAL = 12 * 3600
RATE_BACKOFF = 6 * 3600
CHILD_TIMEOUT = 270
STATE_NAME = "explore-scheduler-state.json"
SLOT_NAME = "explore-slot.json"
TERMINAL = frozenset({"COMMITTED", "EMPTY", "COLLECT_HOLD", "ROLLED_BACK", "RATE"})


def initial_state(profile, previous, now):
    """Explicit admin provisioning only; preserve legacy cooldown and HOLD."""
    if followup(profile) is not None:
        raise RuntimeError("EXPLORE_FOLLOWUP_INITIALIZE_REQUIRED")
    if previous["pending"]:
        raise RuntimeError("LEGACY_INVESTIGATION_REQUIRED")
    return {
        "version": 1, "journal_id": profile.journal_id, "target": profile.target,
        "ordinal": 0, "next_group": 0, "pending": False,
        "not_before": max(now, previous["not_before"]), "last_clock": now,
        "rate_failures": 0, "outcomes": [],
    }


def followup_state(profile, previous, now):
    grant = followup(profile)
    if grant is None or previous["pending"]:
        raise RuntimeError("EXPLORE_FOLLOWUP_INITIALIZE_BLOCKED")
    return {
        "version": 2, "journal_id": profile.journal_id, "target": profile.target,
        "budget_id": grant.budget_id, "approval_digest": _digest(asdict(profile)),
        "ordinal": grant.start_ordinal, "next_group": 0, "pending": False,
        "not_before": max(now, previous["not_before"], grant.wsl_not_before),
        "last_clock": now, "rate_failures": 0, "outcomes": [],
    }


def validate_state(raw, profile):
    grant = followup(profile)
    lower, upper = bounds(profile)
    keys = {
        "version", "journal_id", "target", "ordinal", "next_group", "pending",
        "not_before", "last_clock", "rate_failures", "outcomes",
    }
    if grant is not None:
        keys |= {"budget_id", "approval_digest"}
    if (type(raw) is not dict or set(raw) != keys
            or type(raw["version"]) is not int
            or raw["version"] != (2 if grant is not None else 1)
            or raw["journal_id"] != profile.journal_id
            or raw["target"] != profile.target
            or type(raw["pending"]) is not bool
            or type(raw["next_group"]) is not int or raw["next_group"] not in (0, 1)
            or type(raw["ordinal"]) is not int
            or not lower <= raw["ordinal"] <= upper
            or any(type(raw[k]) is not int or raw[k] < 0
                   for k in ("not_before", "last_clock", "rate_failures"))
            or raw["rate_failures"] > 3
            or raw["rate_failures"] == 3 and not raw["pending"]
            or type(raw["outcomes"]) is not list or len(raw["outcomes"]) > 3):
        raise RuntimeError("EXPLORE_STATE_INVALID")
    if grant is not None:
        if (raw["budget_id"] != grant.budget_id
                or raw["approval_digest"] != _digest(asdict(profile))
                or raw["not_before"] < grant.wsl_not_before
                or raw["next_group"] != (
                    (raw["ordinal"] - int(raw["pending"])) % len(GROUPS)
                )
                or (raw["ordinal"] == lower and (
                    raw["pending"] or raw["outcomes"] or raw["rate_failures"]
                    or raw["not_before"] < raw["last_clock"]
                ))
                or (raw["ordinal"] > lower and not raw["pending"]
                    and (not raw["outcomes"]
                         or raw["not_before"] < raw["last_clock"] + INTERVAL))):
            raise RuntimeError("EXPLORE_FOLLOWUP_STATE_INVALID")
    group = raw["next_group"] if raw["pending"] else 1 - raw["next_group"]
    for index, row in enumerate(raw["outcomes"]):
        if (type(row) is not dict or set(row) != {
                "root", "status", "inserted", "refreshed", "skipped",
            } or row["root"] != GROUPS[group][index]
                or row["status"] not in TERMINAL
                or any(type(row[k]) is not int or not 0 <= row[k] <= 5
                       for k in ("inserted", "refreshed", "skipped"))
                or sum(row[k] for k in ("inserted", "refreshed", "skipped")) > 5
                or (row["status"] == "COMMITTED") != (
                    sum(row[k] for k in ("inserted", "refreshed", "skipped")) > 0
                )):
            raise RuntimeError("EXPLORE_STATE_INVALID")
    return raw


def _stamp(clock, previous):
    now = int(clock())
    if now < previous:
        raise RuntimeError("EXPLORE_CLOCK_ROLLBACK")
    return now


def _followup_window_open(profile, now):
    # Match the existing minimum lifetime enforced at slot issuance.
    return (followup(profile) is None
            or utc(profile.valid_until).timestamp() - now >= CHILD_TIMEOUT)


def _outcome(root, status, counts=None):
    return {"root": root, "status": status,
            **(counts or {"inserted": 0, "refreshed": 0, "skipped": 0})}


def _result(code, data, role, *, root, ordinal):
    """Only exact child result contracts; no upstream content in diagnostics."""
    if type(code) is not int or type(data) is not dict or code not in {0, 2}:
        raise RuntimeError("EXPLORE_CHILD_OUTCOME_UNKNOWN")
    status = data.get("status")
    if code == 0 and status == "NO_ELIGIBLE_CANDIDATE" and len(data) == 1:
        return "EMPTY", None
    if code == 0 and role == "collect" and status == "REVIEW":
        preview = data.get("preview")
        if (set(data) != {"status", "preview"} or type(preview) is not dict
                or preview.get("root") != root
                or type(preview.get("slot")) is not int
                or preview["slot"] != ordinal
                or type(preview.get("items")) is not list
                or not 1 <= len(preview["items"]) <= 5):
            raise RuntimeError("EXPLORE_CHILD_OUTCOME_UNKNOWN")
        return "REVIEW", preview
    if code == 0 and role == "write" and status == "COMMITTED":
        keys = {"inserted", "refreshed", "skipped"}
        if (set(data) != keys | {"status"}
                or any(type(data[k]) is not int or not 0 <= data[k] <= 5
                       for k in keys)
                or not 1 <= sum(data[k] for k in keys) <= 5):
            raise RuntimeError("EXPLORE_CHILD_OUTCOME_UNKNOWN")
        return "COMMITTED", {k: data[k] for k in keys}
    if code == 2 and status == "HOLD":
        reason = data.get("reason")
        if reason == "RATE_LIMITED" and set(data) == {
            "status", "reason", "retry_not_before",
        }:
            return "RATE", data["retry_not_before"]
        if set(data) == {"status", "reason"}:
            if role == "collect" and reason == "EXPLORE_OPERATION_BLOCKED":
                return "COLLECT_HOLD", None
            if role == "write" and reason == "ROLLED_BACK":
                return "ROLLED_BACK", None
    # An unknown writer outcome (including journal finalization error) is
    # never considered a clean failure. Durable pending remains set.
    raise RuntimeError("EXPLORE_CHILD_OUTCOME_UNKNOWN")


def cycle(profile, path, state, *, invoke, clock=time.time,
          persist=legacy.atomic_json):
    validate_state(state, profile)
    if state["pending"]:
        return {"status": "HOLD", "reason": "EXPLORE_INVESTIGATION_REQUIRED"}
    now = _stamp(clock, state["last_clock"])
    _, upper = bounds(profile)
    if state["ordinal"] >= upper:
        return {
            "status": "HOLD", "reason": "EXPLORE_BUDGET_EXHAUSTED",
            "reserved_requests": state["ordinal"] * SEARCHAPI_CYCLE_RESERVATION,
            "remaining_cycles": 0,
        }
    if now < state["not_before"]:
        return {"status": "HOLD", "reason": "EXPLORE_COOLDOWN"}
    profile.validate_time(datetime.fromtimestamp(now, UTC))
    if not _followup_window_open(profile, now):
        return {"status": "HOLD", "reason": "EXPLORE_APPROVAL_TOO_SHORT"}
    group = state["next_group"]
    work = {**state, "ordinal": state["ordinal"] + 1, "pending": True,
            "last_clock": now, "outcomes": []}
    # Persist the ordinal before any external request. Each claimed cycle
    # irreversibly reserves six requests, including empty/partial/failed ones.
    # No restart/replay of a pending cycle, even if no DML occurred.
    persist(path, work)
    rate = False
    deadline = None
    for root in GROUPS[group]:
        profile.validate_time(datetime.fromtimestamp(
            _stamp(clock, work["last_clock"]), UTC,
        ))
        code, result = invoke(profile, work["ordinal"], root, "collect")
        status, value = _result(
            code, result, "collect", root=root, ordinal=work["ordinal"],
        )
        if status == "REVIEW":
            code, result = invoke(profile, work["ordinal"], root, "write", value)
            status, value = _result(
                code, result, "write", root=root, ordinal=work["ordinal"],
            )
        if status == "RATE":
            rate, deadline = True, value
        counts = value if status == "COMMITTED" else None
        work = {**work, "last_clock": _stamp(clock, work["last_clock"]),
                "outcomes": [*work["outcomes"], _outcome(root, status, counts)]}
        persist(path, work)
        if rate:
            break
    now = _stamp(clock, work["last_clock"])
    failures = min(3, state["rate_failures"] + 1) if rate else 0
    valid_deadline = type(deadline) is int and deadline >= 0 if rate else True
    hold = rate and (not valid_deadline or failures >= 3)
    not_before = now + INTERVAL
    if rate:
        not_before = max(
            not_before, now + RATE_BACKOFF * 2 ** (failures - 1),
            deadline if valid_deadline else 0,
        )
    final = {
        **work, "pending": hold, "last_clock": now, "not_before": not_before,
        "next_group": group if hold else 1 - group, "rate_failures": failures,
    }
    persist(path, final)
    budget = {
        "reserved_requests": final["ordinal"] * SEARCHAPI_CYCLE_RESERVATION,
        "remaining_cycles": upper - final["ordinal"],
    }
    if rate:
        return {"status": "HOLD", "reason": "RATE_LIMITED",
                "retry_not_before": not_before, "outcomes": final["outcomes"],
                **budget}
    partial = any(row["status"] not in {"COMMITTED", "EMPTY"}
                  for row in final["outcomes"])
    return {"status": "PARTIAL" if partial else "COMPLETED",
            "outcomes": final["outcomes"], "next_group": final["next_group"],
            **budget}


@contextmanager
def _control_lock():
    import fcntl

    with base._root_file(base.CONTROL / "control.lock") as stream:
        fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def _read_record(path):
    with base._root_file(path) as stream:
        return base._json(base._bounded(stream))


def _verify_issuance(profile):
    path = base.CONTROL / ISSUANCE_NAME
    if followup(profile) is None:
        if os.path.lexists(path):
            raise RuntimeError("EXPLORE_FOLLOWUP_ALREADY_ISSUED")
        return
    validate_issuance(_read_record(path), profile, _digest(asdict(profile)))


def _check_journal(profile, ordinal, *, initializing=False):
    # Protected existing journal: no schema/data edits or new journal.
    # A future batch must never have been attempted in this target.
    first = 1 if initializing else ordinal + 1
    _, upper = bounds(profile)
    ids = [
        field_batch_id(root, slot)
        for slot in range(first, upper + 1)
        for group in GROUPS for root in group
    ]
    journal = base.OperationalJournal(profile)
    with journal._locked() as conn:
        if conn.execute(
            "SELECT 1 FROM attempts WHERE state IN "
            "('STARTED','COMMIT_UNKNOWN') LIMIT 1"
        ).fetchone():
            raise RuntimeError("EXPLORE_FOLLOWUP_JOURNAL_UNRESOLVED")
        if ids and conn.execute(
            "SELECT 1 FROM attempts WHERE batch_id IN ("
            + ",".join("?" for _ in ids) + ") LIMIT 1", ids,
        ).fetchone():
            raise RuntimeError("EXPLORE_FOLLOWUP_JOURNAL_COLLISION")


def _write_issuance_once(path, value):
    # Durable exclusive marker BEFORE state creation. A crash or missing
    # state after this point is HOLD, not permission to provision again.
    fd = os.open(
        path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o644,
    )
    with os.fdopen(fd, "w", encoding="utf-8") as stream:
        os.fchmod(stream.fileno(), 0o644)
        json.dump(value, stream)
        stream.flush()
        os.fsync(stream.fileno())
    fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _verify_reservations(profile, ordinal):
    lower, upper = bounds(profile)
    digest = _digest(asdict(profile))
    for slot in range(lower + 1, upper + 1):
        path = base.CONTROL / reservation_name(slot)
        if slot <= ordinal:
            validate_reservation(_read_record(path), profile, digest, slot)
        elif os.path.lexists(path):
            raise RuntimeError("EXPLORE_FOLLOWUP_RESERVATION_AHEAD")


def _followup_persist(profile, path, value):
    validate_state(value, profile)
    current = validate_state(_read_record(path), profile)
    _verify_issuance(profile)
    _verify_reservations(profile, current["ordinal"])
    ordinal = value["ordinal"]
    if ordinal == current["ordinal"] + 1 and not current["pending"]:
        if not value["pending"] or value["outcomes"]:
            raise RuntimeError("EXPLORE_FOLLOWUP_RESERVATION_INVALID")
        _write_issuance_once(
            base.CONTROL / reservation_name(ordinal),
            reservation(profile, _digest(asdict(profile)), ordinal),
        )
    elif ordinal != current["ordinal"] or not current["pending"]:
        raise RuntimeError("EXPLORE_FOLLOWUP_STATE_TRANSITION_INVALID")
    # If the reservation is durable but state replacement fails, the
    # next entry detects the ahead marker and holds without requesting.
    legacy.atomic_json(path, value)


def _initialize_followup(profile, path, previous, now):
    marker = base.CONTROL / ISSUANCE_NAME
    slot_path = base.CONTROL / SLOT_NAME
    if (followup(profile) is None or previous["pending"]
            or os.path.lexists(path) or os.path.lexists(marker)
            or (os.path.lexists(slot_path)
                and _read_record(slot_path) != {"disabled": True})):
        raise RuntimeError("EXPLORE_FOLLOWUP_INITIALIZE_BLOCKED")
    state = validate_state(followup_state(profile, previous, now), profile)
    if not _followup_window_open(profile, state["not_before"]):
        raise RuntimeError("EXPLORE_FOLLOWUP_WINDOW_TOO_SHORT")
    _verify_reservations(profile, state["ordinal"])
    _check_journal(profile, state["ordinal"], initializing=True)
    _write_issuance_once(marker, issuance(profile, _digest(asdict(profile))))
    legacy.atomic_json(slot_path, {"disabled": True}, 0o644)
    legacy.atomic_json(path, state)


def _issue(profile, ordinal, root, role):
    """Only the administrator under the shared control lock issues slots."""
    if not slot_allowed(profile, ordinal, root):
        raise RuntimeError("EXPLORE_BUDGET_EXHAUSTED")
    with _control_lock():
        if base._read_explore_profile() != profile:
            raise RuntimeError("EXPLORE_APPROVAL_CHANGED")
        _verify_issuance(profile)
        if followup(profile) is not None:
            state = validate_state(
                _read_record(base.CONTROL / STATE_NAME), profile,
            )
            _verify_reservations(profile, state["ordinal"])
            if (not state["pending"] or state["ordinal"] != ordinal
                    or _read_record(base.CONTROL / SLOT_NAME)
                    != {"disabled": True}):
                raise RuntimeError("EXPLORE_FOLLOWUP_SLOT_NOT_RESERVED")
        now = base.now_utc()
        if followup(profile) is not None and now.timestamp() < max(
            state["last_clock"], state["not_before"],
        ):
            raise RuntimeError("EXPLORE_FOLLOWUP_CLOCK_OR_COOLDOWN")
        expires = min(now + timedelta(minutes=15), utc(profile.valid_until))
        if expires - now < timedelta(seconds=CHILD_TIMEOUT):
            raise RuntimeError("EXPLORE_APPROVAL_TOO_SHORT")
        legacy.atomic_json(base.CONTROL / SLOT_NAME, {
            "ordinal": ordinal, "root": root, "role": role,
            "issued_at": now.isoformat(), "expires_at": expires.isoformat(),
            "approval_digest": _digest(asdict(profile)),
            "launcher_pid": os.getpid(),
        }, 0o644)


def _emit_diagnostics(raw, ordinal, root, role, *, timeout=False):
    # Never forward arbitrary child stderr, provider data or exception text.
    event = {"ordinal": ordinal, "root": root, "role": role}
    if timeout:
        event["event"] = "EXPLORE_CHILD_TIMEOUT"
    else:
        try:
            if type(raw) is not bytes or len(raw) > 4096:
                raise ValueError("DIAGNOSTIC_INVALID")
            event["diagnostics"] = validate_diagnostics(base._json(raw))
            event["event"] = "EXPLORE_DIAGNOSTICS"
        except Exception:
            event["event"] = "EXPLORE_DIAGNOSTICS_UNAVAILABLE"
    try:
        print(json.dumps(event), file=sys.stderr, flush=True)
    except OSError:
        pass  # Never reinterpret an observed writer outcome due to logging.


def invoke_role(profile, ordinal, root, role, preview=None):
    import pwd

    if role not in {"collect", "write"}:
        raise RuntimeError("EXPLORE_ROLE_INVALID")
    uid = profile.collector_uid if role == "collect" else profile.writer_uid
    account = pwd.getpwuid(uid)
    expected = "trend-collector" if role == "collect" else "trend-writer"
    if account.pw_name != expected:
        raise RuntimeError("EXECUTION_PRINCIPAL_MISMATCH")
    _issue(profile, ordinal, root, role)
    try:
        result = subprocess.run(
            [str(legacy.RUNTIME / "venv/bin/python"), "-E", "-s", "-B", "-m",
             "scripts.run_explore_supply", role],
            cwd=legacy.RUNTIME / "backend",
            user=uid, group=account.pw_gid, extra_groups=[],
            env={"PATH": "/usr/bin:/bin", "HOME": "/nonexistent", "LANG": "C.UTF-8"},
            input=json.dumps(preview).encode() if preview is not None else b"",
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            timeout=CHILD_TIMEOUT, check=False,
        )
        _emit_diagnostics(result.stderr, ordinal, root, role)
        if len(result.stdout) > base.MAX_INPUT:
            raise RuntimeError("EXPLORE_CHILD_OUTPUT_INVALID")
        return result.returncode, base._json(result.stdout)
    except subprocess.TimeoutExpired:
        _emit_diagnostics(b"", ordinal, root, role, timeout=True)
        raise  # Existing pending/HOLD semantics remain unchanged.
    finally:
        # Do not leave a usable slot after a child returns, even on timeout.
        # If invalidation itself fails, the persisted pending state stays HOLD.
        with _control_lock():
            legacy.atomic_json(base.CONTROL / SLOT_NAME, {"disabled": True}, 0o644)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "action", choices=("initialize", "initialize-followup", "check", "run"),
    )
    args = parser.parse_args()
    try:
        if sys.platform != "linux" or os.geteuid() != 0:
            raise RuntimeError("ADMIN_LINUX_ROOT_REQUIRED")
        import fcntl

        base._root_directory(base.CONTROL)
        base._root_directory(legacy.RUNTIME / "backend")
        path = base.CONTROL / STATE_NAME
        # Reuse the existing scheduler lock. No concurrent legacy/new cycle.
        with base._root_file(base.CONTROL / "scheduler.lock") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            with _control_lock():
                profile = base._read_explore_profile()
                previous = legacy.load_state(
                    base.CONTROL / "scheduler-state.json", _read_record,
                )
                if previous["pending"]:
                    raise RuntimeError("LEGACY_INVESTIGATION_REQUIRED")
                if args.action == "initialize-followup":
                    _initialize_followup(profile, path, previous, int(time.time()))
                    print(json.dumps({"status": "INITIALIZED_NO_REQUESTS"}))
                    return 0
                _verify_issuance(profile)
                if args.action == "initialize":
                    if os.path.lexists(path):
                        raise RuntimeError("EXPLORE_STATE_ALREADY_EXISTS")
                    now = int(time.time())
                    legacy.atomic_json(path, initial_state(profile, previous, now))
                    legacy.atomic_json(
                        base.CONTROL / SLOT_NAME, {"disabled": True}, 0o644,
                    )
                    print(json.dumps({"status": "INITIALIZED_NO_REQUESTS"}))
                    return 0
                state = validate_state(_read_record(path), profile)
                now = _stamp(time.time, state["last_clock"])
                if now < previous["not_before"]:
                    print(json.dumps({"status": "HOLD", "reason": "LEGACY_COOLDOWN"}))
                    return 2
                if followup(profile) is not None:
                    _verify_reservations(profile, state["ordinal"])
                    if _read_record(base.CONTROL / SLOT_NAME) != {"disabled": True}:
                        raise RuntimeError("EXPLORE_FOLLOWUP_SLOT_ACTIVE")
                    _check_journal(profile, state["ordinal"])
                if args.action == "check":
                    _, upper = bounds(profile)
                    if (state["pending"] or state["ordinal"] >= upper
                            or now < state["not_before"]
                            or not _followup_window_open(profile, now)):
                        print(json.dumps({"status": "HOLD", "reason": "NOT_DUE"}))
                        return 2
                    print(json.dumps({"status": "ELIGIBLE_NO_REQUESTS"}))
                    return 0
            if followup(profile) is None:
                result = cycle(profile, path, state, invoke=invoke_role)
            else:
                result = cycle(
                    profile, path, state, invoke=invoke_role,
                    persist=lambda p, v: _followup_persist(profile, p, v),
                )
        print(json.dumps(result))
        return 0 if result["status"] in {"COMPLETED", "PARTIAL"} else 2
    except Exception:
        print(json.dumps({"status": "HOLD", "reason": "EXPLORE_CONTROL_FAILED"}))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
