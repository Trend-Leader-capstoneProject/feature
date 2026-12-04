"""Read-only API and direct DB grant evidence; not deployment authorization."""

import inspect
import json
import re
import subprocess

from contract import RELEASE_SOURCE, RuntimeIdentity

DB = "trend_leader_exhibition"
REVISION = "d3a9f27c6b41"
ROLES = {role: "tl_exhibition_" + role for role in ("auth", "reader")}
NAMES = {role: "trend-leader-exhibition-" + role + "-api" for role in ROLES}
READ_TABLES = {"trends", "trend_category_map", "trend_sources", "categories",
               "trend_related_articles"}
AUTH_WRITE_TABLES = {"auth_refresh_tokens", "profile_image_cleanup_jobs",
                     "user_interest_categories", "auth_sessions", "user_profiles",
                     "users"}


class AuditHold(ValueError):
    pass


def require(ok, code):
    if not ok:
        raise AuditHold(code)


def grants_ok(role, rows):
    """Exact direct grant scopes; reject unknown syntax and grant delegation."""
    if role not in ROLES or not isinstance(rows, list):
        return False
    user = re.escape(ROLES[role])
    grantee = rf"(?:`{user}`|'{user}')@(?:`%`|'%')"
    suffix = (r"(?: IDENTIFIED BY PASSWORD '[^']*'|"
              r" IDENTIFIED VIA mysql_native_password USING '[^']*')?")
    expected = {"GRANT USAGE ON *.*"}
    if role == "reader":
        expected |= {f"GRANT SELECT ON `{DB}`.`{t}`" for t in READ_TABLES}
    else:
        expected.add(f"GRANT SELECT ON `{DB}`.*")
        expected |= {f"GRANT INSERT, UPDATE, DELETE ON `{DB}`.`{t}`"
                     for t in AUTH_WRITE_TABLES}
    actual = set()
    for row in rows:
        if not isinstance(row, str):
            return False
        scope, sep, tail = row.partition(" TO ")
        extra = suffix if scope == "GRANT USAGE ON *.*" else ""
        if not sep or not re.fullmatch(grantee + extra, tail):
            return False
        if scope in actual:
            return False
        actual.add(scope)
    return actual == expected


# Runs only inside an existing API container, with the PID 1 environment.
# No credentials, grant text, DB contents or exception text cross stdout.
DB_PROBE = r'''
import os
from pathlib import Path

try:
    role = __import__("sys").argv[1]
    env = dict(os.fsdecode(kv).split("=", 1) for kv in
               Path("/proc/1/environ").read_bytes().split(b"\0") if b"=" in kv)
    if not env.get("JWT_SECRET_KEY"):
        raise ValueError()
    os.environ.clear()
    os.environ.update(env)
    from sqlalchemy import text
    from app.db.session import engine
    try:
        with engine.connect() as conn:
            db, user, active_role = conn.execute(text(
                "SELECT DATABASE(), CURRENT_USER(), CURRENT_ROLE()"
            )).one()
            require(db == DB, "DB_IDENTITY")
            require(user == ROLES[role] + "@%", "DB_USER")
            require(active_role is None, "DB_ROLE")
            grants = [row[0] for row in conn.execute(text("SHOW GRANTS"))]
            require(grants_ok(role, grants), "DB_GRANTS")
            try:
                revisions = conn.execute(text(
                    "SELECT version_num FROM alembic_version"
                )).scalars().all()
            except Exception as exc:
                args = getattr(getattr(exc, "orig", None), "args", ())
                if role != "reader" or not args or args[0] != 1142:
                    raise
            else:
                require(role == "auth" and revisions == [REVISION], "DB_REVISION")
    finally:
        engine.dispose()
    print("DB_DIRECT_GRANTS_PASS")
except Exception:
    raise SystemExit(2)
'''


def run_fixed(args):
    return subprocess.run(args, capture_output=True, text=True, timeout=25,
                          check=False)


