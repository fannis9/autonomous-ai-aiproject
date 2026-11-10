"""Real temporary files and reopened metadata, without live desktop/user data."""

import hashlib
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch
from uuid import uuid4

from autonomous_ai.notes import (NoteError, NotesRepository, NoteTaskObserver,
                                WorkspaceCreateNoteTool, validate_note_filename)
from autonomous_ai.store import SQLiteStore


class NotesTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name)
        self.database = self.base / "test.sqlite"
        self.store = SQLiteStore(self.database)
        self.root = self.base / "notes"
        self.tool = WorkspaceCreateNoteTool(self.store, self.root)
        self.repo = NotesRepository(self.store, self.root)
        self.arguments = {"filename": "meeting.md", "content": "记住这个\nA private body 🌱"}
        self.action_id = str(uuid4())

    def tearDown(self):
        self.store.close()
        self.temp.cleanup()

    def create(self):
        return self.tool.execute(self.arguments, action_id=self.action_id)

    def assert_code(self, code, operation):
        with self.assertRaises(NoteError) as error:
            operation()
        self.assertEqual(code, error.exception.code)
        self.assertEqual(code, str(error.exception))

    def test_projection_is_exact_and_preview_creates_nothing(self):
        self.tool.validate_arguments(self.arguments)
        projection = self.tool.approval_safe_projection(self.arguments)
        self.assertEqual({"schema_version", "operation", "directory", "directory_id",
                          "filename", "content_chars", "content_sha256"}, set(projection))
        self.assertEqual(hashlib.sha256(self.arguments["content"].encode()).hexdigest(),
                         projection["content_sha256"])
        self.assertEqual(self.repo.directory_id, projection["directory_id"])
        self.assertEqual([], self.repo.list_notes())
        self.assertFalse(self.root.exists())

    def test_create_reopen_read_and_metadata_only_persistence(self):
        result = self.create()
        self.assertTrue(self.tool.verify(self.arguments, result))
        self.assertEqual(self.arguments["content"].encode(), (self.root / "meeting.md").read_bytes())
        metadata = self.store.get_state(f"note:{self.action_id}")[0]
        self.assertEqual({"schema_version", "note_id", "filename", "directory_id", "content_chars",
                          "content_utf8_bytes", "content_sha256", "status", "created_at"}, set(metadata))
        self.assertNotIn(self.arguments["content"], json.dumps(self.store.list_states(), ensure_ascii=False))
        self.assertNotIn(self.arguments["content"], json.dumps([event.payload for event in self.store.list_events()], ensure_ascii=False))
        self.store.close()
        self.store = SQLiteStore(self.database)
        reopened = NotesRepository(self.store, self.root)
        self.assertEqual(self.arguments["content"], reopened.read_note(self.action_id)["content"])
        self.assertEqual(self.action_id, reopened.list_notes()[0]["note_id"])
        self.assertNotIn("content", reopened.list_notes()[0])
        self.assertEqual("verified", WorkspaceCreateNoteTool(self.store, self.root).recover_action(self.action_id))

    def test_filename_and_content_validation(self):
        for filename in ("../x.txt", "a/b.txt", "a\\b.txt", "C:x.txt", "C:\\x.txt", "x.txt ",
                         "x.txt.", "CON.txt", "con .txt", "COM¹.md", "LPT2.foo.txt", "aux.md", "CONOUT$.txt",
                         "x\0.txt", "x\n.txt", "a\u202etxt.md", "a.exe", "a" * 120 + ".txt", "x:ads.txt"):
            with self.subTest(filename=filename):
                self.assert_code("notes_invalid_filename", lambda: validate_note_filename(filename))
        for content in ("", "a\0b", "x" * 16001, "\ud800", 5):
            self.assert_code("notes_invalid_arguments", lambda: self.tool.validate_arguments({"filename": "x.txt", "content": content}))
        self.assert_code("notes_invalid_arguments", lambda: self.tool.validate_arguments({**self.arguments, "root": "/tmp"}))
        self.assertEqual("文档.MD", validate_note_filename("文档.MD"))
        self.assertFalse(self.root.exists())

    def test_repeat_action_and_existing_file_are_never_overwritten(self):
        self.create()
        self.assert_code("notes_already_attempted", self.create)
        other = str(uuid4())
        self.assert_code("notes_exists", lambda: self.tool.execute({**self.arguments, "content": "changed"}, action_id=other))
        self.assertEqual(self.arguments["content"], (self.root / "meeting.md").read_text(encoding="utf-8"))
        self.assertIsNone(self.tool.recover_action(other))

    def test_cancellation_before_create_leaves_no_file(self):
        self.assert_code("notes_cancelled", lambda: self.tool.execute(self.arguments, action_id=self.action_id, cancel_check=lambda: True))
        self.assertFalse(self.root.exists())
        # A stop between prepared metadata and open must not create a file either.
        checks = iter([False, True])
        self.assert_code("notes_cancelled", lambda: self.tool.execute(self.arguments, action_id=self.action_id, cancel_check=lambda: next(checks)))
        self.assertFalse((self.root / "meeting.md").exists())
        self.assert_code("notes_already_attempted", self.create)

    def test_cancel_after_creation_and_fsync_failure_preserve_uncertain_file(self):
        checks = iter([False, False, True])
        self.assert_code("notes_write_uncertain", lambda: self.tool.execute(self.arguments, action_id=self.action_id, cancel_check=lambda: next(checks)))
        self.assertTrue((self.root / "meeting.md").exists())
        self.assertEqual("uncertain", self.store.get_state(f"note:{self.action_id}")[0]["status"])
        self.assertIsNone(self.tool.recover_action(self.action_id))
        self.arguments["filename"] = "fsync.txt"
        self.action_id = str(uuid4())
        with patch("autonomous_ai.notes.os.fsync", side_effect=OSError("secret OS failure")):
            self.assert_code("notes_write_uncertain", self.create)
        self.assertTrue((self.root / "fsync.txt").exists())
        self.assertEqual([], self.repo.list_notes())
        self.assert_code("notes_already_attempted", self.create)

    def test_prepared_matching_file_is_never_recovered_as_ours(self):
        self.create()
        value, version = self.store.get_state(f"note:{self.action_id}")
        self.store.update_state(f"note:{self.action_id}", {**value, "status": "prepared"},
            event_type="test.prepared", event_payload={}, expected_version=version)
        self.assertIsNone(self.tool.recover_action(self.action_id))
        self.assertEqual([], self.repo.list_notes())
        self.assert_code("notes_already_attempted", self.create)

    def test_interrupt_preserves_file_without_replay(self):
        with patch("autonomous_ai.notes.os.fsync", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                self.create()
        self.assertEqual(self.arguments["content"].encode(), (self.root / "meeting.md").read_bytes())
        self.assertEqual("uncertain", self.store.get_state(f"note:{self.action_id}")[0]["status"])
        self.assertIsNone(self.tool.recover_action(self.action_id))
        self.assert_code("notes_already_attempted", self.create)

    def test_manual_change_missing_unknown_and_bad_ids(self):
        result = self.create()
        (self.root / "meeting.md").write_text("tampered", encoding="utf-8")
        self.assert_code("notes_modified", lambda: self.repo.read_note(self.action_id))
        self.assertFalse(self.tool.verify(self.arguments, result))
        self.assertEqual([], self.repo.list_notes())
        (self.root / "meeting.md").unlink()
        self.assert_code("notes_missing", lambda: self.repo.read_note(self.action_id))
        self.assert_code("notes_unknown", lambda: self.repo.read_note(str(uuid4())))
        self.assert_code("notes_invalid_id", lambda: self.repo.read_note("../meeting.md"))
        self.assert_code("notes_invalid_arguments", lambda: self.repo.list_notes(limit=500))

    def test_observer_never_observes_desktop_for_notes_or_returns_content(self):
        desktop = Mock()
        observer = NoteTaskObserver(self.store, self.root, desktop)
        goal = SimpleNamespace(kind=SimpleNamespace(value="note"))
        source, document = observer.observe(goal)
        self.assertTrue(source.startswith("workspace_notes:"))
        self.assertIn('"available":true', document)
        self.assertFalse(self.root.exists())
        self.create()
        _, document = observer.observe(goal)
        self.assertNotIn(self.arguments["content"], document)
        self.assertIn("meeting.md", document)
        desktop.observe.assert_not_called()
        other = SimpleNamespace(kind=SimpleNamespace(value="user"))
        observer.observe(other)
        desktop.observe.assert_called_once_with(other, cancel_check=None)

    @unittest.skipUnless(os.name == "nt", "actual Windows junction protection")
    def test_real_windows_root_junction_is_rejected(self):
        outside = self.base / "outside"
        outside.mkdir()
        process = subprocess.run(["cmd", "/c", "mklink", "/J", str(self.root), str(outside)], capture_output=True)
        self.assertEqual(0, process.returncode, process.stderr)
        try:
            self.assert_code("notes_unsafe_path", self.create)
            self.assertEqual([], list(outside.iterdir()))
        finally:
            os.rmdir(self.root)  # Remove only the temporary junction, never its target.

    @unittest.skipUnless(os.name == "nt", "actual Windows target junction protection")
    def test_real_windows_target_junction_is_rejected(self):
        self.root.mkdir()
        outside = self.base / "outside"
        outside.mkdir()
        target = self.root / "meeting.md"
        process = subprocess.run(["cmd", "/c", "mklink", "/J", str(target), str(outside)], capture_output=True)
        self.assertEqual(0, process.returncode, process.stderr)
        try:
            self.assert_code("notes_unsafe_path", self.create)
            self.assertEqual([], list(outside.iterdir()))
        finally:
            os.rmdir(target)


if __name__ == "__main__":
    unittest.main()
