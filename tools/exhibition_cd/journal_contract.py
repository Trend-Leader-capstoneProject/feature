"""Pure deployment journal state transitions. No filesystem or Docker access."""

import re
from dataclasses import dataclass, replace


class JournalHold(ValueError):
    pass


# Write intent durably BEFORE each operation; confirm only after observation.
NEXT = {
    "PREPARED": "STAGE_INTENT",
    "STAGE_INTENT": "STAGED",
    "STAGED": "READER_INTENT",
    "READER_INTENT": "READER_VERIFIED",
    "READER_VERIFIED": "AUTH_INTENT",
    "AUTH_INTENT": "AUTH_VERIFIED",
    "AUTH_VERIFIED": "FINAL_VERIFIED",
    "FINAL_VERIFIED": "COMPLETED",
    "ROLLBACK_INTENT": "ROLLED_BACK",
}
TERMINAL = {"COMPLETED", "ROLLED_BACK"}
PHASES = set(NEXT) | set(NEXT.values()) | {"HOLD"}


@dataclass(frozen=True)
class Entry:
    release_revision: str
    release_digest: str
    old_reader: str
    old_auth: str
    new_reader: str | None = None
    new_auth: str | None = None
    phase: str = "PREPARED"
    sequence: int = 0

    def __post_init__(self):
        for value, pattern in ((self.release_revision, r"[0-9a-f]{40}"),
                               (self.release_digest, r"sha256:[0-9a-f]{64}"),
                               (self.old_reader, r"[0-9a-f]{64}"),
                               (self.old_auth, r"[0-9a-f]{64}")):
            if not isinstance(value, str) or not re.fullmatch(pattern, value):
                raise JournalHold("INVALID_IDENTITY")
        ids = [self.old_reader, self.old_auth]
        for value in (self.new_reader, self.new_auth):
            if value is not None:
                if not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{64}", value):
                    raise JournalHold("INVALID_CONTAINER_ID")
                ids.append(value)
        if len(set(ids)) != len(ids):
            raise JournalHold("DUPLICATE_CONTAINER_ID")
        if self.phase not in PHASES or type(self.sequence) is not int or self.sequence < 0:
            raise JournalHold("INVALID_STATE")
        if self.phase in {"STAGED", "READER_INTENT", "READER_VERIFIED", "AUTH_INTENT",
                          "AUTH_VERIFIED", "FINAL_VERIFIED", "COMPLETED"} and (
            self.new_reader is None or self.new_auth is None
        ):
            raise JournalHold("STAGED_IDS_REQUIRED")


def advance(entry, target, *, staged_ids=None):
    """Validate the next recorded event; never resume automatically after HOLD."""
    if entry.phase == "ROLLED_BACK":
        raise JournalHold("TERMINAL_STATE")
    allowed = {NEXT.get(entry.phase), "HOLD"}
    if entry.phase == "COMPLETED":
        allowed = {"ROLLBACK_INTENT"}
    if entry.phase == "HOLD":
        # A separate authorized recovery decision is required by the future caller.
        allowed = {"ROLLBACK_INTENT"}
    if target is None or target not in allowed:
        raise JournalHold("INVALID_TRANSITION")
    changes = {"phase": target, "sequence": entry.sequence + 1}
    if target == "STAGED":
        if not isinstance(staged_ids, tuple) or len(staged_ids) != 2:
            raise JournalHold("STAGED_IDS_REQUIRED")
        changes.update(new_reader=staged_ids[0], new_auth=staged_ids[1])
    elif staged_ids is not None:
        raise JournalHold("UNEXPECTED_STAGED_IDS")
    return replace(entry, **changes)


def recovery_required(entry):
    """Any nonterminal persisted state blocks a fresh deployment on restart."""
    return entry.phase not in TERMINAL
