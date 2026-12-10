"""Pure v2-derived staging verification; no container creation or mutation."""

import copy
import re

from contract import Hold, RELEASE_SOURCE, RuntimeIdentity, host_value_equal
from preflight import NAMES

PROFILE_VOLUME = "trend_leader_exhibition_profile_images"
PROFILE_TARGET = "/app/var/profile-images"


def require(ok, reason):
    if not ok:
        raise Hold(reason)


def endpoints(container):
    result = {}
    for name, value in container["NetworkSettings"]["Networks"].items():
        require(not any(value.get(key) for key in ("IPAMConfig", "Links", "DriverOpts")),
                "CUSTOM_NETWORK_UNSUPPORTED")
        result[name] = {"Aliases": value.get("Aliases"),
                        "GwPriority": value.get("GwPriority") or 0}
    return result


def mounts(container):
    return sorted((m["Type"], m.get("Name") or m["Source"], m["Destination"],
                   m["RW"], m.get("Propagation")) for m in container["Mounts"])


def verify_staged(old, new, identity, stage_name):
    """Full v2 runtime-equivalence check before starting a new container.

    Inputs must be trusted Engine inspect observations, never raw SSH payloads.
    Config values (including secrets) remain in memory; errors are fixed codes.
    """
    require(all(isinstance(c.get("Id"), str) and re.fullmatch(r"[0-9a-f]{64}", c["Id"])
                for c in (old, new)) and old["Id"] != new["Id"], "STAGE_IDENTITY")
    require(new["Name"] == "/" + stage_name and old["State"]["Running"] is True,
            "STAGE_NAME_OR_BASELINE")
    state = new["State"]
    require(state["Status"] == "created" and state["Running"] is False
            and state.get("StartedAt") == "0001-01-01T00:00:00Z"
            and type(new.get("RestartCount")) is int and new["RestartCount"] == 0,
            "STAGE_NOT_NEVER_STARTED")
    return verify_equivalent(old, new, identity)


def release_labels(old_labels, release):
    return {**(old_labels or {}),
            "org.opencontainers.image.revision": release.revision,
            "org.opencontainers.image.source": RELEASE_SOURCE}


def candidate_role(old):
    """The retained old container keeps its role after cutover."""
    name = old.get("Name", "")
    for role, base in NAMES.items():
        if name == "/" + base or (isinstance(name, str) and re.fullmatch(
                re.escape("/" + base) + r"-rollback-[0-9a-f]{32}", name)):
            return role
    raise Hold("UNSUPPORTED_BASELINE_ROLE")


def candidate_host_config(old):
    """Copy the baseline; only the exact Auth volume gains NoCopy=True."""
    role = candidate_role(old)
    host = copy.deepcopy(old["HostConfig"])
    if role == "reader":
        require(all(m.get("Type") == "bind" for m in old["Mounts"]),
                "UNSUPPORTED_READER_MOUNT")
        return host
    require(host.get("Binds") in (None, []) and host.get("VolumesFrom") in (None, []),
            "AUTH_MOUNT_DECLARATION_HOLD")
    runtime = old["Mounts"]
    require(type(runtime) is list and len(runtime) == 1 and
            runtime[0].get("Type") == "volume" and
            runtime[0].get("Name") == PROFILE_VOLUME and
            runtime[0].get("Destination") == PROFILE_TARGET and
            runtime[0].get("RW") is True, "AUTH_VOLUME_MISMATCH")
    declarations = host.get("Mounts")
    require(type(declarations) is list and len(declarations) == 1 and
            type(declarations[0]) is dict, "AUTH_MOUNT_DECLARATION_HOLD")
    mount = declarations[0]
    require(set(mount) <= {"Type", "Source", "Target", "ReadOnly", "VolumeOptions"}
            and mount.get("Type") == "volume" and mount.get("Source") == PROFILE_VOLUME
            and mount.get("Target") == PROFILE_TARGET
            and mount.get("ReadOnly", False) is False, "AUTH_MOUNT_DECLARATION_HOLD")
    options = mount.get("VolumeOptions", {})
    require(type(options) is dict and set(options) <= {"NoCopy"} and
            type(options.get("NoCopy", False)) is bool, "AUTH_VOLUME_OPTIONS_HOLD")
    mount["VolumeOptions"] = {"NoCopy": True}
    return host


def verify_equivalent(old, new, identity):
    """Compare configuration independent of the container lifecycle state."""
    require(type(identity) is RuntimeIdentity, "INVALID_RUNTIME_IDENTITY")
    require(new["Image"] == identity.runtime_image_id
            and new["Config"]["Image"] == identity.runtime_image_id, "STAGE_IMAGE_MISMATCH")
    release = identity.release
    a, b = old["Config"], new["Config"]
    for key in set(a) | set(b):
        if key in {"Image", "Labels"}:
            continue
        if key == "Env":
            require(isinstance(a.get(key), list) and isinstance(b.get(key), list)
                    and sorted(a[key]) == sorted(b[key]), "STAGE_ENV_MISMATCH")
        else:
            require(type(a.get(key)) is type(b.get(key)) and a.get(key) == b.get(key),
                    "STAGE_CONFIG_MISMATCH")
    expected = release_labels(a.get("Labels"), release)
    require(b.get("Labels") == expected, "STAGE_LABEL_MISMATCH")
    a, b = candidate_host_config(old), new["HostConfig"]
    require(all(host_value_equal(key, a.get(key), b.get(key)) for key in set(a) | set(b)),
            "STAGE_HOST_CONFIG_MISMATCH")
    require(mounts(old) == mounts(new), "STAGE_MOUNT_MISMATCH")
    require(endpoints(old) == endpoints(new), "STAGE_NETWORK_MISMATCH")
    return new["Id"]
