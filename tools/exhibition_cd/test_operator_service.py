import copy
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch, Mock

import deployment_evidence as evidence
import operator_service as service
from contract import Hold, RuntimeIdentity
import test_cutover
import test_protected_check
from preservation import TABLES


class CompletedRecoveryTests(unittest.TestCase):
    setUp = test_cutover.CutoverTests.setUp
    apply = test_cutover.CutoverTests.apply

    def test_completed_explicit_rollback(self):
        import cutover
        self.assertEqual(self.apply().phase, "COMPLETED")
        self.assertEqual(cutover.rollback(self.release, self.deployment, self.lock,
                                         self.directory, self.ops, completed=True).phase,
                         "ROLLED_BACK")
        self.assertEqual(len(self.ops.containers), 4)

    def test_completed_known_stopped_candidate_can_be_restored(self):
        import cutover
        self.apply()
        self.ops.containers["d" * 64]["State"]["Running"] = False
        self.assertEqual(cutover.rollback(self.release, self.deployment, self.lock,
                                         self.directory, self.ops, completed=True).phase,
                         "ROLLED_BACK")

    def test_completed_wrong_active_release_rejected(self):
        import cutover
        self.apply()
        self.ops.containers["c" * 64]["Name"] = "/unexpected"
        before = len(self.ops.events)
        with self.assertRaises(Hold):
            cutover.rollback(self.release, self.deployment, self.lock,
                             self.directory, self.ops, completed=True)
        self.assertEqual(len(self.ops.events), before)


class ProofTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "proof.json"
        self.patcher = patch.object(evidence, "proof_path", return_value=self.path)
        self.patcher.start()
        self.addCleanup(self.patcher.stop)
        self.base = {"baseline": "a"}
        self.release = {"release": "b"}
        self.old = {"reader": {"Id": "c" * 64}, "auth": {"Id": "d" * 64}}
        self.data = {"tables": {name: {"count": 1, "digest": "e" * 64} for name in TABLES}}
        self.proof = evidence.build("1" * 32, self.base, self.release, self.data, self.old)

    def test_durable_exclusive_proof(self):
        evidence.write("1" * 32, "apply", self.proof)
        self.assertEqual(evidence.read("1" * 32, "apply"), self.proof)
        with self.assertRaises(FileExistsError):
            evidence.write("1" * 32, "apply", self.proof)
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)

    def test_proof_binding_and_drift(self):
        ids = {r: v["Id"] for r, v in self.old.items()}
        self.assertEqual(evidence.validate(self.proof, "1" * 32, self.base,
                                           self.release, ids), self.proof)
        altered = copy.deepcopy(self.proof)
        altered["old_ids"]["reader"] = "f" * 64
        with self.assertRaises(Hold):
            evidence.validate(altered, "1" * 32, self.base, self.release, ids)

    def test_proof_symlink_denied(self):
        target = self.path.with_name("other")
        target.write_text("{}")
        self.path.symlink_to(target)
        with self.assertRaises(OSError):
            evidence.read("1" * 32, "apply")


