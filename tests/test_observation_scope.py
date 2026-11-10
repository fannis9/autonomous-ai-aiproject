"""Focused checks for pre-capture foreground observation scope."""

import base64
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from uuid import uuid4

from autonomous_ai.config import Settings
from autonomous_ai.dashboard import DashboardActionError, DashboardService
from autonomous_ai.desktop import (DesktopObservation, ForegroundWindowIdentity,
                                   ObservationError, WindowsUIAObserver)
from autonomous_ai.observation_scope import (
    ObservationScopeBlocked, ObservationScopeIdempotencyConflict,
    ObservationScopePolicy, ObservationScopeRule, ObservationScopeStore,
    evaluate_observation_scope)
from autonomous_ai.store import SQLiteStore
from autonomous_ai.supervisor import ForegroundUIASource


class RecordingObserver:
    def __init__(self, identity: ForegroundWindowIdentity):
        self.identity = identity
        self.inspect_calls = 0
        self.capture_calls = 0
        self.expected = None

    def inspect_foreground(self):
        self.inspect_calls += 1
        return self.identity

    def observe_foreground(self, *, expected_identity=None):
        self.capture_calls += 1
        self.expected = expected_identity
        return DesktopObservation("2026-11-04T00:00:00+00:00",
            self.identity.process_id, self.identity.window_title, "private transient body",
            1, False, window_handle=self.identity.window_handle)


class ObservationScopeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.database = Path(self.temp.name) / "scope.sqlite3"
        self.identity = ForegroundWindowIdentity(42, 100, "Quarterly Notes", "notepad.exe")

    def tearDown(self):
        self.temp.cleanup()

    def test_rules_support_default_allow_default_deny_and_deny_precedence(self):
        allow_rule = ObservationScopeRule(str(uuid4()), "allow", "application", "notepad.exe")
        deny_rule = ObservationScopeRule(str(uuid4()), "deny", "window_title", "Quarterly")
        decision = evaluate_observation_scope(
            ObservationScopePolicy("deny", (allow_rule,), 4, None), self.identity)
        self.assertEqual((True, "matched_allow_rule", (allow_rule.rule_id,)),
                         (decision.allowed, decision.reason, decision.matched_rule_ids))
        denied = evaluate_observation_scope(
            ObservationScopePolicy("allow", (allow_rule, deny_rule), 5, None), self.identity)
        self.assertEqual((False, "matched_deny_rule", (deny_rule.rule_id,)),
                         (denied.allowed, denied.reason, denied.matched_rule_ids))
        unknown = ForegroundWindowIdentity(42, 100, "Quarterly Notes", None)
        unavailable = evaluate_observation_scope(
            ObservationScopePolicy("allow", (allow_rule,), 6, None), unknown)
        self.assertEqual((False, "application_identity_unavailable"),
                         (unavailable.allowed, unavailable.reason))

    def test_blocked_window_never_invokes_uia_capture_and_activity_has_hashes_only(self):
        rule = {"rule_id": str(uuid4()), "effect": "deny",
                "target": "application", "value": "notepad.exe"}
        with SQLiteStore(self.database) as store:
            manager = ObservationScopeStore(store)
            manager.replace_checked(request_id=str(uuid4()), expected_version=0,
                default_action="allow", rules=[rule], confirmed=True)
            observer = RecordingObserver(self.identity)
            source = ForegroundUIASource(observer, manager)
            with self.assertRaises(ObservationScopeBlocked):
                source.observe()
            self.assertEqual((1, 0), (observer.inspect_calls, observer.capture_calls))
            activity = manager.get_activity()
            self.assertEqual(("blocked", "matched_deny_rule"),
                             (activity["decision"], activity["reason"]))
            persisted = json.dumps(store.list_states(prefix="supervisor:observation-scope-activity"))
            self.assertNotIn(self.identity.window_title, persisted)
            self.assertNotIn(self.identity.process_name, persisted)
            self.assertNotIn("private transient body", persisted)

    def test_allowed_window_uses_preflight_identity_for_capture(self):
        with SQLiteStore(self.database) as store:
            manager = ObservationScopeStore(store)
            observer = RecordingObserver(self.identity)
            snapshot = ForegroundUIASource(observer, manager).observe()
            self.assertEqual((1, 1), (observer.inspect_calls, observer.capture_calls))
            self.assertEqual(self.identity, observer.expected)
            self.assertEqual("private transient body", snapshot.text)
            self.assertEqual("allowed", manager.get_activity()["decision"])

    def test_uia_helper_is_bound_to_preflight_identity_and_postchecks_result(self):
        script = Path(self.temp.name) / "stub.ps1"
        script.write_text("# fixture", encoding="utf-8")
        payload = {"captured_at": "2026-11-04T00:00:00Z", "process_id": 42,
                   "window_handle": 100, "window_title": "Quarterly Notes",
                   "elements": [], "truncated": False}
        process = Mock(returncode=0)
        process.communicate.return_value = (
            base64.b64encode(json.dumps(payload).encode("utf-8")), b"")
        with patch("autonomous_ai.desktop.subprocess.Popen", return_value=process) as launch:
            WindowsUIAObserver(script_path=script).observe_foreground(
                expected_identity=self.identity)
        command = launch.call_args.args[0]
        self.assertEqual(("42", "100", self.identity.title_sha256),
            (command[command.index("-ExpectedProcessId") + 1],
             command[command.index("-ExpectedWindowHandle") + 1],
             command[command.index("-ExpectedTitleSha256") + 1]))

        changed = {**payload, "window_handle": 101}
        process = Mock(returncode=0)
        process.communicate.return_value = (
            base64.b64encode(json.dumps(changed).encode("utf-8")), b"")
        with patch("autonomous_ai.desktop.subprocess.Popen", return_value=process):
            with self.assertRaises(ObservationError) as error:
                WindowsUIAObserver(script_path=script).observe_foreground(
                    expected_identity=self.identity)
        self.assertEqual("foreground_mismatch", error.exception.error_code)

    def test_checked_replace_is_versioned_replayable_and_conflict_detecting(self):
        request_id = str(uuid4())
        rule = {"rule_id": str(uuid4()), "effect": "allow",
                "target": "window_title", "value": "Notes"}
        with SQLiteStore(self.database) as store:
            manager = ObservationScopeStore(store)
            first = manager.replace_checked(request_id=request_id, expected_version=0,
                default_action="deny", rules=[rule], confirmed=True)
            replay = manager.replace_checked(request_id=request_id, expected_version=0,
                default_action="deny", rules=[rule], confirmed=True)
            self.assertEqual((1, "accepted", "replayed"),
                             (manager.get_policy().version, first["receipt_status"],
                              replay["receipt_status"]))
            with self.assertRaises(ObservationScopeIdempotencyConflict):
                manager.replace_checked(request_id=request_id, expected_version=0,
                    default_action="allow", rules=[], confirmed=True)

    def test_dashboard_exposes_scope_and_checked_update_without_observed_titles(self):
        with patch.dict(os.environ, {"AUTONOMOUS_AI_DB": str(self.database)}, clear=True):
            settings = Settings.from_env()
        service = DashboardService(settings)
        request_id = str(uuid4())
        rule = {"rule_id": str(uuid4()), "effect": "deny",
                "target": "window_title", "value": "Private"}
        result = service.action({"action": "observation_scope_update",
            "request_id": request_id, "expected_version": 0,
            "default_action": "allow", "rules": [rule], "confirmed": True})
        self.assertEqual(("accepted", 1), (result["status"], result["new_version"]))
        scope = service.snapshot()["lifecycle"]["supervisor"]["observation_scope"]
        self.assertEqual((1, "allow", [rule]),
                         (scope["version"], scope["default_action"], scope["rules"]))
        lookup = service.action({"action": "observation_scope_receipt_lookup",
                                 "request_id": request_id})
        self.assertEqual((True, 1), (lookup["found"], lookup["new_version"]))
        with self.assertRaises(DashboardActionError) as stale:
            service.action({"action": "observation_scope_update",
                "request_id": str(uuid4()), "expected_version": 0,
                "default_action": "deny", "rules": [], "confirmed": True})
        self.assertEqual("precondition_failed", stale.exception.code)


if __name__ == "__main__":
    unittest.main()

