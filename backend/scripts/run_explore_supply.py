"""Protected Explore role entry point; requires external scheduler provisioning.

Legacy approval, control lock, journal inode and role-scoped credentials are
reused. This module never provisions a slot, grant, profile or scheduler state.
"""

import argparse
import json
import os
import re
import sys
from dataclasses import asdict, dataclass
from datetime import timedelta
from pathlib import Path
from time import monotonic
from uuid import uuid4

from app.trend_collection.explore_followup_budget import (
    ISSUANCE_NAME,
    followup,
    reservation_name,
    slot_allowed,
    validate_issuance,
    validate_reservation,
)
from app.trend_collection.godot_release_collector import RateLimited
from app.trend_collection.publication_policy import _digest
from app.trend_collection.searchapi_explore import (
    CATEGORIES,
    Topic,
)
from app.trend_collection.searchapi_explore_adapter import (
    ExploreReviewAdapter,
    ReviewBatch,
    ReviewedTopic,
    SubjectEvidence,
)
from app.trend_collection.searchapi_explore_diagnostics import ExploreDiagnostics
from app.trend_collection.searchapi_explore_evidence import ExploreEvidenceResolver
from app.trend_collection.searchapi_explore_snapshot import project_field
from app.trend_collection.supply_adapter import SupplyBlocked, utc
from app.trend_collection.wikidata_client import WikidataRateLimited
from scripts import run_auto_supply as base
from scripts.explore_writer_transaction import _stage_field

SLOT_WINDOW = timedelta(minutes=15)


@dataclass(frozen=True, slots=True)
class Slot:
    ordinal: int
    root: str
    role: str
    issued_at: str
    expires_at: str
    approval_digest: str
    launcher_pid: int


def parse_slot(raw, profile, role, now):
    if (type(raw) is not dict or set(raw) != set(Slot.__dataclass_fields__)
            or not slot_allowed(profile, raw["ordinal"], raw["root"])
            or type(raw["launcher_pid"]) is not int
            or not 1 < raw["launcher_pid"] < 2**31
            or type(raw["root"]) is not str or raw["root"] not in CATEGORIES
            or role not in {"collect", "write"} or raw["role"] != role
            or raw["approval_digest"] != _digest(asdict(profile))):
        raise SupplyBlocked("EXPLORE_SLOT_INVALID")
    issued, expires = utc(raw["issued_at"]), utc(raw["expires_at"])
    if (not issued <= now < expires
            or not timedelta(0) < expires - issued <= SLOT_WINDOW
            or issued < utc(profile.approved_at)
            or expires > utc(profile.valid_until)):
        raise SupplyBlocked("EXPLORE_SLOT_EXPIRED")
    grant = followup(profile)
    if grant is not None and issued.timestamp() < grant.wsl_not_before:
        raise SupplyBlocked("EXPLORE_FOLLOWUP_SLOT_BEFORE_COOLDOWN")
    profile.validate_time(now)
    return Slot(**raw)


def _read_slot(profile, role):
    marker = base.CONTROL / ISSUANCE_NAME
    if followup(profile) is not None:
        with base._root_file(marker) as stream:
            validate_issuance(
                base._json(base._bounded(stream)), profile, _digest(asdict(profile)),
            )
    elif os.path.lexists(marker):
        raise SupplyBlocked("EXPLORE_FOLLOWUP_ALREADY_ISSUED")
    with base._root_file(base.CONTROL / "explore-slot.json") as stream:
        slot = parse_slot(
            base._json(base._bounded(stream)), profile, role, base.now_utc(),
        )
    if followup(profile) is not None:
        with base._root_file(
            base.CONTROL / reservation_name(slot.ordinal),
        ) as stream:
            validate_reservation(
                base._json(base._bounded(stream)), profile,
                _digest(asdict(profile)), slot.ordinal,
            )
    return slot


def _assert_current(profile, slot):
    if (base._read_explore_profile() != profile
            or _read_slot(profile, slot.role) != slot):
        raise SupplyBlocked("EXPLORE_APPROVAL_OR_SLOT_CHANGED")


