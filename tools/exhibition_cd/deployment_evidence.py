"""Private durable deployment proof. No raw DB rows or secret values."""

import json
import os
import stat
from pathlib import Path

from contract import Hold
from protected_records import digest, hex_value, unique
from preservation import TABLES, ROW_LIMIT

ROOT = Path("/var/lib/trend-leader/exhibition-cd")
JOURNALS = ROOT / "journals"
EVIDENCE = ROOT / "evidence"
MAX = 32768


def require(ok, code):
    if not ok:
        raise Hold(code)


def protected_directory(path):
    path = Path(path)
    require(os.geteuid() == 0 and path.is_absolute(), "ROOT_DIRECTORY_REQUIRED")
    for part in (*reversed(path.parents), path):
        info = part.lstat()
        require(stat.S_ISDIR(info.st_mode) and info.st_uid == 0
                and not info.st_mode & 0o022, "UNPROTECTED_STATE_ANCESTOR")
    require(not path.lstat().st_mode & 0o077, "UNPROTECTED_STATE_DIRECTORY")
    return path


def proof_path(deployment_id, kind):
    require(hex_value(deployment_id, 32) and kind in {"apply", "rollback"},
            "INVALID_PROOF_ID")
    return protected_directory(EVIDENCE) / (deployment_id + "-" + kind + ".json")


def write(deployment_id, kind, payload):
    path = proof_path(deployment_id, kind)
    body = json.dumps(payload, sort_keys=True, allow_nan=False).encode()
    require(0 < len(body) <= MAX, "PROOF_SIZE")
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "wb") as stream:
        stream.write(body)
        stream.flush()
        os.fsync(stream.fileno())
    fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def read(deployment_id, kind):
    path = proof_path(deployment_id, kind)
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        require(stat.S_ISREG(info.st_mode) and info.st_uid == os.geteuid()
                and not info.st_mode & 0o077 and info.st_nlink == 1
                and 0 < info.st_size <= MAX, "UNPROTECTED_PROOF")
        raw = stream.read(MAX + 1)
    require(len(raw) <= MAX, "PROOF_SIZE")
    return json.loads(raw, object_pairs_hook=unique)


def build(deployment_id, baseline_raw, release_raw, data, old):
    return {"schema": "exhibition-proof-v1", "deployment_id": deployment_id,
            "baseline_digest": digest(baseline_raw), "release_digest": digest(release_raw),
            "old_ids": {role: value["Id"] for role, value in old.items()},
            "tables": data["tables"]}


def validate(proof, deployment_id, baseline_raw, release_raw, old_ids):
    require(type(proof) is dict and set(proof) == {
        "schema", "deployment_id", "baseline_digest", "release_digest", "old_ids", "tables"}
        and proof["schema"] == "exhibition-proof-v1"
        and proof["deployment_id"] == deployment_id
        and proof["baseline_digest"] == digest(baseline_raw)
        and proof["release_digest"] == digest(release_raw)
        and proof["old_ids"] == old_ids, "PROOF_BINDING")
    tables = proof["tables"]
    require(type(tables) is dict and set(tables) == set(TABLES), "PROOF_TABLES")
    for value in tables.values():
        require(type(value) is dict and set(value) == {"count", "digest"}
                and type(value["count"]) is int and 0 <= value["count"] <= ROW_LIMIT
                and hex_value(value["digest"], 64), "PROOF_DIGEST")
    return proof
