import copy
import unittest

from contract import Hold
from release_evidence import CI_JOBS, CI_WORKFLOW_ID, REPO, manifest, verify_ci, verify_local


class ReleaseEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.sha = "a" * 40
        self.image_id = "sha256:" + "b" * 64
        self.digest = "sha256:" + "c" * 64
        self.run = {"id": 123, "workflow_id": CI_WORKFLOW_ID,
                    "path": ".github/workflows/ci.yml",
                    "head_repository": {"full_name": REPO}, "event": "push",
                    "head_branch": "dev", "head_sha": self.sha, "status": "completed",
                    "conclusion": "success", "run_attempt": 1}
        self.jobs = {"total_count": 3, "jobs": [
            {"name": name, "run_id": 123, "run_attempt": 1, "head_sha": self.sha,
             "status": "completed", "conclusion": "success"} for name in sorted(CI_JOBS)]}
        self.image = [{"Os": "linux", "Architecture": "amd64", "Id": self.image_id,
                       "Config": {"Labels": {"org.opencontainers.image.revision": self.sha,
                                             "org.opencontainers.image.source": "https://github.com/" + REPO}}}]
        self.descriptor = {"mediaType": "application/vnd.oci.image.manifest.v1+json",
                           "digest": self.digest}
        self.raw = {"schemaVersion": 2, "mediaType": self.descriptor["mediaType"],
                    "config": {"digest": self.image_id}}

    def test_ci_success(self):
        verify_ci(self.sha, 123, self.run, self.jobs)

    def test_ci_wrong_run_or_untrusted_ref(self):
        for key, value in (("event", "pull_request"), ("head_branch", "main"),
                           ("head_sha", "d" * 40), ("id", 124), ("workflow_id", 1),
                           ("conclusion", "cancelled")):
            run = copy.deepcopy(self.run)
            run[key] = value
            with self.subTest(key=key), self.assertRaises(Hold):
                verify_ci(self.sha, 123, run, self.jobs)

    def test_ci_missing_job_or_stale_attempt(self):
        for key, value in (("name", "unrelated"), ("run_attempt", 2),
                           ("conclusion", "skipped")):
            jobs = copy.deepcopy(self.jobs)
            jobs["jobs"][0][key] = value
            with self.subTest(key=key), self.assertRaises(Hold):
                verify_ci(self.sha, 123, self.run, jobs)

    def test_manifest_distinguishes_id_and_digest(self):
        result = manifest(self.sha, 123, 456, self.image, self.descriptor, self.raw)
        self.assertEqual(result["manifest_digest"], self.digest)
        self.assertEqual(result["image_id"], self.image_id)
        self.assertFalse(result["deployment_authorized"])

    def test_manifest_wrong_config_or_index_rejected(self):
        self.raw["config"]["digest"] = self.digest
        with self.assertRaises(Hold):
            manifest(self.sha, 123, 456, self.image, self.descriptor, self.raw)
        self.descriptor["mediaType"] = "application/vnd.oci.image.index.v1+json"
        with self.assertRaises(Hold):
            manifest(self.sha, 123, 456, self.image, self.descriptor, self.raw)

    def test_local_wrong_arch_or_revision_rejected(self):
        self.image[0]["Architecture"] = "arm64"
        with self.assertRaises(Hold):
            verify_local(self.sha, self.image)
        self.image[0]["Architecture"] = "amd64"
        self.image[0]["Config"]["Labels"]["org.opencontainers.image.revision"] = "d" * 40
        with self.assertRaises(Hold):
            verify_local(self.sha, self.image)


if __name__ == "__main__":
    unittest.main()