def _assert_launcher(slot):
    """Reject direct role CLI replay outside the issuing root scheduler.

    This binds the supported CLI, not a sandbox for compromised OS users
    with their own provider credentials. The protected scheduler owns the
    slot lifecycle; the existing shared lock and Journal remain mandatory.
    """
    if sys.platform != "linux" or os.getppid() != slot.launcher_pid:
        raise SupplyBlocked("EXPLORE_LAUNCHER_MISMATCH")
    try:
        status = Path(f"/proc/{slot.launcher_pid}/status").read_text(
            encoding="utf-8",
        )
    except OSError:
        raise SupplyBlocked("EXPLORE_LAUNCHER_MISMATCH") from None
    uid = re.findall(r"^Uid:\s+(\d+)\s+(\d+)\s+(\d+)\s+(\d+)$",
                     status, re.MULTILINE)
    if uid != [("0", "0", "0", "0")] or os.getppid() != slot.launcher_pid:
        raise SupplyBlocked("EXPLORE_LAUNCHER_MISMATCH")


def _adapter(slot, diagnostics=None):
    diagnostics = diagnostics or ExploreDiagnostics()
    diagnostics.stage = "CLIENT_SETUP"
    client = base._searchapi_client(slot.role, explore_root=slot.root)
    resolver = ExploreEvidenceResolver(
        slot.root, diagnostics=diagnostics,
        wikidata_factory=lambda: base._wikidata_client(slot.role, explore=True),
        igdb_query=(
            base._igdb_query(slot.role, explore_only=True)
            if slot.root == "GAME" else None
        ),
    )
    return ExploreReviewAdapter(
        slot.root, fetch=client.explore_topics, resolve=resolver.resolve,
        diagnostics=diagnostics,
    )


def _envelope(batch, slot):
    return {
        "slot": slot.ordinal, "root": slot.root,
        "observed_at": batch.observed_at.isoformat(),
        "items": [asdict(item) for item in batch.items],
    }


def _preview(raw, slot):
    if (type(raw) is not dict or set(raw) != {
            "slot", "root", "observed_at", "items",
        } or type(raw["slot"]) is not int or raw["slot"] != slot.ordinal
            or raw["root"] != slot.root or type(raw["items"]) is not list
            or not 1 <= len(raw["items"]) <= 5):
        raise SupplyBlocked("EXPLORE_ENVELOPE_INVALID")
    items = []
    for row in raw["items"]:
        if (type(row) is not dict or set(row) != {"topic", "evidence"}
                or type(row["topic"]) is not dict
                or type(row["evidence"]) is not dict
                or set(row["topic"]) != set(Topic.__dataclass_fields__)
                or set(row["evidence"]) != set(SubjectEvidence.__dataclass_fields__)):
            raise SupplyBlocked("EXPLORE_ENVELOPE_INVALID")
        topic = Topic(**row["topic"])
        evidence = SubjectEvidence(**row["evidence"])
        if (any(type(getattr(topic, field)) is not str
                for field in ("topic_id", "title", "kind", "group"))
                or not re.fullmatch(r"/[mg]/[A-Za-z0-9_]{1,96}", topic.topic_id)
                or topic.group not in {"rising", "top"}
                or type(topic.position) is not int or not 1 <= topic.position <= 100
                or type(topic.score) is not int or not 0 <= topic.score <= 10**9
                or any(type(value) is not str for value in asdict(evidence).values())):
            raise SupplyBlocked("EXPLORE_ENVELOPE_INVALID")
        items.append(ReviewedTopic(topic, evidence))
    return ReviewBatch(slot.root, utc(raw["observed_at"]), tuple(items))


