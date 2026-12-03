import copy
import contextlib
import io
import os
import sys
import unittest
from types import SimpleNamespace
from datetime import datetime, timedelta, timezone
from unittest.mock import patch, Mock

from contract import Hold
import protected_records as records
import preservation as p
import protected_check as check


class ProtectedTests(unittest.TestCase):
    def setUp(self):
        self.base = {"schema": "exhibition-baseline-v1", "machine_id": "a" * 32,
                     "image": "sha256:" + "b" * 64, "reader_id": "c" * 64,
                     "auth_id": "d" * 64, "db_id": "e" * 64,
                     "reader_fingerprint": "f" * 64, "auth_fingerprint": "1" * 64,
                     "reader_sources": {"/run/secrets/api_jwt_secret": "/etc/trend-leader/secrets/a",
                                        "/run/secrets/reader_password": "/etc/trend-leader/secrets/b"},
                     "https_host": "trend-leader-demo.duckdns.org",
                     "db_volume": "trend_leader_exhibition_db"}
        self.release = {"schema": "exhibition-release-v1", "repository": records.REPO,
                        "revision": "2" * 40, "manifest_digest": "sha256:" + "3" * 64,
                        "image_id": "sha256:" + "4" * 64,
                        "image_ref": records.IMAGE + "@sha256:" + "3" * 64,
                        "platform": "linux/amd64", "ci_run_id": 1, "release_run_id": 2,
                        "deployment_authorized": False}
        self.now = datetime(2026, 12, 3, tzinfo=timezone.utc)
        self.approval = {"schema": "exhibition-approval-v1",
                         "baseline_digest": records.digest(self.base),
                         "release_digest": records.digest(self.release),
                         "deployment_id": "5" * 32, "action": "apply",
                         "approved_at": self.now.isoformat(),
                         "expires_at": (self.now + timedelta(minutes=30)).isoformat(),
                         "approved_by": "operator", "review_ref": "review-1"}

    def approve(self, **kwargs):
        return records.verify_approval(self.approval, baseline_raw=self.base,
                                       release_raw=self.release, deployment_id="5" * 32,
                                       action=kwargs.get("action", "apply"),
                                       now=kwargs.get("now", self.now))

    def test_exact_record_and_approval(self):
        self.assertEqual(records.baseline(self.base).reader_id, "c" * 64)
        self.assertEqual(records.release_record(self.release).revision, "2" * 40)
        self.assertTrue(self.approve())

    def test_release_cannot_authorize_itself(self):
        self.release["deployment_authorized"] = True
        with self.assertRaises(Hold):
            records.release_record(self.release)

    def test_changed_record_and_action_rejected(self):
        with self.assertRaises(Hold):
            self.approve(action="rollback")
        self.base["reader_id"] = "6" * 64
        with self.assertRaises(Hold):
            self.approve()

    def test_expiry_boundary(self):
        with self.assertRaises(Hold):
            self.approve(now=self.now + timedelta(minutes=30))

    def test_wrong_target_and_duplicate_fields(self):
        self.base["https_host"] = "example.invalid"
        with self.assertRaises(Hold):
            records.baseline(self.base)
        with self.assertRaises(Hold):
            records.unique([("a", 1), ("a", 2)])

    def test_nonroot_or_unknown_record(self):
        with patch.object(records.os, "geteuid", return_value=1000), self.assertRaises(Hold):
            records.read_record("baseline.json")
        with patch.object(records.os, "geteuid", return_value=0), self.assertRaises(Hold):
            records.read_record("../../secret")

    def test_db_volume_binding(self):
        db = {"Id": self.base["db_id"], "State": {"Running": True,
              "Health": {"Status": "healthy"}}, "Mounts": [
                  {"Destination": "/var/lib/mysql", "Type": "volume",
                   "Name": self.base["db_volume"], "RW": True}]}
        with patch.object(check.preflight, "inspect", return_value=db):
            self.assertEqual(check.check_db(records.baseline(self.base)), self.base["db_id"])
            db["Mounts"][0]["Name"] = "other"
            with self.assertRaises(Hold):
                check.check_db(records.baseline(self.base))


