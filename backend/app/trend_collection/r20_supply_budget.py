"""R20 reservation ledger; caller must hold the protected control lock.

No network, profile issuance, credentials or DB authority is granted here.
The operational launcher must bind this ledger to the approved target and
Journal, validate role/time and verify the protected parent directory chain.
"""

import json
import os
import re
import stat
from dataclasses import asdict, dataclass
from pathlib import Path

INTERVAL = 6 * 3600
MAX_CYCLES = 6
REQUESTS_PER_CYCLE = 2
MAX_RECORD = 8192
HASH = re.compile(r"[a-f0-9]{64}\Z")
MARKER = re.compile(r"[0-9]{2}\.json\Z")


class BudgetBlocked(RuntimeError):
    """Bounded fail-closed diagnostic."""


@dataclass(frozen=True, slots=True)
class BudgetAnchor:
    budget_id: str
    target: str
    journal_id: str
    not_before: int


def _hash(value):
    return type(value) is str and HASH.fullmatch(value) is not None


def _time(value):
    return type(value) is int and 0 <= value < 10**12


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate key")
        result[key] = value
    return result


@dataclass(frozen=True, slots=True)
class BudgetState:
    ordinal: int
    phase: str
    last_clock: int
    not_before: int
    probe_complete: bool
    approval_ref: str | None = None
    handled: tuple[str, ...] = ()
    preview_ref: str | None = None

    @property
    def next_mode(self):
        return "supply" if self.probe_complete else "probe"

    @property
    def reserved_requests(self):
        return self.ordinal * REQUESTS_PER_CYCLE


def _advance(state, event):
    if type(event) is not dict or not _time(event.get("at")):
        raise BudgetBlocked("R20_EVENT_INVALID")
    now, kind = event["at"], event.get("kind")
    if now < state.last_clock:
        raise BudgetBlocked("R20_CLOCK_REVERSED")
    if kind == "reserve":
        if (set(event) != {"kind", "at", "ordinal", "mode", "approval_ref"}
                or state.phase != "IDLE" or now < state.not_before
                or state.ordinal >= MAX_CYCLES
                or type(event["ordinal"]) is not int
                or event["ordinal"] != state.ordinal + 1
                or event["mode"] != state.next_mode
                or not _hash(event["approval_ref"])):
            raise BudgetBlocked("R20_RESERVATION_BLOCKED")
        return BudgetState(event["ordinal"], "RESERVED", now, state.not_before,
                           state.probe_complete, event["approval_ref"], state.handled)
    if (state.phase not in {"RESERVED", "COLLECT", "WRITE"}
            or type(event.get("ordinal")) is not int
            or event["ordinal"] != state.ordinal
            or event.get("approval_ref") != state.approval_ref):
        raise BudgetBlocked("R20_PENDING_MISMATCH")
    if kind == "collect":
        if (state.phase != "RESERVED" or set(event) != {
                "kind", "at", "ordinal", "approval_ref"}):
            raise BudgetBlocked("R20_ROLE_ALREADY_CLAIMED")
        phase = "COLLECT"
    elif kind == "write":
        if (state.phase != "COLLECT" or set(event) != {
                "kind", "at", "ordinal", "approval_ref", "preview_ref"}
                or not _hash(event["preview_ref"])):
            raise BudgetBlocked("R20_ROLE_ALREADY_CLAIMED")
        phase = "WRITE"
    elif kind == "finish":
        if set(event) != {"kind", "at", "ordinal", "approval_ref", "status",
                          "retry_not_before", "handled"}:
            raise BudgetBlocked("R20_OUTCOME_INVALID")
        status, deadline, handled = (event["status"], event["retry_not_before"],
                                     event["handled"])
        if (type(handled) is not list or len(handled) > 5
                or not all(_hash(key) for key in handled)
                or len(set(handled)) != len(handled)
                or (handled and (not state.probe_complete or state.phase != "WRITE"))):
            raise BudgetBlocked("R20_OUTCOME_INVALID")
        valid = {"HOLD"}
        if state.phase == "COLLECT":
            valid |= {"EMPTY", "RATE_LIMITED"}
        if state.phase == "WRITE":
            valid |= {"RATE_LIMITED", "NO_MATCH",
                      "COMPLETED" if state.probe_complete else "PROBE_COMPLETE"}
        if (type(status) is not str or status not in valid
                or (status == "RATE_LIMITED" and (
                    not _time(deadline) or deadline < now))
                or (status != "RATE_LIMITED" and deadline is not None)
                or (status == "NO_MATCH" and handled)):
            raise BudgetBlocked("R20_OUTCOME_INVALID")
        # Confirmed EMPTY/429 retain their original reservation and cooldown.
        # Explicit HOLD and unfinished reservations remain blocking.
        complete = state.probe_complete or status == "PROBE_COMPLETE"
        phase = "HOLD" if status == "HOLD" else "IDLE"
        return BudgetState(state.ordinal, phase, now,
                           max(state.not_before, now + INTERVAL, deadline or 0),
                           complete, None,
                           tuple(sorted(set(state.handled) | set(handled))))
    else:
        raise BudgetBlocked("R20_EVENT_INVALID")
    return BudgetState(state.ordinal, phase, now, state.not_before,
                       state.probe_complete, state.approval_ref, state.handled,
                       event.get("preview_ref"))


