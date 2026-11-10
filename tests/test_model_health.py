"""Tests for bounded local-model health monitoring and recovery."""

import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import urlopen
from unittest.mock import patch

from autonomous_ai.model_health import (HTTPModelHealthProbe, LocalModelGuardian,
                                         health_url_for, model_health_status)
from autonomous_ai.store import SQLiteStore


class FakeResponse:
    def __init__(self, body=b'{"status":"ok"}', status=200):
        self.body, self.status = body, status

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def read(self, _limit):
        return self.body


class ModelHealthTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp.name) / "health.sqlite3"

    def tearDown(self):
        self.temp.cleanup()

    def test_health_url_and_strict_response_parsing(self):
        self.assertEqual("http://127.0.0.1:8080/health",
                         health_url_for("http://127.0.0.1:8080/v1"))
        probe = HTTPModelHealthProbe("http://127.0.0.1:8080/v1", timeout_seconds=1)
        with patch("autonomous_ai.model_health.urlopen", return_value=FakeResponse()):
            self.assertEqual((True, None), probe())
        with patch("autonomous_ai.model_health.urlopen",
                   return_value=FakeResponse(b"not-json")):
            self.assertEqual((False, "invalid_response"), probe())

    def test_http_503_closes_real_http_error_response(self):
        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                self.send_response(503, "unavailable")
                self.send_header("Content-Length", "12")
                self.end_headers()
                self.wfile.write(b"secret body!")

            def log_message(self, *_args):
                pass

        server = HTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        captured = {}
        real_urlopen = urlopen

        def capture_http_error(*args, **kwargs):
            try:
                return real_urlopen(*args, **kwargs)
            except HTTPError as error:
                captured["error"] = error
                captured["fp"] = error.fp
                raise

        try:
            probe = HTTPModelHealthProbe(
                f"http://127.0.0.1:{server.server_port}/v1", timeout_seconds=2)
            with patch("autonomous_ai.model_health.urlopen", side_effect=capture_http_error):
                self.assertEqual((False, "http_503"), probe())
            self.assertTrue(captured["fp"].isclosed())
            self.assertTrue(captured["error"].fp.isclosed())
        finally:
            server.shutdown()
            server.server_close()
            thread.join()

    def test_restart_waits_for_threshold_and_obeys_daily_limit_across_runs(self):
        restart_calls = []

        def run_guardian(store, count):
            stop = threading.Event()
            calls = 0

            def probe():
                nonlocal calls
                calls += 1
                if calls >= count:
                    stop.set()
                return False, "unavailable"

            guardian = LocalModelGuardian(store, probe, interval_seconds=0.001,
                failure_threshold=2, launcher=lambda: restart_calls.append("start") or True,
                restart_enabled=True, restart_cooldown_seconds=0,
                restart_daily_limit=1, heartbeat_seconds=60)
            return guardian.run(stop)

        with SQLiteStore(self.db_path) as store:
            first = run_guardian(store, 3)
            second = run_guardian(store, 2)
            events = [event for event in store.list_events()
                      if event.event_type == "model.restart_attempted"]
            state = model_health_status(store)

        self.assertEqual(["start"], restart_calls)
        self.assertEqual(1, len(events))
        self.assertEqual(1, first["restart_count"])
        self.assertEqual(1, second["restart_count"])
        self.assertEqual(1, state["restart_count"])

    def test_restart_disabled_records_health_but_never_calls_launcher(self):
        stop = threading.Event()
        launcher_calls = []

        def probe():
            stop.set()
            return False, "unavailable"

        with SQLiteStore(self.db_path) as store:
            result = LocalModelGuardian(store, probe, interval_seconds=0.001,
                failure_threshold=1, launcher=lambda: launcher_calls.append(1) or True,
                restart_enabled=False, heartbeat_seconds=60).run(stop)
            state = model_health_status(store)

        self.assertEqual([], launcher_calls)
        self.assertEqual("unhealthy", result["last_health"])
        self.assertEqual("unhealthy", state["status"])
        self.assertEqual("unavailable", state["error_code"])

    def test_restart_enabled_requires_explicit_launcher(self):
        with SQLiteStore(self.db_path) as store:
            with self.assertRaises(ValueError):
                LocalModelGuardian(store, lambda: (True, None), restart_enabled=True)


if __name__ == "__main__":
    unittest.main()