class DataTests(unittest.TestCase):
    def test_ttl_and_mixed_source_exclusion(self):
        now = datetime(2026, 12, 3)
        trends = [(i, "ACTIVE", now) for i in range(1, 8)] + [(8, "HIDDEN", now)]
        sources = [(1, "ETC", "searchapi-explore-topic:x", now - timedelta(hours=48)),
                   (2, "ETC", "searchapi-explore-topic:y", now + timedelta(seconds=1)),
                   (3, "ETC", "igdb-game:1", now - timedelta(days=30)),
                   (4, "ETC", "searchapi-interest:x", now - timedelta(hours=24)),
                   (5, "ETC", "searchapi-explore-topic:z", now - timedelta(hours=47)),
                   (5, "ETC", "igdb-game:2", now - timedelta(days=31)),
                   (6, "ETC", "searchapi-explore-topic:w", now - timedelta(hours=47))]
        self.assertEqual(p.visible_ids(trends, sources, now, explore=True), [7, 6])
        self.assertEqual(p.visible_ids(trends, sources, now, explore=False), [7, 6, 2, 1])

    def test_legacy_policy_requires_zero_explore_even_when_visible_sets_equal(self):
        for count in (1, 9, None, False, -1):
            with self.subTest(count=count), self.assertRaisesRegex(Hold, "LEGACY_EXPLORE_POLICY_HOLD"):
                p.require_legacy_safe({"explore_source_count": count,
                                       "legacy": [1], "explore": [1]})
        p.require_legacy_safe({"explore_source_count": 0})

    def test_recovery_probe_only_fixed_roles(self):
        def runner(args):
            self.assertEqual(args[4], p.audit.NAMES["auth"])
            self.assertIn("ROLE = 'auth'", args[-1])
            compile(args[-1], "<fixed-probe>", "exec")
            return Mock(returncode=2, stdout="")
        with patch.object(p.audit, "run_fixed", side_effect=runner) as mocked:
            with self.assertRaises(Hold):
                p.capture("auth")
            with self.assertRaises(Hold):
                p.capture("writer")
            mocked.assert_called_once()

    def test_equal_count_different_digest_rejected(self):
        before = {"tables": {"trends": {"count": 3, "digest": "a"}}}
        after = copy.deepcopy(before)
        p.same_data(before, after)
        after["tables"]["trends"]["digest"] = "b"
        with self.assertRaises(Hold):
            p.same_data(before, after)

    def test_exact_page_order_and_pagination(self):
        response = (200, {"success": True, "statusCode": 200, "data": {
            "items": [{"trend_id": 3}, {"trend_id": 1}], "has_next": False, "next_cursor": None}})
        p.verify_page(response, [3, 1])
        with self.assertRaises(Hold):
            p.verify_page(response, [1, 3])
        response[1]["data"]["has_next"] = True
        with self.assertRaises(Hold):
            p.verify_page(response, [3, 1])

    def execute_probe_fixture(self, fail_count=False):
        """Execute the actual generated probe with synthetic DB/driver responses."""
        now = datetime(2026, 12, 3, 2, 48)
        conn = Mock()
        engine = Mock()
        engine.connect.return_value.__enter__ = Mock(return_value=conn)
        engine.connect.return_value.__exit__ = Mock(return_value=False)

        def raw(sql):
            # Model a format-style DBAPI with an empty parameter mapping.
            # A literal % in a raw statement must not reach this boundary.
            sql % {}
            result = Mock()
            if sql == "SELECT UTC_TIMESTAMP(6)":
                result.scalar_one.return_value = now
            elif sql.startswith("SELECT * FROM "):
                result.keys.return_value = ["synthetic_id", "collected_at"]
                result.fetchall.return_value = [(1, now)]
            elif sql.startswith("SELECT trend_id, status"):
                result.all.return_value = [(1, "ACTIVE", now)]
            elif sql.startswith("SELECT trend_id, platform"):
                result.all.return_value = [(1, "ETC", "other", now)]
            elif sql not in {"SET TRANSACTION ISOLATION LEVEL REPEATABLE READ",
                             "START TRANSACTION READ ONLY"}:
                raise AssertionError("unexpected raw SQL")
            return result

        def execute(sql, parameters=None):
            result = Mock()
            if sql == "SELECT DATABASE(), CURRENT_USER()":
                result.one.return_value = ("trend_leader_exhibition",
                                           "tl_exhibition_reader@%")
            else:
                self.assertEqual(sql, "SELECT COUNT(*) FROM trend_sources WHERE platform = 'ETC' "
                                 "AND external_id LIKE :pattern")
                self.assertEqual(parameters, {"pattern": "searchapi-explore-topic:%"})
                if fail_count:
                    raise RuntimeError("synthetic secret must not leak")
                result.scalar_one.return_value = 0
            return result

        conn.exec_driver_sql.side_effect = raw
        conn.execute.side_effect = execute

        def run(args):
            stdout = io.StringIO()
            modules = {"sqlalchemy": SimpleNamespace(text=lambda value: value),
                       "app.db.session": SimpleNamespace(engine=engine)}
            with patch.dict(sys.modules, modules), patch.dict(os.environ), \
                 patch("pathlib.Path.read_bytes", return_value=b"JWT_SECRET_KEY=synthetic\x00"), \
                 contextlib.redirect_stdout(stdout):
                try:
                    exec(compile(args[-1], "<snapshot-fixture>", "exec"), {})
                except SystemExit as exc:
                    return Mock(returncode=exc.code, stdout=stdout.getvalue())
            return Mock(returncode=0, stdout=stdout.getvalue())

        with patch.object(p.audit, "run_fixed", side_effect=run):
            if fail_count:
                with self.assertRaisesRegex(Hold, "^SNAPSHOT_EXPLORE_COUNT$"):
                    p.capture()
            else:
                data = p.capture()
                self.assertEqual(data["explore_source_count"], 0)
                self.assertEqual(data["legacy"], [1])
                self.assertEqual(set(data["tables"]), set(p.TABLES))
                self.assertEqual(conn.rollback.call_count, 2)
                engine.dispose.assert_called_once()
        self.assertEqual(conn.execute.call_count, 2)

    def test_generated_probe_uses_bound_like_parameter(self):
        self.execute_probe_fixture()

    def test_generated_probe_sanitizes_count_failure(self):
        self.execute_probe_fixture(fail_count=True)

    def test_unknown_probe_failure_never_exposes_stdout(self):
        with patch.object(p.audit, "run_fixed",
                          return_value=Mock(returncode=2, stdout="synthetic private value")):
            with self.assertRaisesRegex(Hold, "^DATA_SNAPSHOT_HOLD$"):
                p.capture()

    def test_probe_compiles_and_fails_closed(self):
        def runner(args):
            compile(args[-1], "<fixed-probe>", "exec")
            return Mock(returncode=2, stdout="")
        with patch.object(p.audit, "run_fixed", side_effect=runner), self.assertRaises(Hold):
            p.capture()
