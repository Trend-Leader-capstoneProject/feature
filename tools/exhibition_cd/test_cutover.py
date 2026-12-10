import copy
import tempfile
import unittest
from pathlib import Path

from contract import Hold, Release, RuntimeIdentity
from cutover import apply, journal_path, names, rollback
from journal_store import JournalStore
from preflight import NAMES
from staging_contract import PROFILE_TARGET, PROFILE_VOLUME, candidate_host_config


class FakeEngine:
    """Only in-memory containers; no shell, Docker, HTTP or DB."""

    def __init__(self, release):
        self.release = release
        self.identity = RuntimeIdentity(release, "classic")
        self.events = []
        self.containers = {}
        self.allowed = True
        self.failure = None
        self.journal = None
        for role, char in (("reader", "a"), ("auth", "b")):
            self.containers[char * 64] = {
                "Id": char * 64, "Name": "/" + NAMES[role],
                "Image": "sha256:" + "e" * 64,
                "Config": {"Image": "old", "Env": ["SECRET=synthetic"], "Labels": {}},
                "HostConfig": {"ReadonlyRootfs": True}, "Mounts": [],
                "NetworkSettings": {"Networks": {}},
                "State": {"Running": True, "Status": "running", "StartedAt": "old"},
                "RestartCount": 0,
            }

        auth = self.containers["b" * 64]
        auth["HostConfig"].update(Binds=None, Mounts=[
            {"Type": "volume", "Source": PROFILE_VOLUME, "Target": PROFILE_TARGET}])
        auth["Mounts"] = [{"Type": "volume", "Name": PROFILE_VOLUME,
                           "Destination": PROFILE_TARGET, "RW": True}]

    def authorize(self, release, deployment_id, action):
        return self.allowed and release == self.release

    def inspect(self, ref):
        for item in self.containers.values():
            if ref in (item["Id"], item["Name"][1:]):
                return copy.deepcopy(item)
        raise Hold("NOT_FOUND")

    def list_names(self):
        return [item["Name"][1:] for item in self.containers.values()]

    def resolve_image(self, release):
        return self.identity

    def preflight(self, release):
        return {role: self.inspect(name) for role, name in NAMES.items()}

    def create(self, name, old, identity):
        release = identity.release
        self.events.append(("create", name, self.journal.read().phase))
        cid = ("c" if "reader" in name else "d") * 64
        value = copy.deepcopy(old)
        value["HostConfig"] = candidate_host_config(old)
        value.update(Id=cid, Name="/" + name, Image=identity.runtime_image_id,
                     State={"Running": False, "Status": "created",
                            "StartedAt": "0001-01-01T00:00:00Z"})
        value["Config"]["Image"] = identity.runtime_image_id
        value["Config"]["Labels"]["org.opencontainers.image.revision"] = release.revision
        value["Config"]["Labels"]["org.opencontainers.image.source"] = "https://github.com/Trend-Leader-capstoneProject/feature"
        self.containers[cid] = value
        if self.failure == "stage" and cid == "d" * 64:
            raise OSError("unknown create outcome")
        return cid

    def stop(self, cid):
        self.events.append(("stop", cid, self.journal.read().phase))
        self.containers[cid]["State"]["Running"] = False

    def rename(self, cid, name):
        self.events.append(("rename", cid, self.journal.read().phase))
        if name in self.list_names():
            raise Hold("NAME_OCCUPIED")
        self.containers[cid]["Name"] = "/" + name

    def start(self, cid):
        self.events.append(("start", cid, self.journal.read().phase))
        self.containers[cid]["State"].update(Running=True, Status="running", StartedAt="new")
        if self.failure == "auth_start" and cid == "d" * 64:
            raise OSError("unknown start outcome")
        if self.failure == "interrupt" and cid == "c" * 64:
            raise KeyboardInterrupt()

    def verify_role(self, role, cid, release):
        return self.failure != "role"

    def verify_final(self, release, old, new):
        return self.failure != "final"

    def recovery_preflight(self, release, entry):
        return True

    def verify_restored(self, release, old_ids, new_ids):
        return self.failure != "restore"


class CutoverTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.directory = self.root / "journals"
        self.directory.mkdir(mode=0o700)
        self.lock = self.root / "cutover.lock"
        self.deployment = "1" * 32
        self.release = Release("2" * 40, "sha256:" + "3" * 64, "sha256:" + "4" * 64)
        self.ops = FakeEngine(self.release)
        self.store = JournalStore(journal_path(self.directory, self.deployment))
        self.ops.journal = self.store

    def apply(self):
        return apply(self.release, self.deployment, self.lock, self.directory, self.ops)

    def rollback(self):
        return rollback(self.release, self.deployment, self.lock, self.directory, self.ops)

    def test_success_and_intent_order(self):
        self.assertEqual(self.apply().phase, "COMPLETED")
        self.assertEqual([e[2] for e in self.ops.events if e[0] == "create"], ["STAGE_INTENT"] * 2)
        self.assertEqual([e[2] for e in self.ops.events if e[0] == "stop"],
                         ["READER_INTENT", "AUTH_INTENT"])
        self.assertEqual(len(self.ops.containers), 4)
        for role, char in (("reader", "a"), ("auth", "b")):
            self.assertEqual(self.ops.inspect(char * 64)["Name"],
                             "/" + names(role, self.deployment)[2])
        with self.assertRaises(Hold):
            self.rollback()

    def test_containerd_apply_and_completed_rollback(self):
        self.ops.identity = RuntimeIdentity(self.release, "containerd")
        self.assertEqual(self.apply().phase, "COMPLETED")
        for role in NAMES:
            self.assertEqual(self.ops.inspect(NAMES[role])["Image"], self.release.manifest_digest)
        self.assertEqual(rollback(self.release, self.deployment, self.lock,
                                  self.directory, self.ops, completed=True).phase, "ROLLED_BACK")

    def test_auth_nocopy_and_legacy_rollback_preserve_original_mount(self):
        before = copy.deepcopy(self.ops.inspect(NAMES["auth"])["HostConfig"])
        self.assertEqual(self.apply().phase, "COMPLETED")
        candidate = self.ops.inspect(NAMES["auth"])
        self.assertEqual(candidate["HostConfig"]["Mounts"][0]["VolumeOptions"], {"NoCopy": True})
        self.assertEqual(rollback(self.release, self.deployment, self.lock,
                                  self.directory, self.ops, completed=True).phase, "ROLLED_BACK")
        self.assertEqual(self.ops.inspect(NAMES["auth"])["HostConfig"], before)

    def test_unbound_runtime_rejected_before_mutation(self):
        self.ops.identity = RuntimeIdentity(Release("9" * 40, self.release.manifest_digest,
                                                    self.release.config_digest), "containerd")
        with self.assertRaisesRegex(Hold, "RELEASE_IDENTITY_BINDING"):
            self.apply()
        self.assertEqual(self.ops.events, [])

    def test_no_authorization_no_mutation(self):
        self.ops.allowed = False
        with self.assertRaisesRegex(Hold, "RELEASE_NOT_AUTHORIZED"):
            self.apply()
        self.assertEqual(self.ops.events, [])
        self.assertFalse(self.store.path.exists())

    def test_partial_stage_hold_without_stop(self):
        self.ops.failure = "stage"
        with self.assertRaisesRegex(Hold, "CUTOVER_HOLD"):
            self.apply()
        self.assertEqual(self.store.read().phase, "HOLD")
        self.assertEqual([e[0] for e in self.ops.events], ["create", "create"])
        with self.assertRaisesRegex(Hold, "STAGE_IDS_UNRESOLVED"):
            self.rollback()

    def test_auth_failure_reverse_restore(self):
        self.ops.failure = "auth_start"
        with self.assertRaisesRegex(Hold, "CUTOVER_HOLD"):
            self.apply()
        self.assertEqual(self.store.read().phase, "HOLD")
        self.ops.failure = None
        self.assertEqual(self.rollback().phase, "ROLLED_BACK")
        stopped = [e[1] for e in self.ops.events if e[0] == "stop"
                   and e[2] == "ROLLBACK_INTENT"]
        self.assertEqual(stopped, ["d" * 64, "c" * 64])
        self.assertEqual(len(self.ops.containers), 4)
        self.assertEqual(self.ops.inspect(NAMES["reader"])["Id"], "a" * 64)
        self.assertEqual(self.ops.inspect(NAMES["auth"])["Id"], "b" * 64)

    def test_interrupt_preserves_intent_and_blocks_new_apply(self):
        self.ops.failure = "interrupt"
        with self.assertRaises(KeyboardInterrupt):
            self.apply()
        self.assertEqual(self.store.read().phase, "READER_INTENT")
        from deployment_guard import GuardHold
        with self.assertRaisesRegex(GuardHold, "INCOMPLETE_DEPLOYMENT"):
            self.apply()
        self.ops.failure = None
        self.assertEqual(self.rollback().phase, "ROLLED_BACK")

    def test_final_verification_failure_is_not_complete(self):
        self.ops.failure = "final"
        with self.assertRaises(Hold):
            self.apply()
        self.assertEqual(self.store.read().phase, "HOLD")

    def test_failed_rollback_not_replayed(self):
        self.ops.failure = "final"
        with self.assertRaises(Hold):
            self.apply()
        self.ops.failure = "restore"
        with self.assertRaisesRegex(Hold, "ROLLBACK_HOLD"):
            self.rollback()
        self.assertEqual(self.store.read().phase, "ROLLBACK_INTENT")
        with self.assertRaisesRegex(Hold, "RECOVERY_REQUIRES_INVESTIGATION"):
            self.rollback()

    def test_recovery_identity_drift_rejected_before_mutation(self):
        self.ops.failure = "final"
        with self.assertRaises(Hold):
            self.apply()
        self.ops.containers["c" * 64]["Name"] = "/unexpected"
        before = len(self.ops.events)
        with self.assertRaisesRegex(Hold, "RECOVERY_NAME_MISMATCH"):
            self.rollback()
        self.assertEqual(len(self.ops.events), before)


if __name__ == "__main__":
    unittest.main()
