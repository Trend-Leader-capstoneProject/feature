import unittest
from types import SimpleNamespace
from unittest.mock import patch

import audit as a


def grants(role):
    tail = " TO `" + a.ROLES[role] + "`@`%`"
    rows = ["GRANT USAGE ON *.*" + tail + " IDENTIFIED BY PASSWORD 'synthetic'"]
    if role == "reader":
        rows += [f"GRANT SELECT ON `{a.DB}`.`{t}`" + tail for t in a.READ_TABLES]
    else:
        rows += [f"GRANT SELECT ON `{a.DB}`.*" + tail]
        rows += [f"GRANT INSERT, UPDATE, DELETE ON `{a.DB}`.`{t}`" + tail
                 for t in a.AUTH_WRITE_TABLES]
    return rows


def response(target, path):
    if path == "/api/trends/personalized":
        return 401, {}
    if path == "/api/health":
        data = {"status": "healthy"}
    elif path == "/api/health/ready":
        data = {"status": "ready", "database": "available"}
    elif path == "/api/categories":
        data = {"categories": []}
    else:
        data = {"items": [{"trend_id": 1, "title": "topic", "related_articles": [{}]}],
                "has_next": False, "next_cursor": None}
    return 200, {"success": True, "statusCode": 200, "data": data}


