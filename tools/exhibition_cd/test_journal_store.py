import json
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path

from journal_contract import Entry, JournalHold, recovery_required
from journal_store import JournalStore


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "deployment.sqlite3"
        self.store = JournalStore(self.path)
        self.entry = Entry("a" * 40, "sha256:" + "b" * 64, "c" * 64, "d" * 64)
        self.store.initialize(self.entry)

    def test_durable_intent_and_reopen(self):
        intent = self.store.append(self.entry, "STAGE_INTENT")
        reopened = JournalStore(self.path)
        self.assertEqual(reopened.read(), intent)
        self.assertTrue(recovery_required(reopened.read()))
        staged = reopened.append(intent, "STAGED", staged_ids=("e" * 64, "f" * 64))
        self.assertEqual(self.store.read(), staged)

    def test_stale_state_rejected(self):
        intent = self.store.append(self.entry, "STAGE_INTENT")
        with self.assertRaisesRegex(JournalHold, "STALE_JOURNAL_STATE"):
            self.store.append(self.entry, "HOLD")
        self.assertEqual(self.store.read(), intent)

    def test_existing_file_not_reinitialized(self):
        with self.assertRaises(FileExistsError):
            self.store.initialize(self.entry)
        self.assertEqual(self.store.read(), self.entry)

    def test_invalid_transition_preserves_state(self):
        with self.assertRaises(JournalHold):
            self.store.append(self.entry, "COMPLETED")
        self.assertEqual(self.store.read(), self.entry)

    def test_corrupt_history_rejected(self):
        self.store.append(self.entry, "STAGE_INTENT")
        with sqlite3.connect(self.path) as conn:
            row = conn.execute("SELECT payload FROM events WHERE sequence=1").fetchone()
            payload = json.loads(row[0])
            payload["old_reader"] = "e" * 64
            conn.execute("UPDATE events SET payload=? WHERE sequence=1", (json.dumps(payload),))
        with self.assertRaisesRegex(JournalHold, "JOURNAL_HISTORY_INVALID"):
            self.store.read()

    def test_unprotected_file_rejected(self):
        os.chmod(self.path, 0o644)
        with self.assertRaisesRegex(JournalHold, "UNPROTECTED_JOURNAL_FILE"):
            self.store.read()

    def test_unprotected_directory_rejected(self):
        os.chmod(self.path.parent, 0o755)
        with self.assertRaisesRegex(JournalHold, "UNPROTECTED_JOURNAL_DIRECTORY"):
            JournalStore(self.path)

    def test_symlink_rejected(self):
        other = self.path.with_name("link.sqlite3")
        other.symlink_to(self.path)
        with self.assertRaisesRegex(JournalHold, "UNPROTECTED_JOURNAL_FILE"):
            JournalStore(other).read()


if __name__ == "__main__":
    unittest.main()
