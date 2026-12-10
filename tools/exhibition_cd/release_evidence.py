"""CI/registry handoff evidence. This is not a server approval or attestation."""

import argparse
import json
import re
from pathlib import Path

from contract import Hold, Release

REPO = "Trend-Leader-capstoneProject/feature"
IMAGE = "ghcr.io/trend-leader-capstoneproject/trend-leader-backend"
CI_WORKFLOW_ID = 427728770
CI_JOBS = {"Backend / Ruff + pytest", "Frontend / TypeScript + Jest", "S0 / S1 isolated"}
MANIFEST_TYPES = {"application/vnd.oci.image.manifest.v1+json",
                  "application/vnd.docker.distribution.manifest.v2+json"}


def require(ok, code):
    if not ok:
        raise Hold(code)


def verify_ci(revision, run_id, run, jobs):
    require(re.fullmatch(r"[0-9a-f]{40}", revision) and type(run_id) is int
            and run_id > 0, "CI_INPUT_INVALID")
    require(run["id"] == run_id and run["workflow_id"] == CI_WORKFLOW_ID
            and run["path"] == ".github/workflows/ci.yml"
            and run["head_repository"]["full_name"] == REPO
            and run["event"] == "push" and run["head_branch"] == "dev"
            and run["head_sha"] == revision
            and run["status"] == "completed" and run["conclusion"] == "success"
            and type(run["run_attempt"]) is int and run["run_attempt"] > 0,
            "CI_RUN_MISMATCH")
    rows = jobs["jobs"]
    require(type(rows) is list and jobs["total_count"] == len(rows) == len(CI_JOBS)
            and {row["name"] for row in rows} == CI_JOBS, "CI_JOB_SET_MISMATCH")
    for row in rows:
        require(row["run_id"] == run_id and row["run_attempt"] == run["run_attempt"]
                and row["head_sha"] == revision and row["status"] == "completed"
                and row["conclusion"] == "success", "CI_JOB_MISMATCH")


def verify_local(revision, rows):
    require(type(rows) is list and len(rows) == 1, "LOCAL_IMAGE_COUNT")
    image = rows[0]
    require(image["Os"] == "linux" and image["Architecture"] == "amd64"
            and image["Config"]["Labels"]["org.opencontainers.image.revision"] == revision
            and image["Config"]["Labels"]["org.opencontainers.image.source"] ==
            "https://github.com/" + REPO
            and re.fullmatch(r"sha256:[0-9a-f]{64}", image["Id"]), "LOCAL_IMAGE_MISMATCH")
    return image["Id"]


def registry_digest(descriptor):
    require(descriptor["mediaType"] in MANIFEST_TYPES
            and re.fullmatch(r"sha256:[0-9a-f]{64}", descriptor["digest"]),
            "REGISTRY_MANIFEST_INVALID")
    return descriptor["digest"]


def manifest(revision, ci_run_id, release_run_id, local, descriptor, raw):
    image_id = verify_local(revision, local)
    digest = registry_digest(descriptor)
    require(raw["schemaVersion"] == 2 and raw["mediaType"] == descriptor["mediaType"]
            and raw["config"]["digest"] == image_id, "REGISTRY_CONFIG_MISMATCH")
    release = Release(revision, digest, image_id)
    require(type(ci_run_id) is int and ci_run_id > 0 and
            type(release_run_id) is int and release_run_id > 0, "RUN_ID_INVALID")
    return {"schema": "exhibition-release-v1", "repository": REPO,
            "revision": release.revision, "manifest_digest": release.manifest_digest,
            "image_id": release.image_id, "image_ref": IMAGE + "@" + digest,
            "platform": "linux/amd64", "ci_run_id": ci_run_id,
            "release_run_id": release_run_id, "deployment_authorized": False}


def load(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="mode", required=True)
    ci = sub.add_parser("ci")
    for name in ("revision", "run_id", "run", "jobs"):
        ci.add_argument(name)
    local = sub.add_parser("local")
    local.add_argument("revision")
    local.add_argument("image")
    digest = sub.add_parser("digest")
    digest.add_argument("descriptor")
    handoff = sub.add_parser("manifest")
    for name in ("revision", "ci_run_id", "release_run_id", "image", "descriptor", "raw"):
        handoff.add_argument(name)
    args = parser.parse_args(argv)
    try:
        if args.mode == "ci":
            verify_ci(args.revision, int(args.run_id), load(args.run), load(args.jobs))
            print("CI_EVIDENCE_PASS")
        elif args.mode == "local":
            print(verify_local(args.revision, load(args.image)))
        elif args.mode == "digest":
            print(registry_digest(load(args.descriptor)))
        else:
            print(json.dumps(manifest(args.revision, int(args.ci_run_id),
                                      int(args.release_run_id), load(args.image),
                                      load(args.descriptor), load(args.raw)), sort_keys=True))
    except Exception:
        print("HOLD_RELEASE_EVIDENCE")
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
