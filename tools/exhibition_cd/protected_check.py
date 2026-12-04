"""Read-only protected B-1 candidate check. No pull/apply/rollback command."""

import json
import time
from pathlib import Path

import audit
import gate
import preflight
import preservation
import protected_records as records
from contract import Hold
from deployment_guard import deployment_lock

LOCK = Path("/run/lock/tl-exhibition-api-cutover.lock")


def require(ok, reason):
    if not ok:
        raise Hold(reason)


def check_db(baseline):
    db = preflight.inspect("container", preflight.DB)
    require(db["Id"] == baseline.db_id and db["State"]["Running"] is True
            and db["State"]["Health"]["Status"] == "healthy", "DB_BASELINE")
    mounts = [m for m in db["Mounts"] if m["Destination"] == "/var/lib/mysql"]
    require(len(mounts) == 1 and mounts[0]["Type"] == "volume"
            and mounts[0]["Name"] == baseline.db_volume
            and mounts[0]["RW"] is True, "DB_VOLUME_BASELINE")
    return db["Id"]


def check_identity(baseline):
    require(Path("/etc/machine-id").read_text().strip() == baseline.machine_id,
            "HOST_BASELINE")
    for role, name in preflight.NAMES.items():
        require(preflight.inspect("container", name)["Id"] ==
                getattr(baseline, role + "_id"), "API_BASELINE")
    check_db(baseline)


def collect(baseline, release):
    """Read-only evidence; local release image must have been separately pulled."""
    check_identity(baseline)
    image = gate.collect("check", baseline, release, preflight, audit)
    started = time.monotonic()
    before = preservation.capture()
    preservation.require_legacy_safe(before)
    for target in ("reader", "https"):
        preservation.verify_page(
            audit.request_route(target, "/api/trends?limit=50", baseline.https_host),
            before["legacy"])
    after = preservation.capture()
    preservation.require_legacy_safe(after)
    preservation.same_data(before, after)
    require(before["legacy"] == after["legacy"] and
            before["explore"] == after["explore"] and
            time.monotonic() - started < 30, "VISIBILITY_WINDOW_DRIFT")
    check_identity(baseline)
    return {"status": "PROTECTED_READ_ONLY_EVIDENCE_PASS",
            "image_store": image["image_store"], "runtime_image_id": image["runtime_image_id"],
            "stored_trends": before["tables"]["trends"]["count"],
            "legacy_visible": len(before["legacy"]),
            "candidate_policy_visible": len(before["explore"]),
            "deployment_ready": False, "deployment_authorized": False}


def main(argv=None):
    try:
        require((__import__("sys").argv[1:] if argv is None else argv) == [],
                "NO_EXTERNAL_ARGUMENTS")
        with deployment_lock(LOCK):
            baseline = records.baseline(records.read_record("baseline.json"))
            release = records.release_record(records.read_record("release.json"))
            result = collect(baseline, release)
    except Exception:
        print(json.dumps({"status": "HOLD_PROTECTED_CHECK",
                          "deployment_ready": False, "deployment_authorized": False}))
        return 2
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
