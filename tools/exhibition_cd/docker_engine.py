"""Restricted local Docker transport, derived from the archived v2 helper.

Not an entrypoint or authority. Only a future reviewed, protected caller may
bind IDs from validated preflight/recovery and call these methods under lock.
"""

import copy
import http.client
import json
import re
import socket
import subprocess
from urllib.parse import quote

from contract import Hold, Release
from cutover import ROLES, names
from gate import stable
from staging_contract import endpoints

DOCKER = ("/usr/bin/docker", "--host", "unix:///var/run/docker.sock")
SOCKET = "/var/run/docker.sock"
MAX_RESPONSE = 1024 * 1024


def require(ok, code):
    if not ok:
        raise Hold(code)


def valid_id(value):
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value) is not None


def command(*args, timeout=45):
    try:
        result = subprocess.run([*DOCKER, *args], capture_output=True, text=True,
                                timeout=timeout, check=False,
                                env={"PATH": "/usr/bin:/bin", "HOME": "/nonexistent",
                                     "LANG": "C.UTF-8"})
        require(result.returncode == 0, "ENGINE_COMMAND_FAILED")
        return result.stdout
    except Exception:
        raise Hold("ENGINE_COMMAND_FAILED") from None


class UnixHTTP(http.client.HTTPConnection):
    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect(SOCKET)


def create_payload(old, release):
    require(type(release) is Release, "INVALID_RELEASE")
    config = copy.deepcopy(old["Config"])
    require(not {"HostConfig", "NetworkingConfig"} & set(config), "INVALID_CONFIG")
    config["Image"] = release.image_id
    config["Labels"] = {**(config.get("Labels") or {}),
                        "org.opencontainers.image.revision": release.revision}
    config["HostConfig"] = copy.deepcopy(old["HostConfig"])
    config["NetworkingConfig"] = {"EndpointsConfig": endpoints(old)}
    return config


def engine_create(version, stage, payload):
    require(isinstance(version, str) and re.fullmatch(r"1\.[0-9]{1,3}", version),
            "ENGINE_VERSION_INVALID")
    conn = UnixHTTP("localhost", timeout=60)
    try:
        conn.request("POST", "/v" + version + "/containers/create?name=" +
                     quote(stage, safe=""), body=json.dumps(payload).encode(),
                     headers={"Content-Type": "application/json"})
        response = conn.getresponse()
        raw = response.read(MAX_RESPONSE + 1)
        require(response.status == 201 and len(raw) <= MAX_RESPONSE, "ENGINE_CREATE_HOLD")
        result = json.loads(raw)
        require(valid_id(result.get("Id")) and not result.get("Warnings"),
                "ENGINE_CREATE_HOLD")
        return result["Id"]
    except Exception:
        # Timeout, warning or malformed response can mean creation happened.
        # Never retry and never include payload, response or raw error.
        raise Hold("ENGINE_CREATE_OUTCOME_UNCERTAIN") from None
    finally:
        conn.close()


class DockerEngine:
    def __init__(self, deployment_id):
        require(isinstance(deployment_id, str) and
                re.fullmatch(r"[0-9a-f]{32}", deployment_id), "INVALID_DEPLOYMENT_ID")
        self.deployment_id = deployment_id
        self.allowed = {role: set(names(role, deployment_id)) for role in ROLES}
        self.bound = {}

    def _inspect(self, ref):
        try:
            rows = json.loads(command("container", "inspect", ref))
            require(isinstance(rows, list) and len(rows) == 1 and
                    valid_id(rows[0].get("Id")), "ENGINE_INSPECT_HOLD")
            return rows[0]
        except Exception:
            raise Hold("ENGINE_INSPECT_HOLD") from None

    def bind(self, role, cid):
        """Bind a verified old/staged ID; no claim of release authorization."""
        require(role in ROLES and valid_id(cid), "INVALID_BINDING")
        require(cid not in self.bound or self.bound[cid] == role, "CROSS_ROLE_ID")
        require(sum(value == role for key, value in self.bound.items()
                    if key != cid) < 2, "TOO_MANY_ROLE_IDS")
        value = self._inspect(cid)
        require(value["Id"] == cid and value["Name"][1:] in self.allowed[role],
                "BINDING_MISMATCH")
        self.bound[cid] = role
        return value

    def inspect(self, ref):
        if valid_id(ref):
            require(ref in self.bound, "UNBOUND_CONTAINER")
            value = self._inspect(ref)
            require(value["Id"] == ref and value["Name"][1:] in self.allowed[self.bound[ref]],
                    "BOUND_IDENTITY_DRIFT")
            return value
        require(isinstance(ref, str) and any(ref in choices for choices in self.allowed.values()),
                "UNAPPROVED_CONTAINER_NAME")
        value = self._inspect(ref)
        require(value["Name"] == "/" + ref, "NAME_DRIFT")
        return value

    def list_names(self):
        return command("ps", "-a", "--format", "{{.Names}}").splitlines()

    def create(self, stage, old, release):
        role = self.bound.get(old["Id"])
        require(role in ROLES and stage == names(role, self.deployment_id)[1],
                "UNAPPROVED_STAGE")
        require(stable(old, self.inspect(old["Id"])) and stage not in self.list_names(),
                "CREATE_BASELINE_DRIFT")
        version = command("version", "--format", "{{.Server.APIVersion}}").strip()
        cid = engine_create(version, stage, create_payload(old, release))
        require(cid not in self.bound, "DUPLICATE_CREATED_ID")
        self.bind(role, cid)
        return cid

    def stop(self, cid):
        require(valid_id(cid) and cid in self.bound, "UNBOUND_CONTAINER")
        self.inspect(cid)
        command("stop", "--time", "30", cid, timeout=60)

    def start(self, cid):
        require(valid_id(cid) and cid in self.bound, "UNBOUND_CONTAINER")
        value = self.inspect(cid)
        require(value["Name"] == "/" + names(self.bound[cid], self.deployment_id)[0],
                "START_NAME_MISMATCH")
        command("start", cid)

    def rename(self, cid, target):
        require(valid_id(cid) and cid in self.bound, "UNBOUND_CONTAINER")
        value = self.inspect(cid)
        require(target in self.allowed[self.bound[cid]] and
                value["State"]["Running"] is False and target not in self.list_names(),
                "RENAME_STATE_MISMATCH")
        command("rename", cid, target)
