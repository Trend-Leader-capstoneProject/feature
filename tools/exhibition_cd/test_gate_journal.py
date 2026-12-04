import copy
import unittest
from types import SimpleNamespace
from unittest.mock import Mock

import gate
import journal_contract as j


class GateTests(unittest.TestCase):
    def setUp(self):
        self.baseline = SimpleNamespace(image="old", reader_fingerprint="r",
                                        auth_fingerprint="a", reader_sources={},
                                        https_host="demo.example")
        self.release = SimpleNamespace(image_id="new")
        self.inventory = Mock()
        self.inventory.NAMES = {"reader": "r", "auth": "a"}
        self.audit = Mock()
        self.audit.resolve_local_image.return_value = SimpleNamespace(runtime_image_id="new", store="containerd")
        self.containers = {name: {"Id": char * 64, "Image": "old", "Config": {},
                                  "HostConfig": {}, "Mounts": [], "NetworkSettings": {},
                                  "State": {"Running": True, "StartedAt": "start"}}
                           for name, char in (("r", "a"), ("a", "b"))}
        self.inventory.inspect.side_effect = lambda kind, name: (
            copy.deepcopy(self.containers[name]) if kind == "container" else {}
        )

    def collect(self, mode="check"):
        return gate.collect(mode, self.baseline, self.release, self.inventory, self.audit)

    def test_read_only_result(self):
        result = self.collect()
        self.assertFalse(result["deployment_ready"])
        self.assertFalse(result["release_authorized"])
        self.assertEqual(self.inventory.check.call_count, 2)
        self.assertEqual(self.inventory.check.call_args.args[0].image, "old")
        self.audit.check_service_evidence.assert_called_once_with("demo.example")
        self.assertEqual(self.audit.resolve_local_image.call_count, 2)
        self.audit.resolve_local_image.assert_called_with(self.inventory, self.release)
        self.assertEqual(result["runtime_image_id"], "new")

    def test_verify_expected_image(self):
        self.collect("verify")
        self.assertEqual(self.inventory.check.call_args.args[0].image, "new")

    def test_inventory_failure_stops(self):
        self.inventory.check.side_effect = ValueError("synthetic")
        with self.assertRaises(ValueError):
            self.collect()
        self.audit.check_service_evidence.assert_not_called()

    def test_image_failure_stops(self):
        self.audit.resolve_local_image.side_effect = ValueError("synthetic")
        with self.assertRaises(ValueError):
            self.collect()
        self.audit.check_service_evidence.assert_not_called()

    def test_runtime_drift(self):
        self.audit.check_service_evidence.side_effect = lambda _: self.containers["r"]["Config"].update(Env=["changed"])
        with self.assertRaisesRegex(gate.GateHold, "RUNTIME_DRIFT_READER"):
            self.collect()

    def test_restart_drift(self):
        self.audit.check_service_evidence.side_effect = lambda _: self.containers["a"]["State"].update(StartedAt="later")
        with self.assertRaisesRegex(gate.GateHold, "RUNTIME_DRIFT_AUTH"):
            self.collect()


class JournalTests(unittest.TestCase):
    def setUp(self):
        self.entry = j.Entry("a" * 40, "sha256:" + "b" * 64, "c" * 64, "d" * 64)

    def stage(self):
        return j.advance(j.advance(self.entry, "STAGE_INTENT"), "STAGED",
                         staged_ids=("e" * 64, "f" * 64))

    def test_success_order(self):
        entry = self.stage()
        for phase in ("READER_INTENT", "READER_VERIFIED", "AUTH_INTENT",
                      "AUTH_VERIFIED", "FINAL_VERIFIED", "COMPLETED"):
            self.assertTrue(j.recovery_required(entry))
            entry = j.advance(entry, phase)
        self.assertEqual(entry.sequence, 8)
        self.assertFalse(j.recovery_required(entry))
        with self.assertRaises(j.JournalHold):
            j.advance(entry, "HOLD")

    def test_skip_rejected(self):
        for target in ("COMPLETED", "STAGED", "AUTH_INTENT", None):
            with self.assertRaises(j.JournalHold):
                j.advance(self.entry, target)

    def test_staging_ids_required(self):
        entry = j.advance(self.entry, "STAGE_INTENT")
        for ids in (None, ("c" * 64, "f" * 64), (None, None)):
            with self.assertRaises(j.JournalHold):
                j.advance(entry, "STAGED", staged_ids=ids)

    def test_hold_no_replay(self):
        entry = j.advance(self.stage(), "READER_INTENT")
        entry = j.advance(entry, "HOLD")
        self.assertTrue(j.recovery_required(entry))
        with self.assertRaises(j.JournalHold):
            j.advance(entry, "READER_INTENT")
        entry = j.advance(entry, "ROLLBACK_INTENT")
        self.assertTrue(j.recovery_required(entry))
        entry = j.advance(entry, "ROLLED_BACK")
        self.assertFalse(j.recovery_required(entry))


if __name__ == "__main__":
    unittest.main()