def _write_field(profile, slot, field, journal):
    """Run under the shared approval/revocation lock and exact protected slot."""
    if (slot.role != "write" or field.root != slot.root
            or field.slot != slot.ordinal):
        raise SupplyBlocked("EXPLORE_SLOT_MISMATCH")
    _assert_current(profile, slot)
    journal.check_ready()
    engine = base._make_engine(profile)
    attempt, digest = uuid4().hex, field.digest
    claimed = False
    state, counts = "COMMIT_UNKNOWN", None
    try:
        with engine.connect() as conn:
            base._verify_session(conn, profile, explore=True)
            conn.rollback()
            conn.exec_driver_sql("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
            conn.exec_driver_sql("START TRANSACTION")
            if conn.exec_driver_sql("SELECT @@in_transaction").scalar_one() != 1:
                raise SupplyBlocked("TRANSACTION_NOT_ACTIVE")
            _assert_current(profile, slot)
            journal.claim(field.batch_id, digest, attempt)
            claimed = True
            try:
                base._verify_session(conn, profile, explore=True)
                _assert_current(profile, slot)
                counts = _stage_field(conn, field, lock=True)
                _assert_current(profile, slot)
            except Exception:
                conn.rollback()
                state = "ROLLED_BACK"
            else:
                conn.commit()
                state = "COMMITTED"
    except Exception:
        if not claimed:
            raise SupplyBlocked("EXPLORE_PREWRITE_HOLD") from None
        state = "COMMIT_UNKNOWN"
    finally:
        engine.dispose()
    if claimed:
        journal.finish(field.batch_id, digest, attempt, state)
    if state != "COMMITTED":
        return {"status": "HOLD", "reason": state}
    return {"status": "COMMITTED", **asdict(counts)}


def run_role(profile, slot, raw=None, *, diagnostics=None):
    diagnostics = diagnostics or ExploreDiagnostics()
    _assert_current(profile, slot)
    if slot.role == "collect":
        batch = _adapter(slot, diagnostics).collect(base.now_utc())
        diagnostics.stage = "APPROVAL"
        _assert_current(profile, slot)
        diagnostics.stage = "COMPLETE"
        if not batch.items:
            return {"status": "NO_ELIGIBLE_CANDIDATE"}
        return {"status": "REVIEW", "preview": _envelope(batch, slot)}
    diagnostics.stage = "PREVIEW"
    journal = base.OperationalJournal(profile)
    journal.check_ready()
    preview = _preview(raw, slot)
    fresh = _adapter(slot, diagnostics).verify(preview, base.now_utc())
    diagnostics.stage = "APPROVAL"
    _assert_current(profile, slot)
    if not fresh.items:
        diagnostics.stage = "COMPLETE"
        return {"status": "NO_ELIGIBLE_CANDIDATE"}
    diagnostics.stage = "PROJECTION"
    field = project_field(fresh, slot=slot.ordinal, now=base.now_utc())
    diagnostics.stage = "WRITE"
    result = _write_field(profile, slot, field, journal)
    if result["status"] == "COMMITTED":
        diagnostics.stage = "COMPLETE"
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("role", choices=("collect", "write"))
    args = parser.parse_args()
    diagnostics = ExploreDiagnostics()
    started = monotonic()
    try:
        with base.approved_cycle(args.role, explore=True) as profile:
            slot = _read_slot(profile, args.role)
            _assert_launcher(slot)
            raw = (
                base._json(base._bounded(sys.stdin.buffer))
                if args.role == "write" else None
            )
            result = run_role(profile, slot, raw, diagnostics=diagnostics)
    except (RateLimited, WikidataRateLimited) as exc:
        result = {
            "status": "HOLD", "reason": "RATE_LIMITED",
            "retry_not_before": exc.retry_not_before,
        }
    except Exception:
        # No raw exceptions or upstream content in operational diagnostics.
        result = {"status": "HOLD", "reason": "EXPLORE_OPERATION_BLOCKED"}
    # Separate bounded diagnostic channel. Stdout stays the strict outcome.
    diagnostics.elapsed_ms = min(300_000, int((monotonic() - started) * 1000))
    try:
        print(json.dumps(asdict(diagnostics)), file=sys.stderr)
    except OSError:
        pass  # Observability failure is not a transaction outcome.
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result["status"] in {
        "REVIEW", "COMMITTED", "NO_ELIGIBLE_CANDIDATE",
    } else 2


if __name__ == "__main__":
    raise SystemExit(main())