def audit_database(role):
    """Compose a fixed probe from reviewed functions; no arbitrary source input."""
    require(role in NAMES, "UNKNOWN_ROLE")
    constants = {"DB": DB, "REVISION": REVISION, "ROLES": ROLES,
                 "READ_TABLES": READ_TABLES, "AUTH_WRITE_TABLES": AUTH_WRITE_TABLES}
    source = "import re\n" + "\n".join(
        f"{key} = {value!r}" for key, value in constants.items()
    ) + "\n\n" + "\n\n".join(inspect.getsource(obj) for obj in (
        AuditHold, require, grants_ok
    )) + "\n" + DB_PROBE
    result = run_fixed(["/usr/bin/docker", "--host", "unix:///var/run/docker.sock",
                        "exec", NAMES[role], "python", "-B", "-c", source, role])
    require(result.returncode == 0 and result.stdout.strip() ==
            "DB_DIRECT_GRANTS_PASS", "DB_AUDIT_HOLD_" + role.upper())


def success_data(status, body):
    require(status == 200 and isinstance(body, dict) and
            body.get("success") is True and body.get("statusCode") == 200 and
            isinstance(body.get("data"), dict), "HTTP_RESPONSE_MISMATCH")
    return body["data"]


def verify_routes(request):
    """request(target, path) returns (HTTP status, parsed body). GET only."""
    for role in NAMES:
        data = success_data(*request(role, "/api/health"))
        require(data.get("status") == "healthy", "HEALTH_MISMATCH")
        data = success_data(*request(role, "/api/health/ready"))
        require(data.get("status") == "ready" and
                data.get("database") == "available", "READY_MISMATCH")
    for target in ("reader", "https"):
        data = success_data(*request(target, "/api/categories"))
        require(isinstance(data.get("categories"), list), "CATEGORY_SHAPE")
        data = success_data(*request(target, "/api/trends?limit=50"))
        items = data.get("items")
        require(isinstance(items, list) and len(items) <= 50 and
                type(data.get("has_next")) is bool and "next_cursor" in data and
                (data.get("next_cursor") is None or
                 isinstance(data.get("next_cursor"), str)), "TREND_PAGE_SHAPE")
        ids = set()
        for item in items:
            require(isinstance(item, dict) and type(item.get("trend_id")) is int
                    and item["trend_id"] > 0 and item["trend_id"] not in ids
                    and isinstance(item.get("title"), str)
                    and isinstance(item.get("related_articles"), list)
                    and len(item["related_articles"]) <= 2, "TREND_ITEM_SHAPE")
            ids.add(item["trend_id"])
    for target in ("auth", "https"):
        require(request(target, "/api/trends/personalized")[0] == 401,
                "ANONYMOUS_AUTH_GATE")


def image_store(info):
    """Recognize only the supported Engine storage configurations."""
    require(type(info) is dict and type(info.get("DriverStatus")) is list,
            "IMAGE_STORE_UNSUPPORTED")
    rows = info["DriverStatus"]
    require(all(type(row) is list and len(row) == 2 and
                all(type(value) is str for value in row) for row in rows),
            "IMAGE_STORE_UNSUPPORTED")
    markers = [value for key, value in rows if key == "driver-type"]
    if info.get("Driver") == "overlayfs" and markers == ["io.containerd.snapshotter.v1"]:
        return "containerd"
    if info.get("Driver") == "overlay2" and not markers and rows:
        return "classic"
    raise AuditHold("IMAGE_STORE_UNSUPPORTED")


def verify_local_image(image, release, store):
    """Validate host identity; config-to-manifest link comes from release evidence."""
    identity = RuntimeIdentity(release, store)
    require(image.get("Id") == identity.runtime_image_id, "IMAGE_ID_MISMATCH")
    digests = image.get("RepoDigests")
    require(type(digests) is list and all(type(value) is str for value in digests)
            and release.image_ref in digests, "MANIFEST_MISMATCH")
    require(image.get("Os") == "linux" and image.get("Architecture") == "amd64",
            "IMAGE_PLATFORM_MISMATCH")
    labels = (image.get("Config") or {}).get("Labels") or {}
    require(labels.get("org.opencontainers.image.revision") == release.revision,
            "IMAGE_REVISION_MISMATCH")
    require(labels.get("org.opencontainers.image.source") == RELEASE_SOURCE,
            "IMAGE_SOURCE_MISMATCH")
    return identity


