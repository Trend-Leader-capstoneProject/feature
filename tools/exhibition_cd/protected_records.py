"""Root-provisioned local B-1 records; no provisioning or deployment CLI."""

import hashlib
import json
import os
import re
import stat
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

from contract import Hold, Release
from release_evidence import IMAGE, REPO

ROOT = Path("/etc/trend-leader/exhibition-cd")
FILES = {"baseline.json", "release.json", "approval.json"}
MAX_RECORD = 16384


def require(ok, reason):
    if not ok:
        raise Hold(reason)


def hex_value(value, length):
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{%d}" % length, value) is not None


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                                     separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def unique(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result, "DUPLICATE_RECORD_KEY")
        result[key] = value
    return result


def read_record(name):
    """Fixed paths only. Every ancestor must be root-owned and non-writable
    to non-root; the record itself is a private regular file. Root is the
    trusted existing operator, not a newly delegated remote principal.
    """
    require(os.geteuid() == 0 and name in FILES, "ROOT_RECORD_REQUIRED")
    for path in (*reversed(ROOT.parents), ROOT):
        info = path.lstat()
        require(stat.S_ISDIR(info.st_mode) and info.st_uid == 0
                and not info.st_mode & 0o022, "UNPROTECTED_RECORD_PATH")
    path = ROOT / name
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        require(stat.S_ISREG(info.st_mode) and info.st_uid == 0
                and not info.st_mode & 0o077 and info.st_nlink == 1
                and 0 < info.st_size <= MAX_RECORD, "UNPROTECTED_RECORD")
        raw = stream.read(MAX_RECORD + 1)
    require(len(raw) <= MAX_RECORD, "RECORD_TOO_LARGE")
    return json.loads(raw, object_pairs_hook=unique)


def baseline(raw):
    fields = {"schema", "machine_id", "image", "reader_id", "auth_id", "db_id",
              "reader_fingerprint", "auth_fingerprint", "reader_sources",
              "https_host", "db_volume"}
    require(type(raw) is dict and set(raw) == fields
            and raw["schema"] == "exhibition-baseline-v1", "BASELINE_FIELDS")
    require(hex_value(raw["machine_id"], 32) and
            all(hex_value(raw[key], 64) for key in (
                "reader_id", "auth_id", "db_id", "reader_fingerprint", "auth_fingerprint"))
            and len({raw["reader_id"], raw["auth_id"], raw["db_id"]}) == 3
            and isinstance(raw["image"], str) and
            re.fullmatch(r"sha256:[0-9a-f]{64}", raw["image"]), "BASELINE_IDENTITY")
    require(raw["https_host"] == "trend-leader-demo.duckdns.org"
            and raw["db_volume"] == "trend_leader_exhibition_db",
            "BASELINE_TARGET")
    paths = raw["reader_sources"]
    require(type(paths) is dict and set(paths) == {
        "/run/secrets/api_jwt_secret", "/run/secrets/reader_password"}
        and all(isinstance(p, str) and p.startswith("/etc/trend-leader/secrets/")
                and Path(p).is_absolute() and ".." not in Path(p).parts
                for p in paths.values()) and len(set(paths.values())) == 2,
        "BASELINE_READER_MOUNTS")
    return SimpleNamespace(**raw)


def release_record(raw):
    fields = {"schema", "repository", "revision", "manifest_digest", "image_id",
              "image_ref", "platform", "ci_run_id", "release_run_id",
              "deployment_authorized"}
    require(type(raw) is dict and set(raw) == fields
            and raw["schema"] == "exhibition-release-v1"
            and raw["repository"] == REPO and raw["platform"] == "linux/amd64"
            and raw["deployment_authorized"] is False
            and all(type(raw[key]) is int and raw[key] > 0
                    for key in ("ci_run_id", "release_run_id")), "RELEASE_RECORD_FIELDS")
    release = Release(raw["revision"], raw["manifest_digest"], raw["image_id"])
    require(raw["image_ref"] == IMAGE + "@" + release.manifest_digest, "RELEASE_REF")
    return release


def utc(value):
    require(isinstance(value, str), "APPROVAL_TIME")
    result = datetime.fromisoformat(value)
    require(result.utcoffset() is not None, "APPROVAL_TIME")
    return result.astimezone(timezone.utc)


def verify_approval(raw, *, baseline_raw, release_raw, deployment_id, action, now):
    """A root-created explicit decision, not self-authorization by release JSON.

    The operator must independently review CI/release-run provenance, actual
    CD-04 evidence and approval scope before provisioning this record.
    """
    require(type(raw) is dict and set(raw) == {
        "schema", "baseline_digest", "release_digest", "deployment_id", "action",
        "approved_at", "expires_at", "approved_by", "review_ref"
    } and raw["schema"] == "exhibition-approval-v1", "APPROVAL_FIELDS")
    require(hex_value(deployment_id, 32) and raw["deployment_id"] == deployment_id
            and action in {"apply", "rollback"} and raw["action"] == action
            and raw["baseline_digest"] == digest(baseline_raw)
            and raw["release_digest"] == digest(release_raw), "APPROVAL_BINDING")
    require(all(isinstance(raw[k], str) and 0 < len(raw[k]) <= 160
                and raw[k].isprintable() for k in ("approved_by", "review_ref")),
            "APPROVAL_REFERENCE")
    start, end = utc(raw["approved_at"]), utc(raw["expires_at"])
    require(isinstance(now, datetime) and now.utcoffset() is not None
            and start <= now < end and 0 < (end - start).total_seconds() <= 3600,
            "APPROVAL_EXPIRED")
    return True