class AuditTests(unittest.TestCase):
    def test_direct_grants(self):
        for role in a.ROLES:
            self.assertTrue(a.grants_ok(role, grants(role)))
            self.assertFalse(a.grants_ok(role, grants(role)[:-1]))

    def test_extra_privileges(self):
        rows = grants("reader")
        for extra in ("GRANT SELECT ON `trend_leader_exhibition`.* TO `tl_exhibition_reader`@`%`",
                      "GRANT role_name TO `tl_exhibition_reader`@`%`"):
            self.assertFalse(a.grants_ok("reader", rows + [extra]))
        self.assertFalse(a.grants_ok("reader", rows + [rows[-1]]))
        self.assertFalse(a.grants_ok("reader", rows[:-1] + [rows[-1] + " WITH GRANT OPTION"]))
        self.assertFalse(a.grants_ok("reader", [r.replace("`%`", "`localhost`") for r in rows]))

    def test_probe_fixed_command(self):
        with patch.object(a, "run_fixed", return_value=SimpleNamespace(
            returncode=0, stdout="DB_DIRECT_GRANTS_PASS\n"
        )) as run:
            a.audit_database("reader")
        cmd = run.call_args.args[0]
        self.assertEqual(cmd[:7], ["/usr/bin/docker", "--host", "unix:///var/run/docker.sock",
                                  "exec", a.NAMES["reader"], "python", "-B"])
        compile(cmd[8], "<probe>", "exec")
        self.assertEqual(cmd[-1], "reader")

    def test_probe_failure_is_sanitized(self):
        with patch.object(a, "run_fixed", return_value=SimpleNamespace(
            returncode=2, stdout="unexpected secret"
        )), self.assertRaisesRegex(a.AuditHold, "^DB_AUDIT_HOLD_READER$"):
            a.audit_database("reader")

    def test_routes(self):
        with patch("test_audit.response", wraps=response) as request:
            a.verify_routes(request)
        self.assertIn(("auth", "/api/health/ready"), [c.args for c in request.call_args_list])
        self.assertIn(("reader", "/api/health/ready"), [c.args for c in request.call_args_list])
        self.assertNotIn(("https", "/api/health"), [c.args for c in request.call_args_list])

    def test_legacy_health_cannot_hide_reader_failure(self):
        def fail(target, path):
            return (503, {}) if (target, path) == ("reader", "/api/health/ready") else response(target, path)
        with self.assertRaises(a.AuditHold):
            a.verify_routes(fail)

    def test_anonymous_gate(self):
        def fail(target, path):
            return (200, {}) if (target, path) == ("https", "/api/trends/personalized") else response(target, path)
        with self.assertRaisesRegex(a.AuditHold, "ANONYMOUS_AUTH_GATE"):
            a.verify_routes(fail)

    def test_page_shape(self):
        def fail(target, path):
            status, body = response(target, path)
            if path == "/api/trends?limit=50":
                body["data"]["items"] *= 2
            return status, body
        with self.assertRaisesRegex(a.AuditHold, "TREND_ITEM_SHAPE"):
            a.verify_routes(fail)

    def test_image_identity(self):
        from contract import Release
        r = Release("c" * 40, "sha256:" + "b" * 64, "sha256:" + "a" * 64)
        image = {"Id": r.image_id, "Os": "linux", "Architecture": "amd64",
                 "RepoDigests": ["ghcr.io/trend-leader-capstoneproject/trend-leader-backend@" + r.manifest_digest],
                 "Config": {"Labels": {"org.opencontainers.image.revision": r.revision,
                                      "org.opencontainers.image.source": "https://github.com/Trend-Leader-capstoneProject/feature"}}}
        a.verify_local_image(image, r, "classic")
        for key, value in (("Id", r.manifest_digest), ("Architecture", "arm64"), ("RepoDigests", [])):
            with self.subTest(key=key), self.assertRaises(a.AuditHold):
                a.verify_local_image(dict(image, **{key: value}), r, "classic")

        image["Config"]["Labels"].pop("org.opencontainers.image.source")
        with self.assertRaisesRegex(a.AuditHold, "IMAGE_SOURCE_MISMATCH"):
            a.verify_local_image(image, r, "classic")

    def test_containerd_identity_and_store_strict(self):
        from contract import Release
        r = Release("c" * 40, "sha256:" + "b" * 64, "sha256:" + "a" * 64)
        info = {"Driver": "overlayfs", "DriverStatus": [["driver-type", "io.containerd.snapshotter.v1"]]}
        self.assertEqual(a.image_store(info), "containerd")
        self.assertEqual(a.image_store({"Driver": "overlay2",
                                       "DriverStatus": [["Backing Filesystem", "extfs"]]}), "classic")
        for bad in ({}, {"Driver": "overlayfs", "DriverStatus": []},
                    {"Driver": "overlay2", "DriverStatus": info["DriverStatus"]},
                    {"Driver": "overlayfs", "DriverStatus": info["DriverStatus"] * 2}):
            with self.subTest(bad=bad), self.assertRaises(a.AuditHold):
                a.image_store(bad)
        image = {"Id": r.manifest_digest, "Os": "linux", "Architecture": "amd64",
                 "RepoDigests": [r.image_ref], "Config": {"Labels": {
                     "org.opencontainers.image.revision": r.revision,
                     "org.opencontainers.image.source": "https://github.com/Trend-Leader-capstoneProject/feature"}}}
        self.assertEqual(a.verify_local_image(image, r, "containerd").runtime_image_id, r.manifest_digest)
        with self.assertRaises(a.AuditHold):
            a.verify_local_image(dict(image, Id=r.config_digest), r, "containerd")
        with self.assertRaises(a.AuditHold):
            a.verify_local_image(image, r, "classic")

    def test_resolver_checks_pinned_ref_and_exact_runtime_id(self):
        import json
        from unittest.mock import Mock, call
        from contract import Release
        r = Release("c" * 40, "sha256:" + "b" * 64, "sha256:" + "a" * 64)
        inventory = Mock()
        info = {"Driver": "overlayfs", "DriverStatus": [["driver-type", "io.containerd.snapshotter.v1"]]}
        inventory.read_command.return_value = json.dumps(info)
        image = {"Id": r.manifest_digest, "Os": "linux", "Architecture": "amd64",
                 "RepoDigests": [r.image_ref], "Config": {"Labels": {
                     "org.opencontainers.image.revision": r.revision,
                     "org.opencontainers.image.source": "https://github.com/Trend-Leader-capstoneProject/feature"}}}
        inventory.inspect.return_value = image
        self.assertEqual(a.resolve_local_image(inventory, r).runtime_image_id, r.manifest_digest)
        self.assertEqual(inventory.inspect.call_args_list, [
            call("image", r.image_ref), call("image", r.manifest_digest)])
        inventory.inspect.side_effect = [image, dict(image, RepoDigests=[])]
        with self.assertRaisesRegex(a.AuditHold, "MANIFEST_MISMATCH"):
            a.resolve_local_image(inventory, r)
        inventory.inspect.side_effect = None
        inventory.read_command.side_effect = [json.dumps(info), json.dumps({
            "Driver": "overlay2", "DriverStatus": [["Backing Filesystem", "extfs"]]})]
        with self.assertRaisesRegex(a.AuditHold, "IMAGE_STORE_DRIFT"):
            a.resolve_local_image(inventory, r)

    def test_reader_source_drift(self):
        expected = {"/run/secrets/api_jwt_secret": "/protected/a", "/run/secrets/reader_password": "/protected/b"}
        c = {"Mounts": [{"Destination": d, "Source": s, "Type": "bind", "RW": False} for d, s in expected.items()]}
        a.verify_reader_sources(c, expected)
        c["Mounts"][0]["Source"] = "/other"
        with self.assertRaisesRegex(a.AuditHold, "READER_SOURCE_MISMATCH"):
            a.verify_reader_sources(c, expected)


    def test_http_transport_is_fixed_and_tls_is_not_bypassed(self):
        with patch.object(a, "run_fixed", return_value=SimpleNamespace(
            returncode=0, stdout='[200, {"success": true}]'
        )) as run:
            self.assertEqual(a.request_route("reader", "/api/health", "demo.example"),
                             (200, {"success": True}))
            cmd = run.call_args.args[0]
            self.assertEqual(cmd[-1], "http://127.0.0.1:8000/api/health")
            compile(cmd[-2], "<http-probe>", "exec")
            a.request_route("https", "/api/categories", "demo.example")
            self.assertEqual(run.call_args.args[0][-1], "https://demo.example/api/categories")
            self.assertNotIn("-k", run.call_args.args[0])

    def test_unapproved_http_inputs(self):
        with patch.object(a, "run_fixed") as run:
            for target, path, host in (("reader", "/other", "demo.example"),
                                       ("https", "/api/health", "demo.example/path"),
                                       ("other", "/api/health", "demo.example")):
                with self.assertRaises(a.AuditHold):
                    a.request_route(target, path, host)
            run.assert_not_called()

    def test_service_gate_stops_after_database_failure(self):
        with patch.object(a, "audit_database", side_effect=a.AuditHold("DB_FAIL")), \
                patch.object(a, "request_route") as request, self.assertRaises(a.AuditHold):
            a.check_service_evidence("demo.example")
        request.assert_not_called()


if __name__ == "__main__":
    unittest.main()