def resolve_local_image(inventory, release):
    """Inspect immutable repo digest and exact ID on the fixed local daemon."""
    def store():
        return image_store(json.loads(inventory.read_command([
            "/usr/bin/docker", "--host", "unix:///var/run/docker.sock",
            "info", "--format", '{"Driver":{{json .Driver}},"DriverStatus":{{json .DriverStatus}}}',
        ])))

    observed_store = store()
    identity = verify_local_image(inventory.inspect("image", release.image_ref),
                                  release, observed_store)
    require(verify_local_image(inventory.inspect("image", identity.runtime_image_id),
                               release, observed_store) == identity,
            "IMAGE_IDENTITY_DRIFT")
    require(store() == observed_store, "IMAGE_STORE_DRIFT")
    return identity


def verify_reader_sources(container, expected):
    """Expected source paths must come from the protected operator baseline."""
    destinations = {"/run/secrets/api_jwt_secret", "/run/secrets/reader_password"}
    require(set(expected) == destinations and all(
        isinstance(path, str) and path.startswith("/") for path in expected.values()
    ), "INVALID_MOUNT_BASELINE")
    mounts = container["Mounts"]
    require(len(mounts) == 2 and all(m.get("Type") == "bind" and
            m.get("RW") is False for m in mounts), "READER_MOUNT_TYPE")
    require({m["Destination"]: m["Source"] for m in mounts} == expected,
            "READER_SOURCE_MISMATCH")


# A fixed transport for the verified GET routes; never follow redirects.
HTTP_PROBE = r'''
import json
import sys
import urllib.error
import urllib.request

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None

try:
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    request = urllib.request.Request(sys.argv[1], headers={"Accept": "application/json"})
    try:
        with opener.open(request, timeout=5) as response:
            raw = response.read(2 * 1024 * 1024 + 1)
            if len(raw) > 2 * 1024 * 1024:
                raise ValueError()
            print(json.dumps([response.status, json.loads(raw)]))
    except urllib.error.HTTPError as exc:
        print(json.dumps([exc.code, None]))
        exc.close()
except Exception:
    raise SystemExit(2)
'''

PATHS = {"/api/health", "/api/health/ready", "/api/categories",
         "/api/trends?limit=50", "/api/trends/personalized"}


def request_route(target, path, https_host):
    """For trusted local operators only, not a privileged remote entrypoint."""
    import json
    import sys

    require(path in PATHS, "UNAPPROVED_HTTP_PATH")
    if target in NAMES:
        cmd = ["/usr/bin/docker", "--host", "unix:///var/run/docker.sock",
               "exec", NAMES[target], "python", "-B", "-c", HTTP_PROBE,
               "http://127.0.0.1:8000" + path]
    else:
        require(target == "https" and isinstance(https_host, str) and
                re.fullmatch(r"[a-zA-Z0-9](?:[a-zA-Z0-9-]*[a-zA-Z0-9])?"
                             r"(?:\.[a-zA-Z0-9](?:[a-zA-Z0-9-]*[a-zA-Z0-9])?)+",
                             https_host), "INVALID_HTTPS_TARGET")
        cmd = [sys.executable, "-B", "-c", HTTP_PROBE,
               "https://" + https_host + path]
    result = run_fixed(cmd)
    require(result.returncode == 0, "HTTP_TRANSPORT_HOLD")
    try:
        status, body = json.loads(result.stdout)
        require(type(status) is int and 100 <= status <= 599, "HTTP_STATUS_INVALID")
    except (TypeError, ValueError):
        raise AuditHold("HTTP_TRANSPORT_INVALID") from None
    return status, body


def check_service_evidence(https_host):
    """Read-only service evidence only, not the complete preflight gate."""
    for role in NAMES:
        audit_database(role)
    verify_routes(lambda target, path: request_route(target, path, https_host))