class ServiceTests(unittest.TestCase):
    def setUp(self):
        fixture = test_protected_check.ProtectedTests()
        fixture.setUp()
        self.base = fixture.base
        self.base["image"] = service.LEGACY_IMAGE
        self.release = fixture.release
        self.engine = Mock()
        self.ops = service.OperatorService("5" * 32, self.base, self.release, self.engine)

    def test_exact_legacy_image_identity(self):
        self.assertEqual(service.LEGACY_IMAGE,
                         "sha256:5da7315f22d32d049ac8c5bc26cd7f2134"
                         "a6bf68e0e5914b72fe9a3ae9509fc5")

    def test_approval_rechecked_before_mutation(self):
        self.ops.approval = {"action": "apply"}
        with patch.object(self.ops, "authorize", side_effect=Hold("expired")):
            with self.assertRaises(Hold):
                self.ops.stop("a" * 64)
            with self.assertRaises(Hold):
                self.ops.start("a" * 64)
            with self.assertRaises(Hold):
                self.ops.rename("a" * 64, "name")
        self.engine.stop.assert_not_called()
        self.engine.start.assert_not_called()
        self.engine.rename.assert_not_called()

    def test_record_drift_holds_before_docker(self):
        with patch.object(service.records, "read_record", return_value={}):
            with self.assertRaisesRegex(Hold, "PROTECTED_RECORD_DRIFT"):
                self.ops.authorize(self.ops.release, "5" * 32, "apply")
        self.engine.assert_not_called()

    def test_unsupported_baseline_rejected(self):
        self.base["image"] = "sha256:" + "a" * 64
        with self.assertRaisesRegex(Hold, "UNSUPPORTED_FIRST_BASELINE"):
            service.OperatorService("5" * 32, self.base, self.release, self.engine)

    def test_data_drift_rejects_final(self):
        self.ops.proof = {"tables": {"trends": {"digest": "a"}}}
        with patch.object(service.audit, "resolve_local_image",
                          return_value=RuntimeIdentity(self.ops.release, "containerd")), \
             patch.object(self.ops, "verify_pair", side_effect=Hold("TREND_DATA_DRIFT")):
            with self.assertRaisesRegex(Hold, "TREND_DATA_DRIFT"):
                self.ops.verify_final(self.ops.release, {}, {})

    def test_runtime_identity_cannot_change_during_operation(self):
        classic = RuntimeIdentity(self.ops.release, "classic")
        containerd = RuntimeIdentity(self.ops.release, "containerd")
        with patch.object(service.audit, "resolve_local_image", side_effect=[classic, containerd]):
            self.assertEqual(self.ops.resolve_image(self.ops.release), classic)
            with self.assertRaisesRegex(Hold, "RUNTIME_IDENTITY_DRIFT"):
                self.ops.resolve_image(self.ops.release)
        self.engine.create.assert_not_called()

    def test_recovery_explore_data_blocks_before_mutation(self):
        old = {"reader": "a" * 64, "auth": "b" * 64}
        new = {"reader": "c" * 64, "auth": "d" * 64}
        self.engine.list_names.return_value = [service.preflight.NAMES["reader"]]
        self.engine.inspect.return_value = {"Id": new["reader"], "State": {"Running": True}}
        with patch.object(service.audit, "audit_database"), \
             patch.object(service.preservation, "capture", return_value={"explore_source_count": 1}):
            with self.assertRaisesRegex(Hold, "LEGACY_EXPLORE_POLICY_HOLD"):
                self.ops.recovery_snapshot(old, new)
        self.engine.stop.assert_not_called()

    def test_recovery_uses_known_auth_if_reader_absent(self):
        old = {"reader": "a" * 64, "auth": "b" * 64}
        new = {"reader": "c" * 64, "auth": "d" * 64}
        self.engine.list_names.return_value = [service.preflight.NAMES["auth"]]
        self.engine.inspect.return_value = {"Id": old["auth"], "State": {"Running": True}}
        snapshot = {"explore_source_count": 0}
        with patch.object(service.audit, "audit_database") as db, \
             patch.object(service.preservation, "capture", return_value=snapshot) as capture:
            self.assertEqual(self.ops.recovery_snapshot(old, new), snapshot)
            db.assert_called_once_with("auth")
            capture.assert_called_once_with("auth")

    def test_recovery_no_running_known_api_holds(self):
        old = {"reader": "a" * 64, "auth": "b" * 64}
        new = {"reader": "c" * 64, "auth": "d" * 64}
        self.engine.list_names.return_value = []
        with patch.object(service.preservation, "capture") as capture:
            with self.assertRaisesRegex(Hold, "RECOVERY_DB_PROBE_UNAVAILABLE"):
                self.ops.recovery_snapshot(old, new)
            capture.assert_not_called()

    def test_nonroot_cli_holds(self):
        with patch.object(service.os, "geteuid", return_value=1000):
            self.assertEqual(service.main(["apply", "--deployment-id", "5" * 32]), 2)
        self.engine.assert_not_called()


if __name__ == "__main__":
    unittest.main()
