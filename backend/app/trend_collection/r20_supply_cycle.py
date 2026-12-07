"""R20 cycle orchestration behind the future protected role launcher.

Callbacks must invoke separate approved role processes. This module does not
issue authority, bind credentials, or write production data itself.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

from app.trend_collection import r20_supply_diagnostics as diagnostics
from app.trend_collection import searchapi_interest_batch_v2 as batch
from app.trend_collection.r20_supply_budget import BudgetLedger, BudgetState
from app.trend_collection.searchapi_interest_candidate_v2 import _digest
from app.trend_collection.searchapi_interest_review_v2 import SCOPE


@dataclass(frozen=True, slots=True)
class RateHold:
    retry_not_before: int


@dataclass(frozen=True, slots=True)
class CycleResult:
    state: BudgetState
    status: str
    outcomes: tuple[tuple[str, str], ...] = ()
    retry_not_before: int | None = None


class CycleBlocked(RuntimeError):
    """Malformed role output; pending reservation is never replayable."""


def _preview_keys(preview, handled):
    if (type(preview) is not dict or preview.get("scope") != SCOPE
            or type(preview.get("candidates")) is not list
            or not 1 <= len(preview["candidates"]) <= 5):
        raise CycleBlocked("INVALID_COLLECTOR_PREVIEW")
    keys = []
    for claim in preview["candidates"]:
        if type(claim) is not dict or not batch._hash(claim.get("case_key")):
            raise CycleBlocked("INVALID_COLLECTOR_IDENTITY")
        key = claim["case_key"]
        if key in keys or key in handled:
            raise CycleBlocked("INVALID_COLLECTOR_IDENTITY")
        keys.append(key)
    return tuple(keys)


def _writer_outcomes(result, keys, mode):
    if type(result) is not tuple or not 1 <= len(result) <= len(keys):
        raise CycleBlocked("INVALID_WRITER_OUTCOMES")
    allowed = {"NOT_CONFIRMED", "HOLD"}
    allowed |= {"VERIFIED_REVIEW"} if mode == "probe" else {
        "COMMITTED", "SKIP_EXISTING_RELEASE",
    }
    for index, item in enumerate(result):
        if (type(item) is not tuple or len(item) != 2 or item[0] != keys[index]
                or type(item[1]) is not str or item[1] not in allowed
                or (item[1] == "HOLD" and index != len(result) - 1)):
            raise CycleBlocked("INVALID_WRITER_OUTCOMES")
    if len(result) != len(keys) and result[-1][1] != "HOLD":
        raise CycleBlocked("INCOMPLETE_WRITER_OUTCOMES")
    return result


def run_cycle(
    ledger: BudgetLedger, *, mode: str, approval_ref: str,
    clock: Callable[[], int], check_current: Callable[[], None],
    invoke_collect: Callable, invoke_write: Callable,
    record_event: Callable | None = None,
) -> CycleResult:
    """Reserve before either role; errors leave a pending, nonreplayable slot.

    The caller owns protected authorization, cross-supplier locking and role
    launch. `check_current` must raise if any of those gates is not satisfied.
    """
    check_current()
    previous = ledger.state()
    ordinal = previous.ordinal + 1
    handled = frozenset(previous.handled)

    def record(kind, **values):
        append = ledger.record if record_event is None else record_event
        return append({"kind": kind, "ordinal": ordinal,
                       "at": clock(), "approval_ref": approval_ref,
                       **values})

    def finish(status, *, deadline=None, completed=(), outcomes=()):
        state = record("finish", status=status, retry_not_before=deadline,
                       handled=list(completed))
        return CycleResult(state, status, outcomes, deadline)

    record("reserve", mode=mode)
    check_current()
    record("collect")
    preview = invoke_collect(ordinal, mode, handled)
    if type(preview) is RateHold:
        return finish("RATE_LIMITED", deadline=preview.retry_not_before)
    if preview is None:
        return finish("EMPTY")
    keys = _preview_keys(preview, handled)
    check_current()
    record("write", preview_ref=_digest(preview))
    result = invoke_write(ordinal, mode, preview)
    if type(result) is RateHold:
        return finish("RATE_LIMITED", deadline=result.retry_not_before)
    outcomes = _writer_outcomes(result, keys, mode)
    completed = tuple(key for key, status in outcomes
                      if status in {"COMMITTED", "SKIP_EXISTING_RELEASE"})
    if outcomes[-1][1] == "HOLD":
        return finish("HOLD", completed=completed, outcomes=outcomes)
    if mode == "probe":
        status = ("PROBE_COMPLETE" if any(value == "VERIFIED_REVIEW"
                  for _, value in outcomes) else "HOLD")
    else:
        status = "COMPLETED"
    return finish(status, completed=completed, outcomes=outcomes)


def apply_verified(
    verified: batch.VerifiedBatch, *, mode: str, check_current: Callable[[], None],
    write_one: Callable, clock: Callable[[], datetime],
    failure: dict | None = None,
) -> tuple[tuple[str, str], ...]:
    """Writer-local sequential outcomes; never write in a nonpublishing probe.

    write_one must bind a verified candidate to the protected profile and use
    the existing independently checked per-candidate transaction/Journal.
    """
    if type(verified) is not batch.VerifiedBatch or mode not in {"probe", "supply"}:
        raise CycleBlocked("INVALID_VERIFIED_BATCH")
    keys = tuple(key for key, _ in verified.outcomes)
    matches = {item.case_key: item for item in verified.verified}
    if (not 1 <= len(keys) <= 5 or len(set(keys)) != len(keys)
            or len(matches) != len(verified.verified)
            or set(matches) != {key for key, status in verified.outcomes
                                if status == "VERIFIED_REVIEW"}
            or any(status not in {"VERIFIED_REVIEW", "NOT_CONFIRMED"}
                   for _, status in verified.outcomes)):
        raise CycleBlocked("INVALID_VERIFIED_BATCH")
    # Publishing is restricted to the approved direct policy (K1). A K2
    # comparison is diagnostic, even if its result happens to match K1.
    if mode == "supply":
        direct = {item.case_key: item
                  for item in verified.comparison.direct.candidates}
        if any(direct.get(key) != item for key, item in matches.items()):
            raise CycleBlocked("TRIAL_PUBLICATION_BLOCKED")
    results = []
    for key, status in verified.outcomes:
        if status == "NOT_CONFIRMED" or mode == "probe":
            results.append((key, status))
            continue
        try:
            check_current()
            now = batch._now(clock)
            batch._preview_age(now, batch._stamp(verified.observed_at_utc))
            if not batch._stamp(verified.verified_at_utc) <= now:
                raise CycleBlocked("WRITER_CLOCK_REVERSED")
            result = write_one(
                matches[key], verified.observed_at_utc, verified.verified_at_utc,
            )
            if result not in {"COMMITTED", "SKIP_EXISTING_RELEASE"}:
                result = "HOLD"
        except Exception as exc:
            # Preserve confirmed earlier commits; do not continue or retry an
            # uncertain transaction. The existing Writer owns Journal state.
            if failure is not None:
                failure.clear()
                failure.update(diagnostics.diagnostic(exc, "WRITER", "write"))
            result = "HOLD"
        results.append((key, result))
        if result == "HOLD":
            if failure is not None and not failure:
                failure.update(diagnostics.writer_diagnostic({}))
            break
    return tuple(results)
