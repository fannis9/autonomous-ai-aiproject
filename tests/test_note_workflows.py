"""Fixed workflow metadata/private drafts against disposable real files and SQLite."""

import hashlib
import json
import os
import stat
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from autonomous_ai.note_workflows import NoteWorkflowRepository, WorkflowError, _FIELDS
from autonomous_ai.note_workflow_sources import PrivateWorkflowFiles, validate_uploaded_text
from autonomous_ai.document_conversion import DocumentConversionResult, MARKITDOWN_VERSION
from autonomous_ai.notes import NotesRepository, WorkspaceCreateNoteTool
from autonomous_ai.store import SQLiteStore, StateSnapshotConflict, StateVersionConflict


class NoteWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.database = Path(self.temp.name) / "workflow.sqlite"
        self.root = Path(self.temp.name) / "notes"
        self.store = SQLiteStore(self.database)
        self.tool = WorkspaceCreateNoteTool(self.store, self.root)
        self.source_id, self.workflow_id, self.parent_id, self.owner_id = (str(uuid4()) for _ in range(4))
        self.scheduler_id = str(uuid4())
        self.source_body = "Private source text 源文件\nRemember the lunch plan, then write a short summary."
        self.candidate_body = "Private candidate 摘要: lunch plan."
        self.tool.execute({"filename": "source.md", "content": self.source_body}, action_id=self.source_id)
        self.repo = NoteWorkflowRepository(self.store, self.root)
        self.state("autonomy:run", {"run_id": self.parent_id, "owner": "fixture", "status": "running"})
        self.state("autonomy:control", {"command": "run"})
        self.state("autonomy:lease", {"run_id": self.parent_id, "owner": "fixture",
            "expires_at": (datetime.now(timezone.utc) + timedelta(hours=1)).timestamp()})
        self.state("scheduler:run", {"run_id": self.scheduler_id, "status": "dispatching"})
        self.state("scheduler:control", {"command": "run"})
        self.state("scheduler:lease", {"run_id": self.scheduler_id, "owner_id": self.owner_id,
            "parent_run_id": self.parent_id,
            "expires_at": (datetime.now(timezone.utc) + timedelta(hours=1)).timestamp()})

    def tearDown(self):
        self.store.close()
        self.temp.cleanup()

    def state(self, key, value):
        found = self.store.get_state(key)
        self.store.update_state(key, value, event_type="test.state", event_payload={},
                                expected_version=found[1] if found else 0)

    def error(self, code, action):
        with self.assertRaises(WorkflowError) as caught:
            action()
        self.assertEqual(code, caught.exception.code)
        self.assertEqual(code, str(caught.exception))

    def select(self):
        return self.repo.select_source_checked(self.workflow_id, self.source_id, request_id=str(uuid4()))["workflow"]

    def authorize(self):
        selected = self.select()
        return self.repo.authorize_source_checked(self.workflow_id, request_id=str(uuid4()),
            expected_version=selected["version"], source_sha256=selected["source_sha256"],
            local_model="qwen3:8b", confirmed=True)["workflow"]

    def claim(self):
        authorized = self.authorize()
        return self.repo.claim_generation(self.workflow_id, expected_version=authorized["version"],
            parent_run_id=self.parent_id, owner_id=self.owner_id)["workflow"]

    def candidate(self):
        claimed = self.claim()
        return self.repo.publish_candidate_checked(self.workflow_id,
            claim_id=claimed["generation_claim_id"], content=self.candidate_body,
            local_model="qwen3:8b")["workflow"]

    def queued(self):
        candidate = self.candidate()
        return self.repo.prepare_save_checked(self.workflow_id, request_id=str(uuid4()),
            expected_version=candidate["version"], candidate_revision=candidate["candidate_revision"],
            candidate_sha256=candidate["candidate_sha256"], confirmed=True)["workflow"]

    def test_source_selection_authorization_are_body_free_and_atomic_with_goal(self):
        selected = self.select()
        self.assertEqual("source_selected", selected["state"])
        self.assertIsNone(self.store.get_state(f"goal:{selected['goal_id']}"))
        self.error("workflow_invalid_transition", lambda: self.repo.read_authorized_source(self.workflow_id))
        self.assertFalse(self.repo.drafts.root.exists())
        request_id = str(uuid4())
        kwargs = dict(request_id=request_id, expected_version=selected["version"],
                      source_sha256=selected["source_sha256"], local_model="qwen3:8b", confirmed=True)
        result = self.repo.authorize_source_checked(self.workflow_id, **kwargs)
        self.assertEqual(result, self.repo.authorize_source_checked(self.workflow_id, **kwargs))
        self.error("workflow_request_conflict", lambda: self.repo.authorize_source_checked(self.workflow_id,
            **{**kwargs, "local_model": "changed:8b"}))
        self.assertEqual("pending", self.store.get_state(f"goal:{selected['goal_id']}")[0]["status"])
        self.assertEqual(self.source_body, self.repo.read_authorized_source(self.workflow_id)["content"])
        self.assertNotIn(self.source_body, json.dumps(self.store.list_states(), ensure_ascii=False))

    def test_uploaded_source_bom_preview_hash_and_discriminator_keep_body_out_of_state(self):
        raw = b"\xef\xbb\xbf" + ("# Selected file\n" + "Café notes and plans. " * 60).encode("utf-8")
        request_id = str(uuid4())
        result = self.repo.stage_uploaded_source_checked(self.workflow_id, request_id=request_id,
            filename="selected.MD", raw=raw)
        workflow = result["workflow"]
        retry = self.repo.stage_uploaded_source_checked(self.workflow_id, request_id=request_id,
            filename="selected.MD", raw=raw)
        self.assertEqual(workflow["version"], retry["workflow"]["version"])
        self.assertEqual(1, len(list(self.repo.source_files.root.iterdir())))
        self.error("workflow_request_conflict", lambda: self.repo.stage_uploaded_source_checked(
            self.workflow_id, request_id=request_id, filename="selected.MD", raw=raw + b"changed"))
        stored, _ = self.store.get_state(self.repo._key(self.workflow_id))
        self.assertEqual("uploaded_file", stored["source_kind"])
        self.assertIsNone(stored["source_note_id"])
        self.assertEqual("staged", stored["source_stage_status"])
        self.assertEqual(hashlib.sha256(raw).hexdigest(), stored["source_sha256"])
        self.assertTrue(stored["source_bom"])
        self.assertIsNone(self.store.get_state(f"goal:{workflow['goal_id']}"))
        preview = self.repo.read_staged_source(self.workflow_id)
        self.assertTrue(preview["content"].startswith("# Selected file\n"))
        self.assertFalse(preview["content"].startswith("\ufeff"))
        self.assertEqual(len(raw), preview["source_utf8_bytes"])
        self.assertNotIn("source_note_id", preview)
        states_and_events = json.dumps({"states": self.store.list_states(),
            "events": [item.payload for item in self.store.list_events()]}, ensure_ascii=False)
        self.assertNotIn(preview["content"], states_and_events)
        self.assertEqual(1, len(NotesRepository(self.store, self.root).list_notes()))
        self.store.close()
        self.store = SQLiteStore(self.database)
        self.repo = NoteWorkflowRepository(self.store, self.root)
        self.assertEqual(preview, self.repo.read_staged_source(self.workflow_id))
        self.error("workflow_binding_mismatch", lambda: self.repo.authorize_source_checked(
            self.workflow_id, request_id=str(uuid4()), expected_version=preview["version"],
            source_sha256=preview["source_sha256"], local_model="qwen3:8b", confirmed=True,
            source_kind=preview["source_kind"], source_id=preview["source_id"],
            source_revision=preview["source_revision"] + 1, source_filename=preview["filename"],
            source_utf8_bytes=preview["source_utf8_bytes"], source_bom=preview["source_bom"]))
        self.assertIsNone(self.store.get_state(f"goal:{workflow['goal_id']}"))
        authorized = self.repo.authorize_source_checked(self.workflow_id, request_id=str(uuid4()),
            expected_version=workflow["version"], source_sha256=preview["source_sha256"],
            local_model="qwen3:8b", confirmed=True, source_kind=preview["source_kind"],
            source_id=preview["source_id"], source_revision=preview["source_revision"],
            source_filename=preview["filename"], source_utf8_bytes=preview["source_utf8_bytes"],
            source_bom=preview["source_bom"])["workflow"]
        auth_event = next(event for event in self.store.list_events()
            if event.event_type == "note_workflow.authorize_source")
        self.assertEqual(self.repo._binding("authorize_source", {
            "workflow_id": self.workflow_id, "expected_version": workflow["version"],
            "source_sha256": preview["source_sha256"], "local_model": "qwen3:8b", "confirmed": True,
            "source_kind": preview["source_kind"], "source_id": preview["source_id"],
            "source_revision": preview["source_revision"], "source_filename": preview["filename"],
            "source_utf8_bytes": preview["source_utf8_bytes"], "source_bom": preview["source_bom"]}),
            auth_event.payload["_idempotency_payload"])
        authorized_source = self.repo.read_authorized_source(self.workflow_id)
        self.assertEqual("uploaded_file", authorized_source["source_kind"])
        self.assertNotIn("source_note_id", authorized_source)
        self.assertEqual(preview["content"], authorized_source["content"])
        self.assertEqual("pending", self.store.get_state(f"goal:{authorized['goal_id']}")[0]["status"])
        (self.repo.source_files.root / f"{authorized_source['source_id']}.source").write_bytes(b"tampered")
        self.error("workflow_source_changed", lambda: self.repo.read_authorized_source(self.workflow_id))

    def test_uploaded_source_intent_recovers_exact_file_without_overwrite_and_rejects_change(self):
        raw = ("# Recovery\n" + "same intent only. " * 70).encode("utf-8")
        request_id = str(uuid4())
        original = self.store.update_states_with_idempotent_event

        def interrupt_completion(**kwargs):
            if kwargs["event_type"] == "note_workflow.source_staged":
                raise OSError("injected interruption before completion CAS")
            return original(**kwargs)

        with patch.object(self.store, "update_states_with_idempotent_event", side_effect=interrupt_completion):
            self.error("workflow_source_stage_uncertain", lambda: self.repo.stage_uploaded_source_checked(
                self.workflow_id, request_id=request_id, filename="recovery.txt", raw=raw))
        source_id = self.repo.get(self.workflow_id)["source_id"]
        file_path = self.repo.source_files.root / f"{source_id}.source"
        before = file_path.stat()
        self.assertEqual("staging", self.repo.get(self.workflow_id)["source_stage_status"])
        recovered = self.repo.stage_uploaded_source_checked(self.workflow_id, request_id=request_id,
            filename="recovery.txt", raw=raw)
        self.assertEqual("staged", recovered["workflow"]["source_stage_status"])
        self.assertEqual(before.st_ino, file_path.stat().st_ino)
        self.assertEqual(raw, file_path.read_bytes())

        other_id = str(uuid4())
        other_request = str(uuid4())
        with patch.object(self.store, "update_states_with_idempotent_event", side_effect=interrupt_completion):
            self.error("workflow_source_stage_uncertain", lambda: self.repo.stage_uploaded_source_checked(
                other_id, request_id=other_request, filename="recovery.txt", raw=raw))
        other_source_id = self.repo.get(other_id)["source_id"]
        other_path = self.repo.source_files.root / f"{other_source_id}.source"
        tampered = b"different file; never replace"
        other_path.write_bytes(tampered)
        self.error("workflow_source_stage_uncertain", lambda: self.repo.stage_uploaded_source_checked(
            other_id, request_id=other_request, filename="recovery.txt", raw=raw))
        self.assertEqual(tampered, other_path.read_bytes())

    def test_converted_document_preserves_original_and_authorizes_exact_markdown(self):
        raw = b"FAKE-XLSX-BYTES"
        markdown = "## Tasks\n| Task | Status |\n| --- | --- |\n| Reuse parser | Ready |"

        class FakeConverter:
            max_input_bytes = 8 * 1024 * 1024

            def convert(_self, path):
                payload = Path(path).read_bytes()
                encoded = markdown.encode("utf-8")
                return DocumentConversionResult("xlsx", "markitdown", MARKITDOWN_VERSION,
                    hashlib.sha256(payload).hexdigest(), len(payload),
                    hashlib.sha256(encoded).hexdigest(), len(encoded), len(markdown), markdown)

        self.repo = NoteWorkflowRepository(self.store, self.root,
                                           document_converter=FakeConverter())
        request_id = str(uuid4())
        result = self.repo.stage_converted_document_checked(self.workflow_id,
            request_id=request_id, filename="tasks.xlsx", raw=raw)
        self.assertEqual("stage_converted_document", result["operation"])
        retry = self.repo.stage_converted_document_checked(self.workflow_id,
            request_id=request_id, filename="tasks.xlsx", raw=raw)
        self.assertEqual(result, retry)
        preview = self.repo.read_staged_source(self.workflow_id)
        self.assertEqual(("converted_document", markdown, "xlsx", "markitdown",
                          MARKITDOWN_VERSION, len(raw)),
                         (preview["source_kind"], preview["content"],
                          preview["source_format"], preview["source_converter"],
                          preview["source_converter_version"], preview["source_original_bytes"]))
        self.assertEqual(hashlib.sha256(raw).hexdigest(), preview["source_original_sha256"])
        durable = json.dumps(self.store.list_states(), ensure_ascii=False)
        self.assertNotIn(markdown, durable)
        document_fields = {key: preview[key] for key in (
            "source_original_sha256", "source_original_bytes", "source_format",
            "source_converter", "source_converter_version")}
        authorized = self.repo.authorize_source_checked(self.workflow_id,
            request_id=str(uuid4()), expected_version=preview["version"],
            source_sha256=preview["source_sha256"], local_model="qwen3:8b",
            confirmed=True, source_kind=preview["source_kind"],
            source_id=preview["source_id"], source_revision=preview["source_revision"],
            source_filename=preview["filename"],
            source_utf8_bytes=preview["source_utf8_bytes"], source_bom=False,
            **document_fields)["workflow"]
        self.assertEqual("source_authorized", authorized["state"])
        self.assertEqual(markdown, self.repo.read_authorized_source(self.workflow_id)["content"])
        self.store.close()
        self.store = SQLiteStore(self.database)
        self.repo = NoteWorkflowRepository(self.store, self.root)
        self.assertEqual(markdown, self.repo.read_authorized_source(self.workflow_id)["content"])
        original = self.repo.source_files.root / f"{preview['source_id']}.original.xlsx"
        original.write_bytes(b"tampered")
        self.error("workflow_source_changed",
                   lambda: self.repo.read_authorized_source(self.workflow_id))

    def test_uploaded_source_validation_fails_before_intent_or_file_creation(self):
        invalid = [
            ("bad.txt", b""),
            ("bad.txt", b"\xff"),
            ("bad.csv", b"valid"),
            ("bad.txt", b"\x00"),
            ("bad.txt", b"x" * 64001),
            ("bad.txt", ("x" * 16001).encode()),
        ]
        for filename, raw in invalid:
            with self.subTest(filename=filename, size=len(raw)):
                self.error("workflow_source_invalid", lambda: self.repo.stage_uploaded_source_checked(
                    self.workflow_id, request_id=str(uuid4()), filename=filename, raw=raw))
                self.assertIsNone(self.store.get_state(self.repo._key(self.workflow_id)))
        self.assertFalse(self.repo.source_files.root.exists())

    def test_uploaded_source_exact_byte_and_scalar_limits_include_raw_bom(self):
        exact = b"\xef\xbb\xbf" + ("\U00010000" * 15999 + "x").encode("utf-8")
        self.assertEqual(64000, len(exact))
        filename, content, byte_count, char_count, digest, bom = validate_uploaded_text("limit.md", exact)
        self.assertEqual(("limit.md", 64000, 16000, True), (filename, byte_count, char_count, bom))
        self.assertEqual(hashlib.sha256(exact).hexdigest(), digest)
        self.assertEqual("\U00010000" * 15999 + "x", content)
        one_byte_over = b"\xef\xbb\xbf" + ("\U00010000" * 15999 + "é").encode("utf-8")
        self.assertEqual((64001, 16000), (len(one_byte_over), len(one_byte_over[3:].decode("utf-8"))))
        with self.assertRaises(ValueError):
            validate_uploaded_text("limit.md", one_byte_over)

    def test_upload_hardens_preexisting_draft_files_and_fails_closed_before_intent(self):
        self.repo.drafts.root.mkdir()
        old_draft = self.repo.drafts.root / f"{str(uuid4())}-r1.txt"
        old_draft.write_text("private existing candidate", encoding="utf-8")
        raw = ("# Private source\n" + "source body. " * 80).encode("utf-8")
        result = self.repo.stage_uploaded_source_checked(self.workflow_id, request_id=str(uuid4()),
            filename="source.txt", raw=raw)
        source_file = self.repo.source_files.root / f"{result['workflow']['source_id']}.source"
        if os.name != "nt":
            self.assertEqual(0o700, stat.S_IMODE(self.repo.drafts.root.stat().st_mode))
            self.assertEqual(0o600, stat.S_IMODE(old_draft.stat().st_mode))
            self.assertEqual(0o700, stat.S_IMODE(self.repo.source_files.root.stat().st_mode))
            self.assertEqual(0o600, stat.S_IMODE(source_file.stat().st_mode))
        else:
            import subprocess
            sid = subprocess.run(["whoami.exe", "/user", "/fo", "csv", "/nh"], check=True,
                capture_output=True, text=True, timeout=5).stdout.rsplit(",", 1)[-1].strip().strip('"')
            allowed = {sid, "S-1-5-18", "S-1-5-32-544"}
            for path in (self.repo.drafts.root, old_draft, self.repo.source_files.root, source_file):
                PrivateWorkflowFiles._verify_windows_dacl(path, allowed)

        second_workflow = str(uuid4())
        second_request = str(uuid4())
        with patch.object(PrivateWorkflowFiles, "_windows_harden", side_effect=PermissionError):
            self.error("workflow_source_stage_uncertain", lambda: self.repo.stage_uploaded_source_checked(
                second_workflow, request_id=second_request, filename="source.txt", raw=raw))
        self.assertIsNone(self.store.get_state(self.repo._key(second_workflow)))
        self.assertIsNone(self.store.get_state(f"note-workflow-control:receipt:{second_request}"))

    def test_m22_schema_v1_record_is_exposed_as_note_and_never_rewritten_with_descriptor(self):
        selected = self.select()
        stored_before, version_before = self.store.get_state(self.repo._key(self.workflow_id))
        public = self.repo.get(self.workflow_id)
        self.assertEqual("note", public["source_kind"])
        self.assertEqual(self.source_id, public["source_id"])
        self.assertNotIn("_persisted_snapshot", public)
        request_id = str(uuid4())
        self.repo.authorize_source_checked(self.workflow_id, request_id=request_id,
            expected_version=selected["version"], source_sha256=selected["source_sha256"],
            local_model="qwen3:8b", confirmed=True)
        legacy_event = next(event for event in self.store.list_events()
            if event.event_id == f"note-workflow-control:{request_id}")
        self.assertEqual({"operation": "authorize_source", "payload_sha256": self.repo._binding(
            "authorize_source", {"workflow_id": self.workflow_id, "expected_version": selected["version"],
                "source_sha256": selected["source_sha256"], "local_model": "qwen3:8b", "confirmed": True})["payload_sha256"]},
            legacy_event.payload["_idempotency_payload"])
        self.assertEqual(self.repo.authorize_source_checked(self.workflow_id, request_id=request_id,
            expected_version=selected["version"], source_sha256=selected["source_sha256"],
            local_model="qwen3:8b", confirmed=True),
            self.repo.authorize_source_checked(self.workflow_id, request_id=request_id,
                expected_version=selected["version"], source_sha256=selected["source_sha256"],
                local_model="qwen3:8b", confirmed=True))
        stored_after, version_after = self.store.get_state(self.repo._key(self.workflow_id))
        self.assertEqual(set(stored_before), set(stored_after))
        self.assertEqual(1, version_after - version_before)
        self.assertNotIn("source_kind", stored_after)
        self.assertEqual("source_authorized", stored_after["state"])

    def test_literal_m22_schema_v1_fixture_keeps_exact_shape_and_attention_codes_are_fixed(self):
        workflow_id = "d14e9e48-30ad-4c1b-a036-099b12cf49d0"
        now = "2026-10-28T12:00:00+00:00"
        legacy = {
            "schema_version": 1, "workflow_type": "note_summary", "workflow_id": workflow_id,
            "goal_id": f"note-workflow:{workflow_id}", "state": "source_selected", "paused": False,
            "source_note_id": self.source_id, "source_filename": "source.md",
            "source_sha256": hashlib.sha256(self.source_body.encode()).hexdigest(),
            "source_chars": len(self.source_body), "source_utf8_bytes": len(self.source_body.encode()),
            "local_model": None, "source_authorized_at": None, "candidate_revision": 0,
            "candidate_filename": None, "candidate_sha256": None, "candidate_chars": 0,
            "candidate_utf8_bytes": 0, "draft_status": "none", "generation_status": "idle",
            "generation_claim_id": None, "generation_owner_id": None, "generation_parent_run_id": None,
            "generation_scheduler_run_id": None, "generation_attempts": 0, "save_requested": False,
            "save_request_id": None, "save_execution_status": "idle", "action_id": None,
            "saved_note_id": None, "error_code": None, "created_at": now, "updated_at": now,
            "candidate_verified_at": None, "saved_verified_at": None,
        }
        self.assertEqual(_FIELDS, set(legacy))
        self.state(f"note-workflow:{workflow_id}", legacy)
        raw_before, version_before = self.store.get_state(f"note-workflow:{workflow_id}")
        self.assertEqual(legacy, raw_before)
        public = self.repo.get(workflow_id)
        self.assertEqual(("note", self.source_id, "source_selected"),
                         (public["source_kind"], public["source_id"], public["state"]))
        self.assertEqual((raw_before, version_before), self.store.get_state(f"note-workflow:{workflow_id}"))
        for code in ("workflow_context_exceeded", "workflow_context_preflight_unavailable"):
            result = self.repo.attention_checked(workflow_id, request_id=str(uuid4()),
                expected_version=version_before, error_code=code)
            self.assertEqual(("needs_attention", code), (result["workflow"]["state"], result["workflow"]["error_code"]))
            # Exercise the second fixed code from the newly persisted state.
            version_before = result["workflow"]["version"]
            workflow_id = result["workflow"]["workflow_id"]

    def test_windows_acl_validator_requires_exact_principals_masks_and_flags(self):
        from autonomous_ai.note_workflow_sources import _FULL_CONTROL, _OBJECT_INHERIT_ACE, _CONTAINER_INHERIT_ACE
        allowed = {"S-1-5-18", "S-1-5-32-544", "S-1-5-21-1"}
        exact = [(sid, _FULL_CONTROL, _OBJECT_INHERIT_ACE | _CONTAINER_INHERIT_ACE) for sid in allowed]
        PrivateWorkflowFiles._validate_acl_entries("S-1-5-21-1", allowed, directory=True,
            protected=True, entries=exact)
        for bad in ([(sid, 0x100000, flags) for sid, _, flags in exact],
                    [(sid, mask, 0) for sid, mask, _ in exact], exact + [("S-1-5-11", _FULL_CONTROL, 3)]):
            with self.assertRaises(OSError):
                PrivateWorkflowFiles._validate_acl_entries("S-1-5-21-1", allowed, directory=True,
                    protected=True, entries=bad)

    @unittest.skipUnless(os.name == "nt", "Windows ACL traversal test")
    def test_windows_acl_enumeration_error_fails_before_upload_intent(self):
        request_id = str(uuid4())
        with patch("autonomous_ai.note_workflow_sources.os.scandir", side_effect=PermissionError("denied")):
            self.error("workflow_source_stage_uncertain", lambda: self.repo.stage_uploaded_source_checked(
                str(uuid4()), request_id=request_id, filename="source.txt", raw=b"valid source text"))
        self.assertIsNone(self.store.get_state(f"note-workflow-control:receipt:{request_id}"))

    @unittest.skipUnless(os.name == "nt", "Windows ACL race test")
    def test_windows_acl_identity_change_fails_closed(self):
        root = Path(self.temp.name) / "acl-race"
        root.mkdir()
        target = root / "item.txt"
        target.write_text("original", encoding="utf-8")
        original = PrivateWorkflowFiles._windows_acl_open
        replaced = Path(self.temp.name) / "replacement.txt"
        replaced.write_text("replacement", encoding="utf-8")
        changed = False

        def racing_open(path, expected, *, directory):
            nonlocal changed
            if path == target and not changed:
                changed = True
                os.replace(replaced, target)
            return original(path, expected, directory=directory)

        with patch.object(PrivateWorkflowFiles, "_windows_acl_open", side_effect=racing_open):
            with self.assertRaises(PermissionError):
                PrivateWorkflowFiles._windows_harden(root)

    def test_private_candidate_verified_reopen_edit_revision_and_catalog_isolation(self):
        candidate = self.candidate()
        read = self.repo.read_candidate(self.workflow_id, candidate_revision=1)
        self.assertEqual(self.candidate_body, read["content"])
        self.assertEqual("candidate_ready", candidate["state"])
        self.assertEqual(1, len(NotesRepository(self.store, self.root).list_notes()))
        self.assertEqual("awaiting_confirmation", self.store.get_state(f"goal:{candidate['goal_id']}")[0]["status"])
        self.store.close()
        self.store = SQLiteStore(self.database)
        self.repo = NoteWorkflowRepository(self.store, self.root)
        self.assertEqual(read, self.repo.read_candidate(self.workflow_id, candidate_revision=1))
        edit = self.repo.write_candidate_checked(self.workflow_id, "edited.md", self.candidate_body,
            request_id=str(uuid4()), expected_version=candidate["version"])["workflow"]
        self.assertEqual(2, edit["candidate_revision"])
        self.assertEqual(2, len(list(self.repo.drafts.root.iterdir())))
        encoded_states = json.dumps(self.store.list_states(), ensure_ascii=False)
        encoded_events = json.dumps([e.payload for e in self.store.list_events()], ensure_ascii=False)
        for private in (self.source_body, self.candidate_body):
            self.assertNotIn(private, encoded_states)
            self.assertNotIn(private, encoded_events)
        self.assertNotIn("content", self.repo.list_workflows()[0])

    def test_model_publish_exact_retry_and_changed_payload_conflict(self):
        claimed = self.claim()
        kwargs = dict(claim_id=claimed["generation_claim_id"], content=self.candidate_body, local_model="qwen3:8b")
        result = self.repo.publish_candidate_checked(self.workflow_id, **kwargs)
        self.assertEqual(result, self.repo.publish_candidate_checked(self.workflow_id, **kwargs))
        self.error("workflow_request_conflict", lambda: self.repo.publish_candidate_checked(self.workflow_id,
            **{**kwargs, "content": "changed"}))
        self.assertEqual(1, len(list(self.repo.drafts.root.iterdir())))

    def test_source_change_prevents_authorization_model_read_and_save(self):
        selected = self.select()
        (self.root / "source.md").write_text("changed", encoding="utf-8")
        self.error("workflow_source_changed", lambda: self.repo.authorize_source_checked(self.workflow_id,
            request_id=str(uuid4()), expected_version=selected["version"], source_sha256=selected["source_sha256"],
            local_model="qwen3:8b", confirmed=True))
        self.assertIsNone(self.store.get_state(f"goal:{selected['goal_id']}"))

    def test_source_and_candidate_tamper_are_rechecked_before_save(self):
        candidate = self.candidate()
        draft = self.repo.drafts.root / self.repo._draft_filename(candidate)
        draft.write_text("tampered", encoding="utf-8")
        self.error("workflow_candidate_changed", lambda: self.repo.prepare_save_checked(self.workflow_id,
            request_id=str(uuid4()), expected_version=candidate["version"], candidate_revision=1,
            candidate_sha256=candidate["candidate_sha256"], confirmed=True))
        draft.unlink()
        self.error("workflow_candidate_missing", lambda: self.repo.read_candidate(self.workflow_id, candidate_revision=1))
        (self.root / "source.md").unlink()
        self.error("workflow_source_missing", lambda: self.repo.read_authorized_source(self.workflow_id))

    def test_pause_continue_and_attention_use_cas_and_map_goal(self):
        authorized = self.authorize()
        request_id = str(uuid4())
        paused = self.repo.pause_checked(self.workflow_id, request_id=request_id,
            expected_version=authorized["version"])
        self.assertEqual(paused, self.repo.pause_checked(self.workflow_id,
            request_id=request_id, expected_version=authorized["version"]))
        self.error("workflow_paused", lambda: self.repo.read_authorized_source(self.workflow_id))
        self.assertEqual("paused", self.store.get_state(f"goal:{authorized['goal_id']}")[0]["status"])
        self.error("workflow_state_conflict", lambda: self.repo.continue_checked(self.workflow_id,
            request_id=str(uuid4()), expected_version=authorized["version"]))
        resumed = self.repo.continue_checked(self.workflow_id, request_id=str(uuid4()),
            expected_version=paused["workflow"]["version"])["workflow"]
        attention = self.repo.attention_checked(self.workflow_id, request_id=str(uuid4()),
            expected_version=resumed["version"], error_code="workflow_model_unavailable")["workflow"]
        self.assertEqual("needs_attention", attention["state"])
        resumed = self.repo.continue_checked(self.workflow_id, request_id=str(uuid4()), expected_version=attention["version"])["workflow"]
        self.assertEqual("source_authorized", resumed["state"])

    def test_interrupted_generation_requires_explicit_continue_and_keeps_attempt_budget(self):
        claimed = self.claim()
        request_id = str(uuid4())
        kwargs = dict(request_id=request_id, expected_version=claimed["version"],
            claim_id=claimed["generation_claim_id"], owner_id=str(uuid4()), parent_run_id=self.parent_id)
        result = self.repo.recover_interrupted_generation(self.workflow_id, **kwargs)
        self.assertEqual(result, self.repo.recover_interrupted_generation(self.workflow_id, **kwargs))
        self.error("workflow_invalid_transition", lambda: self.repo.claim_generation(self.workflow_id,
            expected_version=result["workflow"]["version"], parent_run_id=self.parent_id, owner_id=self.owner_id))
        resumed = self.repo.continue_checked(self.workflow_id, request_id=str(uuid4()),
            expected_version=result["workflow"]["version"])["workflow"]
        self.assertEqual(1, resumed["generation_attempts"])

    def test_interrupted_draft_never_replays_even_when_matching_file_exists(self):
        claimed = self.claim()
        with patch("autonomous_ai.note_workflows.os.fsync", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                self.repo.publish_candidate_checked(self.workflow_id, claim_id=claimed["generation_claim_id"],
                    content=self.candidate_body, local_model="qwen3:8b")
        current = self.repo.get(self.workflow_id)
        self.assertEqual(("needs_attention", "uncertain"), (current["state"], current["draft_status"]))
        self.assertEqual(self.candidate_body, next(self.repo.drafts.root.iterdir()).read_text(encoding="utf-8"))
        self.error("workflow_draft_uncertain", lambda: self.repo.publish_candidate_checked(self.workflow_id,
            claim_id=claimed["generation_claim_id"], content=self.candidate_body, local_model="qwen3:8b"))
        self.assertEqual(1, len(list(self.repo.drafts.root.iterdir())))

    def test_generation_pause_race_blocks_atomic_draft_publication(self):
        claimed = self.claim()
        original = self.store.update_states_with_idempotent_event

        def race(**kwargs):
            if kwargs["event_type"] == "note_workflow.draft_prepared":
                self.state("autonomy:control", {"command": "pause"})
            return original(**kwargs)

        with patch.object(self.store, "update_states_with_idempotent_event", side_effect=race):
            self.error("workflow_state_conflict", lambda: self.repo.publish_candidate_checked(self.workflow_id,
                claim_id=claimed["generation_claim_id"], content=self.candidate_body, local_model="qwen3:8b"))
        self.assertFalse(self.repo.drafts.root.exists())

    def test_save_binding_stale_snapshot_edit_rejects_and_verified_note_closes_both(self):
        queued = self.queued()
        action_id = str(uuid4())
        bound = self.repo.bind_action_checked(self.workflow_id, request_id=str(uuid4()),
            expected_version=queued["version"], action_id=action_id, candidate_revision=1,
            candidate_sha256=queued["candidate_sha256"])["workflow"]
        binding = self.repo.current_save_binding(self.workflow_id, action_id=action_id)
        encoded = json.dumps({"filename": binding["filename"], "content": binding["content"]},
            ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
        self.assertEqual(hashlib.sha256(encoded).hexdigest(), binding["arguments_sha256"])
        note_tool = WorkspaceCreateNoteTool(self.store, self.root)
        self.error("workflow_save_uncertain", lambda: self.repo.saved_verified_checked(self.workflow_id,
            request_id=str(uuid4()), expected_version=bound["version"], action_id=action_id, note_id=action_id))
        result = note_tool.execute({"filename": binding["filename"], "content": binding["content"]}, action_id=action_id)
        self.assertTrue(note_tool.verify({"filename": binding["filename"], "content": binding["content"]}, result))
        saved = self.repo.saved_verified_checked(self.workflow_id, request_id=str(uuid4()),
            expected_version=bound["version"], action_id=action_id, note_id=action_id)["workflow"]
        self.assertEqual("saved_verified", saved["state"])
        self.assertEqual("completed", self.store.get_state(f"goal:{saved['goal_id']}")[0]["status"])
        self.error("workflow_invalid_transition", lambda: self.repo.continue_checked(self.workflow_id,
            request_id=str(uuid4()), expected_version=saved["version"]))

    def test_edit_invalidates_action_and_atomic_guard_snapshot(self):
        queued = self.queued()
        action_id = str(uuid4())
        # The approval layer has already transitioned the goal before binding.
        key = f"goal:{queued['goal_id']}"
        goal, _ = self.store.get_state(key)
        self.state(key, {**goal, "status": "awaiting_confirmation"})
        before = self.store.get_state(key)[1]
        bound = self.repo.bind_action_checked(self.workflow_id, request_id=str(uuid4()),
            expected_version=queued["version"], action_id=action_id, candidate_revision=1,
            candidate_sha256=queued["candidate_sha256"])["workflow"]
        self.assertEqual(before, self.store.get_state(key)[1])
        snapshot = self.repo.approval_guard_snapshot(self.workflow_id, action_id)
        edited = self.repo.write_candidate_checked(self.workflow_id, "different.md", "Changed draft",
            request_id=str(uuid4()), expected_version=bound["version"])["workflow"]
        self.assertIsNone(edited["action_id"])
        self.error("workflow_binding_mismatch", lambda: self.repo.current_save_binding(self.workflow_id, action_id=action_id))
        with self.assertRaises((StateSnapshotConflict, StateVersionConflict)):
            self.store.update_states_with_idempotent_event(event_id="fake-claim", event_type="test.guard",
                event_payload={}, idempotency_payload={}, correlation_id="test",
                expected_states={self.repo._key(self.workflow_id): snapshot, "test.receipt": (None, 0)},
                state_updates={"test.receipt": {}}, receipt_state_key="test.receipt")

    def test_denial_guard_returns_pure_atomic_cancellation_update(self):
        queued = self.queued()
        action_id = str(uuid4())
        self.state(f"goal:{queued['goal_id']}", {**self.store.get_state(f"goal:{queued['goal_id']}")[0],
            "status": "awaiting_confirmation"})
        self.repo.bind_action_checked(self.workflow_id, request_id=str(uuid4()),
            expected_version=queued["version"], action_id=action_id, candidate_revision=1,
            candidate_sha256=queued["candidate_sha256"])
        workflow_key = self.repo._key(self.workflow_id)
        goal_key = f"goal:{queued['goal_id']}"
        workflow_before = self.store.get_state(workflow_key)
        goal_before = self.store.get_state(goal_key)
        snapshot, cancelled = self.repo.denial_guard_update(self.workflow_id, action_id)
        self.assertEqual(workflow_before, snapshot)
        self.assertEqual("cancelled", cancelled["state"])
        self.assertFalse(cancelled["save_requested"])
        self.assertEqual(action_id, cancelled["action_id"])
        self.assertEqual("idle", cancelled["save_execution_status"])
        self.assertEqual(workflow_before, self.store.get_state(workflow_key))
        self.assertEqual(goal_before, self.store.get_state(goal_key))
        self.assertEqual(1, len(list(self.repo.drafts.root.iterdir())))
        goal_updates, goal_update = self.repo._goal_update(cancelled)
        self.assertEqual(goal_before, goal_updates[goal_key])
        self.assertEqual("cancelled", goal_update[goal_key]["status"])

    def test_denial_guard_rejects_stale_action_and_non_pending_or_uncertain_workflow(self):
        queued = self.queued()
        action_id = str(uuid4())
        self.repo.bind_action_checked(self.workflow_id, request_id=str(uuid4()),
            expected_version=queued["version"], action_id=action_id, candidate_revision=1,
            candidate_sha256=queued["candidate_sha256"])
        self.error("workflow_binding_mismatch", lambda: self.repo.denial_guard_update(
            self.workflow_id, str(uuid4())))
        before = self.repo.get(self.workflow_id)
        self.assertEqual("awaiting_save_approval", before["state"])
        self.assertEqual("idle", before["save_execution_status"])

        snapshot, executing = self.repo.execution_guard_update(self.workflow_id, action_id)
        self.store.update_states_with_idempotent_event(event_id="test.denial-executing",
            event_type="test.denial_executing", event_payload={}, idempotency_payload={},
            correlation_id="test", expected_states={self.repo._key(self.workflow_id): snapshot,
                "test.denial-executing.receipt": (None, 0)},
            state_updates={self.repo._key(self.workflow_id): executing,
                "test.denial-executing.receipt": {}}, receipt_state_key="test.denial-executing.receipt")
        self.error("workflow_save_uncertain", lambda: self.repo.denial_guard_update(
            self.workflow_id, action_id))

    def test_invalid_output_limits_and_cancel_retain_private_draft_without_resurrection(self):
        claimed = self.claim()
        for body, code in (("", "workflow_output_invalid"), ("x" * 16001, "workflow_output_too_large"), ("\ud800", "workflow_output_invalid")):
            self.error(code, lambda: self.repo.publish_candidate_checked(self.workflow_id,
                claim_id=claimed["generation_claim_id"], content=body, local_model="qwen3:8b"))
        current = self.repo.publish_candidate_checked(self.workflow_id, claim_id=claimed["generation_claim_id"],
            content=self.candidate_body, local_model="qwen3:8b")["workflow"]
        cancelled = self.repo.cancel_checked(self.workflow_id, request_id=str(uuid4()),
            expected_version=current["version"])["workflow"]
        self.assertEqual("cancelled", cancelled["state"])
        self.assertTrue(next(self.repo.drafts.root.iterdir()).is_file())
        self.assertEqual("cancelled", self.store.get_state(f"goal:{cancelled['goal_id']}")[0]["status"])

    def test_lost_approval_requires_new_explicit_review_and_save_request_to_wake_goal(self):
        queued = self.queued()
        old_action = str(uuid4())
        bound = self.repo.bind_action_checked(self.workflow_id, request_id=str(uuid4()),
            expected_version=queued["version"], action_id=old_action, candidate_revision=1,
            candidate_sha256=queued["candidate_sha256"])["workflow"]
        attention = self.repo.attention_checked(self.workflow_id, request_id=str(uuid4()),
            expected_version=bound["version"], error_code="workflow_approval_lost")["workflow"]
        review = self.repo.continue_checked(self.workflow_id, request_id=str(uuid4()),
            expected_version=attention["version"])["workflow"]
        self.assertEqual("candidate_ready", review["state"])
        self.assertIsNone(review["action_id"])
        self.assertIsNone(review["save_request_id"])
        self.assertFalse(review["save_requested"])
        goal_key = f"goal:{review['goal_id']}"
        self.assertEqual("awaiting_confirmation", self.store.get_state(goal_key)[0]["status"])
        self.error("workflow_binding_mismatch", lambda: self.repo.current_save_binding(self.workflow_id, action_id=old_action))
        fresh = self.repo.prepare_save_checked(self.workflow_id, request_id=str(uuid4()),
            expected_version=review["version"], candidate_revision=1,
            candidate_sha256=review["candidate_sha256"], confirmed=True)["workflow"]
        self.assertEqual("in_progress", self.store.get_state(goal_key)[0]["status"])
        self.assertTrue(fresh["save_requested"])
        self.assertIsNone(fresh["action_id"])
        self.error("workflow_binding_mismatch", lambda: self.repo.current_save_binding(self.workflow_id, action_id=old_action))

    def test_two_generation_attempts_are_retained_after_interruption_and_never_exceeded(self):
        first = self.claim()
        first_failed = self.repo.recover_interrupted_generation(self.workflow_id, request_id=str(uuid4()),
            expected_version=first["version"], owner_id=str(uuid4()))["workflow"]
        continued = self.repo.continue_checked(self.workflow_id, request_id=str(uuid4()),
            expected_version=first_failed["version"])["workflow"]
        second = self.repo.claim_generation(self.workflow_id, expected_version=continued["version"],
            parent_run_id=self.parent_id, owner_id=self.owner_id)["workflow"]
        failed = self.repo.recover_interrupted_generation(self.workflow_id, request_id=str(uuid4()),
            expected_version=second["version"], owner_id=str(uuid4()))["workflow"]
        self.assertEqual(2, failed["generation_attempts"])
        self.error("workflow_budget_exhausted", lambda: self.repo.continue_checked(self.workflow_id,
            request_id=str(uuid4()), expected_version=failed["version"]))

    def test_scheduler_control_race_and_expired_owner_cannot_claim_or_publish(self):
        authorized = self.authorize()
        original = self.store.update_states_with_idempotent_event

        def race(**kwargs):
            if kwargs["event_type"] == "note_workflow.claim_generation":
                self.state("scheduler:control", {"command": "pause"})
            return original(**kwargs)

        with patch.object(self.store, "update_states_with_idempotent_event", side_effect=race):
            self.error("workflow_state_conflict", lambda: self.repo.claim_generation(self.workflow_id,
                expected_version=authorized["version"], parent_run_id=self.parent_id, owner_id=self.owner_id))
        self.state("scheduler:control", {"command": "run"})
        claimed = self.repo.claim_generation(self.workflow_id, expected_version=authorized["version"],
            parent_run_id=self.parent_id, owner_id=self.owner_id)["workflow"]
        self.assertEqual(self.scheduler_id, claimed["generation_scheduler_run_id"])
        lease, _ = self.store.get_state("scheduler:lease")
        self.state("scheduler:lease", {**lease, "owner_id": str(uuid4())})
        self.error("workflow_paused", lambda: self.repo.publish_candidate_checked(self.workflow_id,
            claim_id=claimed["generation_claim_id"], content=self.candidate_body, local_model="qwen3:8b"))
        self.assertFalse(self.repo.drafts.root.exists())

    def test_lifecycle_pause_racing_final_publish_leaves_only_uncertain_private_file(self):
        claimed = self.claim()
        original = self.store.update_states_with_idempotent_event

        def race(**kwargs):
            if kwargs["event_type"] == "note_workflow.write_candidate":
                self.state("scheduler:control", {"command": "pause"})
            return original(**kwargs)

        with patch.object(self.store, "update_states_with_idempotent_event", side_effect=race):
            self.error("workflow_draft_uncertain", lambda: self.repo.publish_candidate_checked(self.workflow_id,
                claim_id=claimed["generation_claim_id"], content=self.candidate_body, local_model="qwen3:8b"))
        current = self.repo.get(self.workflow_id)
        self.assertEqual(("needs_attention", "uncertain"), (current["state"], current["draft_status"]))
        self.assertEqual(1, len(list(self.repo.drafts.root.iterdir())))

    def test_atomic_execution_freeze_blocks_edit_and_uncertain_binding_is_preserved(self):
        queued = self.queued()
        action_id = str(uuid4())
        self.repo.bind_action_checked(self.workflow_id, request_id=str(uuid4()),
            expected_version=queued["version"], action_id=action_id, candidate_revision=1,
            candidate_sha256=queued["candidate_sha256"])
        snapshot, executing = self.repo.execution_guard_update(self.workflow_id, action_id)
        self.store.update_states_with_idempotent_event(event_id="test.atomic-begin", event_type="test.begin",
            event_payload={}, idempotency_payload={}, correlation_id="test",
            expected_states={self.repo._key(self.workflow_id): snapshot, "test.begin.receipt": (None, 0)},
            state_updates={self.repo._key(self.workflow_id): executing, "test.begin.receipt": {}},
            receipt_state_key="test.begin.receipt")
        current = self.repo.get(self.workflow_id)
        self.error("workflow_invalid_transition", lambda: self.repo.pause_checked(self.workflow_id,
            request_id=str(uuid4()), expected_version=current["version"]))
        self.error("workflow_invalid_transition", lambda: self.repo.cancel_checked(self.workflow_id,
            request_id=str(uuid4()), expected_version=current["version"]))
        self.error("workflow_save_uncertain", lambda: self.repo.write_candidate_checked(self.workflow_id,
            "changed.md", "attempted replacement", request_id=str(uuid4()), expected_version=current["version"]))
        attention = self.repo.attention_checked(self.workflow_id, request_id=str(uuid4()),
            expected_version=current["version"], error_code="workflow_save_uncertain")["workflow"]
        self.error("workflow_save_uncertain", lambda: self.repo.write_candidate_checked(self.workflow_id,
            "changed.md", "attempted replacement", request_id=str(uuid4()), expected_version=attention["version"]))
        self.error("workflow_invalid_transition", lambda: self.repo.continue_checked(self.workflow_id,
            request_id=str(uuid4()), expected_version=attention["version"]))
        self.error("workflow_invalid_transition", lambda: self.repo.pause_checked(self.workflow_id,
            request_id=str(uuid4()), expected_version=attention["version"]))
        self.error("workflow_invalid_transition", lambda: self.repo.cancel_checked(self.workflow_id,
            request_id=str(uuid4()), expected_version=attention["version"]))
        self.assertEqual(action_id, self.repo.get(self.workflow_id)["action_id"])
        self.assertEqual(1, len(list(self.repo.drafts.root.iterdir())))

    def test_scheduler_lease_takeover_after_draft_lands_blocks_final_publish(self):
        claimed = self.claim()
        original = self.store.update_states_with_idempotent_event
        draft_root = self.repo.drafts.root

        def take_over_before_final_publish(**kwargs):
            if kwargs["event_type"] == "note_workflow.write_candidate":
                self.assertEqual(1, len(list(draft_root.iterdir())))
                lease, _ = self.store.get_state("scheduler:lease")
                self.state("scheduler:lease", {**lease, "owner_id": str(uuid4())})
            return original(**kwargs)

        with patch.object(self.store, "update_states_with_idempotent_event",
                          side_effect=take_over_before_final_publish):
            self.error("workflow_draft_uncertain", lambda: self.repo.publish_candidate_checked(
                self.workflow_id, claim_id=claimed["generation_claim_id"],
                content=self.candidate_body, local_model="qwen3:8b"))

        workflow = self.repo.get(self.workflow_id)
        self.assertEqual(("needs_attention", "uncertain"),
                         (workflow["state"], workflow["draft_status"]))
        self.assertEqual(1, len(list(draft_root.iterdir())))
        self.error("workflow_draft_uncertain", lambda: self.repo.publish_candidate_checked(
            self.workflow_id, claim_id=claimed["generation_claim_id"],
            content=self.candidate_body, local_model="qwen3:8b"))


if __name__ == "__main__":
    unittest.main()