class BudgetLedger:
    """Exclusive, fsynced, append-only markers in a caller-protected directory.

    Never auto-initialize or recover a partial marker. Host-admin deletion or
    rollback of the entire directory is outside this local protection model.
    """

    def __init__(self, path: Path, anchor: BudgetAnchor):
        if (not _hash(anchor.budget_id) or not _time(anchor.not_before)
                or type(anchor.target) is not str or not anchor.target
                or type(anchor.journal_id) is not str
                or re.fullmatch(r"[a-f0-9]{32}", anchor.journal_id) is None):
            raise BudgetBlocked("R20_ANCHOR_INVALID")
        self.path = path
        self.anchor = anchor
        self._active_ordinal = None
        self._launched = set()

    def _names(self):
        info = self.path.lstat()
        if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid()
                or info.st_mode & 0o077):
            raise BudgetBlocked("R20_UNPROTECTED_DIRECTORY")
        names = sorted(item.name for item in self.path.iterdir())
        if (len(names) > 1 + 4 * MAX_CYCLES
                or any(MARKER.fullmatch(name) is None for name in names)
                or names != [f"{i:02}.json" for i in range(len(names))]):
            raise BudgetBlocked("R20_MARKER_SEQUENCE_INVALID")
        return names

    def _read(self, name):
        try:
            fd = os.open(
                self.path / name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
            )
            with os.fdopen(fd, "rb") as stream:
                info = os.fstat(stream.fileno())
                if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                        or info.st_mode & 0o077 or info.st_nlink != 1):
                    raise BudgetBlocked("R20_UNPROTECTED_MARKER")
                data = stream.read(MAX_RECORD + 1)
            if not data or len(data) > MAX_RECORD:
                raise ValueError
            return json.loads(data, object_pairs_hook=_unique)
        except (OSError, ValueError, UnicodeError):
            raise BudgetBlocked("R20_MARKER_INVALID") from None

    def _append(self, index, value):
        data = json.dumps(value, sort_keys=True, allow_nan=False).encode()
        if len(data) > MAX_RECORD:
            raise BudgetBlocked("R20_MARKER_INVALID")
        try:
            fd = os.open(self.path / f"{index:02}.json", os.O_WRONLY | os.O_CREAT
                         | os.O_EXCL | os.O_NOFOLLOW, 0o600)
            with os.fdopen(fd, "wb") as stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            fd = os.open(self.path, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
        except OSError:
            raise BudgetBlocked("R20_MARKER_PERSIST_FAILED") from None

    def initialize(self):
        if self._names():
            raise BudgetBlocked("R20_ALREADY_ISSUED")
        self._append(0, asdict(self.anchor))

    def _load(self):
        names = self._names()
        if not names or self._read(names[0]) != asdict(self.anchor):
            raise BudgetBlocked("R20_ANCHOR_MISMATCH")
        state = BudgetState(0, "IDLE", 0, self.anchor.not_before, False)
        probe_ref = None
        for name in names[1:]:
            event = self._read(name)
            updated = _advance(state, event)
            if event["kind"] == "reserve" and event["mode"] == "probe":
                if probe_ref is not None and event["approval_ref"] != probe_ref:
                    raise BudgetBlocked("R20_ISSUANCE_PROBE_MISMATCH")
                probe_ref = event["approval_ref"]
            state = updated
        return len(names), state

    def state(self):
        return self._load()[1]

    def probe_approval_ref(self):
        """The immutable first reservation, after full ledger validation."""
        _, state = self._load()
        if state.ordinal == 0:
            return None
        return self._read("01.json")["approval_ref"]

    def assert_role_claim(self, *, ordinal, role, approval_ref, preview_ref,
                          handled):
        """Only the live reserving instance can issue its recorded role."""
        state = self.state()
        if (role not in ("collect", "write")
                or state.phase != role.upper()
                or state.ordinal != ordinal or self._active_ordinal != ordinal
                or state.approval_ref != approval_ref
                or state.preview_ref != preview_ref
                or handled != (frozenset(state.handled) if role == "collect"
                               else frozenset())):
            raise BudgetBlocked("R20_ROLE_CLAIM_MISMATCH")

    def claim_role_launch(self, *, ordinal, role, approval_ref, preview_ref,
                          handled):
        self.assert_role_claim(
            ordinal=ordinal, role=role, approval_ref=approval_ref,
            preview_ref=preview_ref, handled=handled,
        )
        key = (ordinal, role)
        if key in self._launched:
            raise BudgetBlocked("R20_ROLE_LAUNCH_ALREADY_CONSUMED")
        self._launched.add(key)

    def record(self, event):
        index, state = self._load()
        updated = _advance(state, event)
        kind = event["kind"]
        if (kind == "reserve" and event["mode"] == "probe" and state.ordinal
                and event["approval_ref"] != self.probe_approval_ref()):
            raise BudgetBlocked("R20_ISSUANCE_PROBE_MISMATCH")
        if kind != "reserve" and self._active_ordinal != state.ordinal:
            raise BudgetBlocked("R20_PENDING_RESTART_BLOCKED")
        self._append(index, event)
        if kind == "reserve":
            self._active_ordinal = updated.ordinal
        elif kind == "finish":
            self._active_ordinal = None
        return updated
