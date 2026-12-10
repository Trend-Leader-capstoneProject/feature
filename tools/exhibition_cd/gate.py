"""Compose existing read-only checks; never authorize or perform deployment."""

import argparse
import json
import re
from types import SimpleNamespace


class GateHold(ValueError):
    pass


def require(ok, code):
    if not ok:
        raise GateHold(code)


def snapshot(inventory, name):
    container = inventory.inspect("container", name)
    require(re.fullmatch(r"[0-9a-f]{64}", container["Id"]), "INVALID_CONTAINER_ID")
    require(container["State"]["Running"] is True, "CONTAINER_NOT_RUNNING")
    return container


def stable(before, after):
    """Compare execution/configuration in memory only, including secret env values."""
    return all(before[key] == after[key] for key in (
        "Id", "Image", "Config", "HostConfig", "Mounts", "NetworkSettings"
    )) and before["State"]["StartedAt"] == after["State"]["StartedAt"]


def collect(mode, baseline, release, inventory, audit):
    """Inputs are trusted operator values, not a release approval or SSH request."""
    require(mode in {"check", "verify"}, "INVALID_MODE")
    identity = audit.resolve_local_image(inventory, release)
    expected_image = baseline.image if mode == "check" else identity.runtime_image_id
    args = SimpleNamespace(image=expected_image,
                           reader_fingerprint=baseline.reader_fingerprint,
                           auth_fingerprint=baseline.auth_fingerprint)
    before = {role: snapshot(inventory, name)
              for role, name in inventory.NAMES.items()}
    inventory.check(args)
    audit.verify_reader_sources(before["reader"], baseline.reader_sources)
    audit.check_service_evidence(baseline.https_host)
    inventory.check(args)
    for role, name in inventory.NAMES.items():
        after = snapshot(inventory, name)
        require(stable(before[role], after), "RUNTIME_DRIFT_" + role.upper())
    require(audit.resolve_local_image(inventory, release) == identity, "IMAGE_IDENTITY_DRIFT")
    return {"status": "READ_ONLY_EVIDENCE_PASS", "mode": mode,
            "image_store": identity.store, "runtime_image_id": identity.runtime_image_id,
            "deployment_ready": False, "release_authorized": False}


def main(argv=None):
    # Local trusted checkout only: no sudo wrapper or remote entrypoint.
    import audit
    import preflight
    from contract import Release

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["check", "verify"])
    parser.add_argument("--baseline", required=True)
    parser.add_argument("--revision", required=True)
    parser.add_argument("--manifest-digest", required=True)
    parser.add_argument("--image-id", required=True)
    args = parser.parse_args(argv)
    try:
        with open(args.baseline, encoding="utf-8") as stream:
            raw = json.load(stream)
        require(isinstance(raw, dict) and set(raw) == {
            "image", "reader_fingerprint", "auth_fingerprint",
            "reader_sources", "https_host"
        }, "INVALID_BASELINE")
        baseline = SimpleNamespace(**raw)
        result = collect(args.mode, baseline, Release(
            args.revision, args.manifest_digest, args.image_id
        ), preflight, audit)
    except Exception:
        # Never surface inspect data, SQL errors, credential paths or response bodies.
        print(json.dumps({"status": "HOLD", "reason": "EVIDENCE_UNAVAILABLE",
                          "deployment_ready": False, "release_authorized": False}))
        return 2
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
