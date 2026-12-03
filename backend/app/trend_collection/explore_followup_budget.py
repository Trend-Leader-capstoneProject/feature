"""Fixed, separately approved Lightsail follow-up budget; no I/O here."""

import re
from dataclasses import dataclass
from datetime import UTC, datetime

from app.trend_collection.searchapi_explore import (
    GROUPS,
    INITIAL_MAX_CYCLES,
    SEARCHAPI_CYCLE_RESERVATION,
)
from app.trend_collection.supply_adapter import SupplyBlocked

FOLLOWUP_SCOPE = "SEARCHAPI_KR_EXPLORE_FOLLOWUP_V1"
FOLLOWUP_END = 6
# User-reported terminal WSL B-2 cooldown; later evidence may extend it.
WSL_COOLDOWN_FLOOR = 1796305148
APPROVAL_END = datetime(2026, 12, 15, 14, 59, tzinfo=UTC)
ISSUANCE_NAME = "explore-followup-issued.json"


@dataclass(frozen=True, slots=True)
class FollowupBudget:
    budget_id: str
    start_ordinal: int
    max_ordinal: int
    requests_per_cycle: int
    wsl_not_before: int
    wsl_terminal_ref: str


def parse_budget(raw):
    if (type(raw) is not dict or set(raw) != set(FollowupBudget.__dataclass_fields__)
            or type(raw["budget_id"]) is not str
            or not re.fullmatch(r"[a-f0-9]{32}", raw["budget_id"])
            or any(type(raw[k]) is not int for k in (
                "start_ordinal", "max_ordinal", "requests_per_cycle",
                "wsl_not_before",
            ))
            or raw["start_ordinal"] != INITIAL_MAX_CYCLES
            or raw["max_ordinal"] != FOLLOWUP_END
            or raw["requests_per_cycle"] != SEARCHAPI_CYCLE_RESERVATION
            or not WSL_COOLDOWN_FLOOR <= raw["wsl_not_before"]
            < int(APPROVAL_END.timestamp())
            or type(raw["wsl_terminal_ref"]) is not str
            or not 1 <= len(raw["wsl_terminal_ref"].strip()) <= 500
            or raw["wsl_terminal_ref"].strip().upper() in {
                "PASS", "TRUE", "ALLOWED", "TODO",
            }):
        raise SupplyBlocked("EXPLORE_FOLLOWUP_BUDGET_INVALID")
    return FollowupBudget(**raw)


def followup(profile):
    return getattr(profile, "followup_budget", None)


def bounds(profile):
    grant = followup(profile)
    if grant is None:
        return 0, INITIAL_MAX_CYCLES
    return grant.start_ordinal, grant.max_ordinal


def slot_allowed(profile, ordinal, root):
    lower, upper = bounds(profile)
    if type(ordinal) is not int or not lower < ordinal <= upper:
        return False
    if followup(profile) is None:
        return True
    return root in GROUPS[(ordinal - 1) % len(GROUPS)]


def issuance(profile, approval_digest):
    grant = followup(profile)
    if grant is None:
        raise SupplyBlocked("EXPLORE_FOLLOWUP_REQUIRED")
    return {
        "version": 1, "budget_id": grant.budget_id,
        "target": profile.target, "journal_id": profile.journal_id,
        "journal_device": profile.journal_device,
        "journal_inode": profile.journal_inode,
        "approval_digest": approval_digest,
    }


def validate_issuance(raw, profile, approval_digest):
    expected = issuance(profile, approval_digest)
    if (type(raw) is not dict or set(raw) != set(expected)
            or any(type(raw[k]) is not type(v) or raw[k] != v
                   for k, v in expected.items())):
        raise SupplyBlocked("EXPLORE_FOLLOWUP_ISSUANCE_MISMATCH")

def reservation_name(ordinal):
    if type(ordinal) is not int or ordinal not in (5, 6):
        raise SupplyBlocked("EXPLORE_FOLLOWUP_RESERVATION_INVALID")
    return f"explore-followup-reserved-{ordinal}.json"


def reservation(profile, approval_digest, ordinal):
    reservation_name(ordinal)
    return {**issuance(profile, approval_digest), "ordinal": ordinal}


def validate_reservation(raw, profile, approval_digest, ordinal):
    expected = reservation(profile, approval_digest, ordinal)
    if (type(raw) is not dict or set(raw) != set(expected)
            or any(type(raw[k]) is not type(v) or raw[k] != v
                   for k, v in expected.items())):
        raise SupplyBlocked("EXPLORE_FOLLOWUP_RESERVATION_MISMATCH")
