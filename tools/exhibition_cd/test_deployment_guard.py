import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

from deployment_guard import GuardHold, deployment_lock, fresh_deployment


class GuardTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.lock = self.root / "cutover.lock"
        self.journals = self.root / "journals"
        self.journals.mkdir(mode=0o700)
        self.read = Mock(return_value=SimpleNamespace(phase="COMPLETED"))

    def journal(self):
        path = self.journals / ("deployment-" + "a" * 32 + ".sqlite3")
        path.touch(mode=0o600)
        return path

    def test_empty_directory_and_reacquire(self):
        with fresh_deployment(self.lock, self.journals, self.read):
            self.read.assert_not_called()
        with deployment_lock(self.lock):
            self.assertTrue(self.lock.is_file())

    def test_cross_process_exclusion(self):
        source = ("from deployment_guard import deployment_lock, GuardHold\n"
                  "import sys\ntry:\n with deployment_lock(sys.argv[1]): pass\n"
                  "except GuardHold as e:\n print(e); sys.exit(2)\n")
        with deployment_lock(self.lock):
            result = subprocess.run([sys.executable, "-B", "-c", source, str(self.lock)],
                                    capture_output=True, text=True, timeout=5)
            self.assertEqual((result.returncode, result.stdout.strip()), (2, "DEPLOYMENT_BUSY"))

    def test_terminal_journal_allowed(self):
        path = self.journal()
        with fresh_deployment(self.lock, self.journals, self.read):
            self.read.assert_called_once_with(path)

    def test_nonterminal_blocks(self):
        self.journal()
        for phase in ("STAGE_INTENT", "HOLD", "ROLLBACK_INTENT"):
            self.read.return_value = SimpleNamespace(phase=phase)
            with self.subTest(phase=phase), self.assertRaisesRegex(GuardHold, "INCOMPLETE"):
                with fresh_deployment(self.lock, self.journals, self.read):
                    self.fail("fresh deployment entered")

    def test_unknown_or_unreadable_blocks(self):
        path = self.journal()
        sidecar = path.with_name(path.name + "-journal")
        sidecar.touch(mode=0o600)
        with self.assertRaisesRegex(GuardHold, "UNKNOWN_JOURNAL_ARTIFACT"):
            with fresh_deployment(self.lock, self.journals, self.read):
                self.fail()
        sidecar.unlink()
        self.read.side_effect = ValueError("synthetic secret")
        with self.assertRaisesRegex(GuardHold, "^JOURNAL_UNREADABLE$"):
            with fresh_deployment(self.lock, self.journals, self.read):
                self.fail()

    def test_unsafe_journal(self):
        path = self.journal()
        os.chmod(path, 0o644)
        with self.assertRaisesRegex(GuardHold, "UNPROTECTED_JOURNAL"):
            with fresh_deployment(self.lock, self.journals, self.read):
                self.fail()
        self.read.assert_not_called()

    def test_symlink_lock(self):
        target = self.root / "other"
        target.touch(mode=0o600)
        self.lock.symlink_to(target)
        with self.assertRaises(GuardHold):
            with deployment_lock(self.lock):
                self.fail()

    def test_lock_released_after_exception(self):
        with self.assertRaises(RuntimeError):
            with deployment_lock(self.lock):
                raise RuntimeError()
        with deployment_lock(self.lock):
            pass


if __name__ == "__main__":
    unittest.main()
