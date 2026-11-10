"""Tests for environment-only runtime configuration."""

import os
import io
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from unittest.mock import patch

from autonomous_ai.config import Settings
from autonomous_ai.__main__ import main


class SettingsTests(unittest.TestCase):
    def test_health_guardian_defaults_to_monitor_only(self):
        with patch.dict(os.environ, {}, clear=True):
            settings = Settings.from_env()
        self.assertEqual(10, settings.model_health_interval)
        self.assertEqual(3, settings.model_health_timeout)
        self.assertFalse(settings.model_autorestart_enabled)
        self.assertIsNone(settings.model_restart_script)
        self.assertIsNone(settings.cua_driver_executable)
        self.assertIsNone(settings.cua_driver_socket)
        self.assertIsNone(settings.cua_driver_action_socket)
        self.assertFalse(settings.cua_driver_set_value_enabled)

    def test_cua_driver_configuration_is_explicit_and_inert(self):
        values = {
            "AUTONOMOUS_AI_CUA_DRIVER_EXECUTABLE": r"E:\tools\cua-driver.exe",
            "AUTONOMOUS_AI_CUA_DRIVER_SOCKET": r"\\.\pipe\aiproject-cua-observer",
        }
        with patch.dict(os.environ, values, clear=True):
            settings = Settings.from_env()
        self.assertEqual(Path(r"E:\tools\cua-driver.exe").resolve(),
                         settings.cua_driver_executable)
        self.assertEqual(r"\\.\pipe\aiproject-cua-observer",
                         settings.cua_driver_socket)

    def test_cua_set_value_requires_a_distinct_action_socket(self):
        base = {
            "AUTONOMOUS_AI_CUA_DRIVER_EXECUTABLE": r"E:\tools\cua-driver.exe",
            "AUTONOMOUS_AI_CUA_SET_VALUE_ENABLED": "true",
        }
        with patch.dict(os.environ, base, clear=True):
            with self.assertRaises(ValueError):
                Settings.from_env()
        values = {**base,
            "AUTONOMOUS_AI_CUA_DRIVER_SOCKET": r"\\.\pipe\observe",
            "AUTONOMOUS_AI_CUA_DRIVER_ACTION_SOCKET": r"\\.\pipe\act"}
        with patch.dict(os.environ, values, clear=True):
            settings = Settings.from_env()
        self.assertTrue(settings.cua_driver_set_value_enabled)
        self.assertEqual(r"\\.\pipe\act", settings.cua_driver_action_socket)

    def test_autorestart_requires_explicit_script(self):
        with patch.dict(os.environ, {"AUTONOMOUS_AI_MODEL_AUTORESTART": "true"},
                        clear=True):
            with self.assertRaises(ValueError):
                Settings.from_env()

    def test_restart_policy_is_parsed_without_executing_script(self):
        values = {
            "AUTONOMOUS_AI_MODEL_AUTORESTART": "yes",
            "AUTONOMOUS_AI_MODEL_RESTART_SCRIPT": r"E:\model\start.ps1",
            "AUTONOMOUS_AI_MODEL_RESTART_FAILURE_THRESHOLD": "4",
            "AUTONOMOUS_AI_MODEL_RESTART_COOLDOWN": "90",
            "AUTONOMOUS_AI_MODEL_RESTART_DAILY_LIMIT": "2",
        }
        with patch.dict(os.environ, values, clear=True):
            settings = Settings.from_env()
        self.assertTrue(settings.model_autorestart_enabled)
        self.assertEqual(Path(r"E:\model\start.ps1"), settings.model_restart_script)
        self.assertEqual(4, settings.model_restart_failure_threshold)
        self.assertEqual(90, settings.model_restart_cooldown)
        self.assertEqual(2, settings.model_restart_daily_limit)

    def test_cli_reports_invalid_configuration_without_traceback(self):
        output = io.StringIO()
        with patch.dict(os.environ, {"AUTONOMOUS_AI_MODEL_AUTORESTART": "true"},
                        clear=True), redirect_stderr(output):
            result = main(["demo"])
        self.assertEqual(2, result)
        self.assertIn("Configuration error", output.getvalue())
        self.assertNotIn("Traceback", output.getvalue())


if __name__ == "__main__":
    unittest.main()
