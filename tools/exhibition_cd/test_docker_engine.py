import copy
import json
import unittest
from unittest.mock import Mock, patch

import docker_engine as de
from contract import Hold, Release, RuntimeIdentity
from cutover import names
from staging_contract import PROFILE_TARGET, PROFILE_VOLUME


class EngineTests(unittest.TestCase):
    def setUp(self):
        self.release = Release("a" * 40, "sha256:" + "b" * 64, "sha256:" + "c" * 64)
        self.identity = RuntimeIdentity(self.release, "classic")
        self.deployment_id = "1" * 32
        self.engine = de.DockerEngine(self.deployment_id)
        self.base, self.stage, self.retained = names("reader", self.deployment_id)
        self.cid = "d" * 64
        self.old = {"Id": self.cid, "Name": "/" + self.base, "Image": "old",
                    "Config": {"Env": ["SECRET=synthetic"], "Labels": {"x": "y"}},
                    "HostConfig": {"ReadonlyRootfs": True}, "Mounts": [],
                    "NetworkSettings": {"Networks": {"proxy": {"Aliases": ["reader"]}}},
                    "State": {"Running": True, "StartedAt": "start"}}

    def test_payload_preserves_old_config(self):
        original = copy.deepcopy(self.old)
        payload = de.create_payload(self.old, self.identity)
        self.assertEqual(self.old, original)
        self.assertEqual(payload["Env"], original["Config"]["Env"])
        self.assertEqual(payload["Image"], self.release.image_id)
        self.assertEqual(payload["Labels"]["org.opencontainers.image.revision"], self.release.revision)
        self.assertEqual(payload["Labels"]["org.opencontainers.image.source"],
                         "https://github.com/Trend-Leader-capstoneProject/feature")
        self.assertEqual(payload["NetworkingConfig"]["EndpointsConfig"]["proxy"]["Aliases"], ["reader"])

    def test_containerd_create_payload_uses_manifest_id(self):
        identity = RuntimeIdentity(self.release, "containerd")
        self.assertEqual(de.create_payload(self.old, identity)["Image"], self.release.manifest_digest)
        with self.assertRaises(Hold):
            de.create_payload(self.old, self.release)

    def auth_baseline(self):
        old = copy.deepcopy(self.old)
        old["Name"] = "/" + names("auth", self.deployment_id)[0]
        old["Mounts"] = [{"Type": "volume", "Name": PROFILE_VOLUME,
                          "Destination": PROFILE_TARGET, "RW": True}]
        old["HostConfig"].update(Binds=None, Mounts=[
            {"Type": "volume", "Source": PROFILE_VOLUME, "Target": PROFILE_TARGET}])
        return old

    def test_auth_payload_only_adds_nocopy(self):
        old = self.auth_baseline()
        before = copy.deepcopy(old)
        payload = de.create_payload(old, self.identity)
        expected = copy.deepcopy(old["HostConfig"])
        expected["Mounts"][0]["VolumeOptions"] = {"NoCopy": True}
        self.assertEqual(payload["HostConfig"], expected)
        self.assertEqual(old, before)
        old["HostConfig"] = expected
        self.assertEqual(de.create_payload(old, self.identity)["HostConfig"], expected)

    def test_auth_payload_rejects_unsupported_mounts(self):
        for patch_fields in ({"Source": "wrong"}, {"Target": "/other"},
                             {"ReadOnly": True}, {"VolumeOptions": {"Subpath": "x"}},
                             {"VolumeOptions": {"NoCopy": 1}}, {"BindOptions": {}}):
            with self.subTest(fields=patch_fields), self.assertRaises(Hold):
                old = self.auth_baseline()
                old["HostConfig"]["Mounts"][0].update(patch_fields)
                de.create_payload(old, self.identity)
        old = self.auth_baseline()
        old["HostConfig"]["Binds"] = ["unexpected"]
        with self.assertRaises(Hold):
            de.create_payload(old, self.identity)

    def test_storage_guard_checks_volume_and_implicit_mounts(self):
        old = self.auth_baseline()
        image = [{"Id": self.identity.runtime_image_id, "Config": {"Volumes": None}}]
        volume = [{"Name": PROFILE_VOLUME, "Driver": "local", "Scope": "local", "Options": None}]
        with patch.object(de, "command", side_effect=[json.dumps(image), json.dumps(volume)]):
            de.verify_create_storage(old, self.identity)
        with patch.object(de, "command", side_effect=[json.dumps(image), "[]"]):
            with self.assertRaisesRegex(Hold, "PROFILE_VOLUME_UNAVAILABLE"):
                de.verify_create_storage(old, self.identity)
        image[0]["Config"]["Volumes"] = {"/unexpected": {}}
        with patch.object(de, "command", return_value=json.dumps(image)):
            with self.assertRaisesRegex(Hold, "UNEXPECTED_IMAGE_VOLUME"):
                de.verify_create_storage(old, self.identity)

    def test_reject_unbound_and_other_service(self):
        with patch.object(de, "command") as cmd:
            for action in (lambda: self.engine.stop(self.cid),
                           lambda: self.engine.inspect("trend-leader-exhibition-db"),
                           lambda: self.engine.start(self.cid)):
                with self.assertRaises(Hold):
                    action()
            cmd.assert_not_called()

    def test_binding_and_immutable_stop(self):
        with patch.object(de, "command", return_value=json.dumps([self.old])) as cmd:
            self.engine.bind("reader", self.cid)
            self.engine.stop(self.cid)
            cmd.assert_called_with("stop", "--time", "30", self.cid, timeout=60)

    def test_cross_role_binding_and_rename_rejected(self):
        with patch.object(de, "command", return_value=json.dumps([self.old])) as cmd:
            self.engine.bind("reader", self.cid)
            with self.assertRaises(Hold):
                self.engine.bind("auth", self.cid)
            with self.assertRaises(Hold):
                self.engine.rename(self.cid, names("auth", self.deployment_id)[0])
            self.assertTrue(all(call.args[0] == "container" for call in cmd.call_args_list))

    def test_create_uses_socket_body_not_cli_secrets(self):
        conn = Mock()
        response = conn.getresponse.return_value
        response.status = 201
        response.read.return_value = json.dumps({"Id": "e" * 64, "Warnings": []}).encode()
        with patch.object(de, "UnixHTTP", return_value=conn):
            cid = de.engine_create("1.50", self.stage, de.create_payload(self.old, self.identity))
        self.assertEqual(cid, "e" * 64)
        args, kwargs = conn.request.call_args
        self.assertEqual(args[0], "POST")
        self.assertNotIn("synthetic", args[1])
        self.assertEqual(json.loads(kwargs["body"])["Env"], ["SECRET=synthetic"])
        conn.close.assert_called_once()

    def test_uncertain_create_response_not_retried(self):
        conn = Mock()
        conn.request.side_effect = TimeoutError("synthetic secret")
        with patch.object(de, "UnixHTTP", return_value=conn):
            with self.assertRaisesRegex(Hold, "^ENGINE_CREATE_OUTCOME_UNCERTAIN$"):
                de.engine_create("1.50", self.stage, {})
        conn.request.assert_called_once()
        conn.close.assert_called_once()

    def test_created_warning_fails_closed(self):
        conn = Mock()
        conn.getresponse.return_value.status = 201
        conn.getresponse.return_value.read.return_value = json.dumps({
            "Id": "e" * 64, "Warnings": ["synthetic warning"]
        }).encode()
        with patch.object(de, "UnixHTTP", return_value=conn), self.assertRaises(Hold):
            de.engine_create("1.50", self.stage, {})


if __name__ == "__main__":
    unittest.main()
