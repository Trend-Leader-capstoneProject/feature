"""Read-only Docker runtime inventory gate; no apply or remote entrypoint."""

import argparse
import hashlib
import json
import re
import subprocess

from contract import Hold

NAMES = {
    "reader": "trend-leader-exhibition-reader-api",
    "auth": "trend-leader-exhibition-auth-api",
}
DB = "trend-leader-exhibition-db"
NET = "trend-leader-exhibition-db_net"
PROXY = "trend-leader-caddy-probe_default"
HOST_KEYS = (
    "ReadonlyRootfs", "CapDrop", "SecurityOpt", "Memory", "MemorySwap",
    "PidsLimit", "Tmpfs", "RestartPolicy", "NetworkMode",
)
BASE_KEYS = {"PATH", "LANG", "GPG_KEY", "PYTHON_SHA256", "PYTHON_VERSION"}


def require(condition, reason):
    if not condition:
        raise Hold(reason)


def fingerprint(container):
    """Same configuration fingerprint as the archived v2 helper."""
    config, host = container["Config"], container["HostConfig"]
    value = {
        "command": config.get("Cmd"),
        "entrypoint": config.get("Entrypoint"),
        "env_keys": sorted(
            entry.split("=", 1)[0] for entry in config["Env"]
            if entry.split("=", 1)[0] not in BASE_KEYS
        ),
        "host": {key: host.get(key) for key in HOST_KEYS},
    }
    return hashlib.sha256(json.dumps(
        value, sort_keys=True, separators=(",", ":")
    ).encode()).hexdigest()


def validate_runtime(role, container, expected_image, expected_fingerprint):
    require(role in NAMES, "UNKNOWN_ROLE")
    require(container["Name"] == "/" + NAMES[role], "NAME_MISMATCH")
    require(container["Image"] == expected_image, "IMAGE_MISMATCH")
    require(container["State"]["Running"] is True, "NOT_RUNNING")
    host = container["HostConfig"]
    require(host["ReadonlyRootfs"] is True and host["CapDrop"] == ["ALL"]
            and host["Privileged"] is False and not host.get("PortBindings")
            and not host.get("AutoRemove"), "SECURITY_MISMATCH")
    require(fingerprint(container) == expected_fingerprint, "FINGERPRINT_MISMATCH")
    require(not (container["Config"].get("Labels") or {}).get(
        "com.docker.compose.project"), "COMPOSE_MANAGED")
    networks = container["NetworkSettings"]["Networks"]
    require(set(networks) == {NET, PROXY}, "NETWORK_MISMATCH")
    alias = "trend-leader-reader-api" if role == "reader" else NAMES[role]
    require(alias in (networks[PROXY].get("Aliases") or []), "ALIAS_MISMATCH")
    for network in networks.values():
        require(not any(network.get(key) for key in (
            "IPAMConfig", "Links", "DriverOpts")), "CUSTOM_NETWORK")
    mounts = container["Mounts"]
    if role == "reader":
        expected = {"/run/secrets/api_jwt_secret", "/run/secrets/reader_password"}
        require(len(mounts) == 2 and {m["Destination"] for m in mounts} == expected
                and all(m["Type"] == "bind" and m["RW"] is False for m in mounts),
                "READER_MOUNTS_MISMATCH")
    else:
        require(len(mounts) == 1 and mounts[0]["Type"] == "volume"
                and mounts[0]["Name"] == "trend_leader_exhibition_profile_images"
                and mounts[0]["Destination"] == "/app/var/profile-images"
                and mounts[0]["RW"] is True, "AUTH_VOLUME_MISMATCH")


def read_command(args):
    result = subprocess.run(args, capture_output=True, text=True, timeout=20,
                            check=False)
    require(result.returncode == 0, "READ_COMMAND_FAILED")
    return result.stdout


def inspect(kind, name):
    return json.loads(read_command([
        "/usr/bin/docker", "--host", "unix:///var/run/docker.sock",
        kind, "inspect", name,
    ]))[0]


def check(args):
    require(re.fullmatch(r"sha256:[0-9a-f]{64}", args.image), "INVALID_IMAGE")
    for value in (args.reader_fingerprint, args.auth_fingerprint):
        require(re.fullmatch(r"[0-9a-f]{64}", value), "INVALID_FINGERPRINT")
    for role, name in NAMES.items():
        validate_runtime(role, inspect("container", name), args.image,
                         getattr(args, role + "_fingerprint"))
    require(inspect("container", DB)["State"]["Health"]["Status"] == "healthy",
            "DB_NOT_HEALTHY")
    require(inspect("network", NET)["Internal"] is True, "DB_NETWORK_NOT_INTERNAL")
    for unit, expected in (
        ("trend-leader-auto-supply.timer", {"ActiveState": "inactive",
                                             "UnitFileState": "disabled"}),
        ("trend-leader-auto-supply.service", {"ActiveState": "inactive"}),
    ):
        command = ["/usr/bin/systemctl", "show", unit, "--no-pager"]
        for key in expected:
            command.extend(["-p", key])
        actual = dict(line.split("=", 1) for line in
                      read_command(command).splitlines() if "=" in line)
        require(actual == expected, "SUPPLY_NOT_INACTIVE")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["check"])
    parser.add_argument("--image", required=True)
    parser.add_argument("--reader-fingerprint", required=True)
    parser.add_argument("--auth-fingerprint", required=True)
    args = parser.parse_args(argv)
    try:
        check(args)
    except Hold as exc:
        print(json.dumps({"status": "HOLD", "reason": str(exc)}))
        return 2
    except Exception:
        print(json.dumps({"status": "HOLD", "reason": "INVENTORY_UNAVAILABLE"}))
        return 2
    print(json.dumps({"status": "RUNTIME_INVENTORY_PASS",
                      "deployment_ready": False}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
