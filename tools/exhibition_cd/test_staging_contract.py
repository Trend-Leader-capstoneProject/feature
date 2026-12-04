import copy
import unittest

from contract import Hold, Release, RuntimeIdentity
from staging_contract import PROFILE_TARGET, PROFILE_VOLUME, verify_staged
from preflight import NAMES


class StagingTests(unittest.TestCase):
    def setUp(self):
        self.release = Release("a" * 40, "sha256:" + "b" * 64, "sha256:" + "c" * 64)
        self.identity = RuntimeIdentity(self.release, "classic")
        self.old = {"Id": "d" * 64, "Name": "/" + NAMES["reader"], "Image": "old",
                    "State": {"Running": True}, "Config": {"Image": "old",
                    "Env": ["A=synthetic", "B=synthetic"], "Labels": {"role": "reader"}},
                    "HostConfig": {"ReadonlyRootfs": True, "OomKillDisable": None},
                    "Mounts": [{"Type": "bind", "Source": "/private/a", "Destination": "/a",
                                "RW": False}], "NetworkSettings": {"Networks": {
                                    "proxy": {"Aliases": ["reader"], "IPAddress": "10.0.0.1"}}}}
        self.new = copy.deepcopy(self.old)
        self.new.update(Id="e" * 64, Name="/stage", Image=self.release.image_id,
                        State={"Status": "created", "Running": False,
                               "StartedAt": "0001-01-01T00:00:00Z"}, RestartCount=0)
        self.new["Config"]["Image"] = self.release.image_id
        self.new["Config"]["Labels"]["org.opencontainers.image.revision"] = self.release.revision
        self.new["Config"]["Labels"]["org.opencontainers.image.source"] = "https://github.com/Trend-Leader-capstoneProject/feature"
        self.new["HostConfig"]["OomKillDisable"] = False
        self.new["NetworkSettings"]["Networks"]["proxy"]["IPAddress"] = ""

    def verify(self):
        return verify_staged(self.old, self.new, self.identity, "stage")

    def test_expected_defaults_and_env_order(self):
        self.new["Config"]["Env"].reverse()
        self.assertEqual(self.verify(), "e" * 64)

    def test_containerd_stage_uses_manifest_id(self):
        self.identity = RuntimeIdentity(self.release, "containerd")
        self.new["Image"] = self.identity.runtime_image_id
        self.new["Config"]["Image"] = self.identity.runtime_image_id
        self.assertEqual(self.verify(), "e" * 64)
        self.new["Config"]["Image"] = self.release.config_digest
        with self.assertRaisesRegex(Hold, "STAGE_IMAGE_MISMATCH"):
            self.verify()

    def auth_stage(self):
        self.old["Name"] = "/" + NAMES["auth"]
        mount = {"Type": "volume", "Name": PROFILE_VOLUME,
                 "Destination": PROFILE_TARGET, "RW": True}
        self.old["Mounts"] = [mount]
        self.new["Mounts"] = [copy.deepcopy(mount)]
        declaration = {"Type": "volume", "Source": PROFILE_VOLUME, "Target": PROFILE_TARGET}
        self.old["HostConfig"]["Mounts"] = [declaration]
        self.new["HostConfig"]["Mounts"] = [dict(declaration, VolumeOptions={"NoCopy": True})]

    def test_auth_stage_requires_exact_nocopy_delta(self):
        self.auth_stage()
        self.assertEqual(self.verify(), "e" * 64)
        self.new["HostConfig"]["Mounts"][0]["VolumeOptions"] = {"NoCopy": False}
        with self.assertRaisesRegex(Hold, "STAGE_HOST_CONFIG_MISMATCH"):
            self.verify()

    def test_auth_stage_other_host_or_mount_drift_rejected(self):
        self.auth_stage()
        self.new["HostConfig"]["Mounts"][0]["Source"] = "other"
        with self.assertRaisesRegex(Hold, "STAGE_HOST_CONFIG_MISMATCH"):
            self.verify()
        self.auth_stage()
        self.new["HostConfig"]["Memory"] = 123
        with self.assertRaisesRegex(Hold, "STAGE_HOST_CONFIG_MISMATCH"):
            self.verify()
        del self.new["HostConfig"]["Memory"]
        self.new["Mounts"][0]["RW"] = False
        with self.assertRaisesRegex(Hold, "STAGE_MOUNT_MISMATCH"):
            self.verify()

    def test_reader_no_nocopy_exception(self):
        self.new["HostConfig"]["Mounts"] = [{"VolumeOptions": {"NoCopy": True}}]
        with self.assertRaisesRegex(Hold, "STAGE_HOST_CONFIG_MISMATCH"):
            self.verify()

    def test_started_or_wrong_id_rejected(self):
        self.new["State"]["StartedAt"] = "later"
        with self.assertRaisesRegex(Hold, "STAGE_NOT_NEVER_STARTED"):
            self.verify()
        self.new["Id"] = self.old["Id"]
        with self.assertRaisesRegex(Hold, "STAGE_IDENTITY"):
            self.verify()

    def test_env_drift_sanitized(self):
        self.new["Config"]["Env"][0] = "A=changed-secret"
        with self.assertRaisesRegex(Hold, "^STAGE_ENV_MISMATCH$"):
            self.verify()

    def test_host_drift(self):
        self.new["HostConfig"]["OomKillDisable"] = True
        with self.assertRaisesRegex(Hold, "STAGE_HOST_CONFIG_MISMATCH"):
            self.verify()

    def test_mount_drift(self):
        self.new["Mounts"][0]["RW"] = True
        with self.assertRaisesRegex(Hold, "STAGE_MOUNT_MISMATCH"):
            self.verify()

    def test_alias_drift(self):
        self.new["NetworkSettings"]["Networks"]["proxy"]["Aliases"] = []
        with self.assertRaisesRegex(Hold, "STAGE_NETWORK_MISMATCH"):
            self.verify()

    def test_missing_or_wrong_release_source_label(self):
        del self.new["Config"]["Labels"]["org.opencontainers.image.source"]
        with self.assertRaisesRegex(Hold, "STAGE_LABEL_MISMATCH"):
            self.verify()
        self.new["Config"]["Labels"]["org.opencontainers.image.source"] = "https://example.invalid"
        with self.assertRaisesRegex(Hold, "STAGE_LABEL_MISMATCH"):
            self.verify()

    def test_image_or_label_drift(self):
        self.new["Config"]["Labels"]["role"] = "auth"
        with self.assertRaisesRegex(Hold, "STAGE_LABEL_MISMATCH"):
            self.verify()
        self.new["Image"] = "wrong"
        with self.assertRaisesRegex(Hold, "STAGE_IMAGE_MISMATCH"):
            self.verify()


if __name__ == "__main__":
    unittest.main()
