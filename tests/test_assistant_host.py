import threading
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch
from http.server import BaseHTTPRequestHandler

from autonomous_ai.assistant_host import AssistantApplication
from autonomous_ai import dashboard as dashboard_module


class _Dashboard:
    def __init__(self, events, *, start_error=False, interrupt_wait=False,
                 drain_timeout=False, drain_entered=None, drain_release=None):
        self.events = events
        self.start_error = start_error
        self.interrupt_wait = interrupt_wait
        self.drain_timeout = drain_timeout
        self.drain_entered = drain_entered
        self.drain_release = drain_release
        self.exited = threading.Event()
        self.started = threading.Event()
        self.closed = False
        self.admission_open = True
        self.has_autonomy_dependency = False

    def start(self):
        self.events.append("dashboard_start")
        self.started.set()
        if self.start_error:
            raise OSError("private bind detail")

    def wait(self, timeout):
        if self.interrupt_wait:
            raise KeyboardInterrupt
        return self.exited.wait(timeout)

    def shutdown(self):
        self.events.append("dashboard_shutdown")
        self.admission_open = False
        self.exited.set()

    def drain(self, timeout):
        self.events.append("drain_start")
        if self.drain_entered is not None:
            self.drain_entered.set()
        if self.drain_release is not None and self.drain_release.wait(timeout):
            self.events.append("handler_exit")
            return True
        if self.drain_timeout:
            self.events.append("drain_timeout")
        return not self.drain_timeout

    def abort_handlers(self):
        self.events.append("abort_handlers")

    def close(self):
        self.events.append("dashboard_close")
        self.closed = True


class AssistantHostTests(unittest.TestCase):
    def test_bridge_generation_is_revoked_before_dashboard_shutdown_and_drain(self):
        events = []

        class Bridge:
            def revoke(self): events.append("bridge_revoke")

        dashboard = _Dashboard(events)
        stop = threading.Event()
        def autonomy(stop_event):
            stop_event.wait(1)
            return {"status": "stopped"}
        app = AssistantApplication(autonomy_runner=autonomy,
            readiness_probe=lambda: True, dashboard_factory=lambda: dashboard,
            clipboard_bridge=Bridge(), join_timeout=.5, poll_interval=.005)
        host = threading.Thread(target=lambda: app.run(stop_event=stop))
        host.start()
        self.assertTrue(dashboard.started.wait(1))
        stop.set(); host.join(1)
        self.assertFalse(host.is_alive())
        self.assertLess(events.index("bridge_revoke"), events.index("dashboard_shutdown"))
        self.assertLess(events.index("bridge_revoke"), events.index("drain_start"))

    def test_not_ready_never_constructs_or_starts_dashboard(self):
        dashboard_calls = []
        stop_seen = threading.Event()

        def autonomy(stop_event):
            stop_event.wait(1)
            stop_seen.set()
            return {"status": "stopped", "reason": "requested"}

        app = AssistantApplication(autonomy_runner=autonomy,
            readiness_probe=lambda: False,
            dashboard_factory=lambda: dashboard_calls.append("created"),
            readiness_timeout=0.05, join_timeout=0.5, poll_interval=0.005)
        result = app.run()
        self.assertEqual(("faulted", "autonomy_not_ready"), (result.status, result.reason))
        self.assertTrue(stop_seen.is_set())
        self.assertEqual([], dashboard_calls)

    def test_dashboard_start_failure_stops_and_joins_autonomy(self):
        events = []
        dashboard = _Dashboard(events, start_error=True)
        autonomy_done = threading.Event()

        def autonomy(stop_event):
            events.append("autonomy_start")
            stop_event.wait(1)
            events.append("autonomy_stop")
            autonomy_done.set()
            return {"status": "stopped", "reason": "external_stop"}

        app = AssistantApplication(autonomy_runner=autonomy,
            readiness_probe=lambda: True, dashboard_factory=lambda: dashboard,
            join_timeout=0.5, poll_interval=0.005)
        result = app.run()
        self.assertEqual(("faulted", "dashboard_start_failed"), (result.status, result.reason))
        self.assertTrue(autonomy_done.is_set())
        self.assertTrue(dashboard.closed)
        self.assertLess(events.index("dashboard_close"), events.index("autonomy_stop"))

    def test_external_stop_closes_dashboard_before_signalling_autonomy(self):
        events = []
        dashboard = _Dashboard(events)
        host_stop = threading.Event()
        autonomy_done = threading.Event()

        def autonomy(stop_event):
            events.append("autonomy_start")
            stop_event.wait(1)
            events.append("autonomy_stop")
            autonomy_done.set()
            return {"status": "stopped", "reason": "external_stop"}

        app = AssistantApplication(autonomy_runner=autonomy,
            readiness_probe=lambda: True, dashboard_factory=lambda: dashboard,
            join_timeout=0.5, poll_interval=0.005)
        host = threading.Thread(target=lambda: app.run(stop_event=host_stop))
        host.start()
        deadline = time.monotonic() + 1
        while "dashboard_start" not in events and time.monotonic() < deadline:
            time.sleep(0.005)
        host_stop.set()
        host.join(1)
        self.assertFalse(host.is_alive())
        self.assertTrue(autonomy_done.is_set())
        self.assertLess(events.index("dashboard_close"), events.index("autonomy_stop"))

    def test_blocked_handler_drains_before_autonomy_stop_and_new_admission_is_closed(self):
        events = []
        host_stop = threading.Event()
        autonomy_stop_seen = threading.Event()
        drain_entered = threading.Event()
        drain_release = threading.Event()
        dashboard = _Dashboard(events, drain_entered=drain_entered,
                               drain_release=drain_release)

        def autonomy(stop_event):
            stop_event.wait(1)
            events.append("autonomy_stop")
            autonomy_stop_seen.set()
            return {"status": "stopped", "reason": "external_stop"}

        app = AssistantApplication(autonomy_runner=autonomy,
            readiness_probe=lambda: True, dashboard_factory=lambda: dashboard,
            join_timeout=0.5, poll_interval=0.005, handler_drain_timeout=0.5)
        result_box = []
        host = threading.Thread(target=lambda: result_box.append(app.run(stop_event=host_stop)))
        host.start()
        self.assertTrue(dashboard.started.wait(1))
        host_stop.set()
        self.assertTrue(drain_entered.wait(1))
        self.assertFalse(dashboard.admission_open)
        self.assertFalse(autonomy_stop_seen.is_set())
        self.assertFalse(dashboard.has_autonomy_dependency)
        drain_release.set()
        host.join(1)
        self.assertFalse(host.is_alive())
        self.assertTrue(autonomy_stop_seen.is_set())
        self.assertLess(events.index("handler_exit"), events.index("autonomy_stop"))
        self.assertEqual(("stopped", "external_stop"),
                         (result_box[0].status, result_box[0].reason))

    def test_handler_drain_timeout_aborts_socket_and_faults_before_autonomy_stop(self):
        events = []
        host_stop = threading.Event()
        autonomy_stop_seen = threading.Event()
        drain_entered = threading.Event()
        dashboard = _Dashboard(events, drain_timeout=True,
                               drain_entered=drain_entered)

        def autonomy(stop_event):
            stop_event.wait(1)
            events.append("autonomy_stop")
            autonomy_stop_seen.set()
            return {"status": "stopped", "reason": "external_stop"}

        app = AssistantApplication(autonomy_runner=autonomy,
            readiness_probe=lambda: True, dashboard_factory=lambda: dashboard,
            join_timeout=0.5, poll_interval=0.005, handler_drain_timeout=0.02,
            handler_abort_grace=0.01)
        result_box = []
        host = threading.Thread(target=lambda: result_box.append(app.run(stop_event=host_stop)))
        host.start()
        self.assertTrue(dashboard.started.wait(1))
        host_stop.set()
        self.assertTrue(drain_entered.wait(1))
        host.join(1)
        self.assertFalse(host.is_alive(), "handler drain timeout must remain bounded")
        self.assertTrue(autonomy_stop_seen.is_set())
        self.assertFalse(dashboard.admission_open)
        self.assertFalse(dashboard.has_autonomy_dependency)
        self.assertLess(events.index("drain_timeout"), events.index("abort_handlers"))
        self.assertLess(events.index("abort_handlers"), events.index("autonomy_stop"))
        self.assertEqual(("faulted", "dashboard_drain_timeout"),
                         (result_box[0].status, result_box[0].reason))

    def test_http_server_tracks_handler_and_rejects_admission_after_gate_closes(self):
        entered = threading.Event()
        release = threading.Event()

        class BlockingHandler(BaseHTTPRequestHandler):
            def do_GET(self):
                entered.set()
                release.wait(2)
                self.send_response(200)
                self.send_header("Content-Length", "0")
                self.end_headers()

            def log_message(self, *_args):
                return

        with patch.object(dashboard_module, "DashboardHandler", BlockingHandler):
            server = dashboard_module.DashboardHTTPServer(
                ("127.0.0.1", 0), SimpleNamespace())
        serve_thread = threading.Thread(target=server.serve_forever, daemon=True)
        serve_thread.start()
        client_thread = threading.Thread(target=lambda: self._send_http_request(server.server_port),
                                         daemon=True)
        client_thread.start()
        self.assertTrue(entered.wait(1))
        self.assertEqual(1, server.active_handler_count)
        server.stop_admission()
        rejected = []
        with patch.object(server, "shutdown_request", side_effect=lambda request: rejected.append(request)):
            server.process_request(object(), ("127.0.0.1", 1))
        self.assertEqual(1, len(rejected))
        self.assertEqual(1, server.active_handler_count)
        release.set()
        self.assertTrue(server.drain_handlers(1))
        self.assertEqual(0, server.active_handler_count)
        server.shutdown()
        server.server_close()
        serve_thread.join(1)
        client_thread.join(1)
        self.assertFalse(serve_thread.is_alive())

    @staticmethod
    def _send_http_request(port):
        import socket
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=1) as client:
                client.sendall(b"GET / HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n\r\n")
                client.recv(1024)
        except OSError:
            pass

    def test_keyboard_interrupt_closes_dashboard_before_signalling_autonomy(self):
        events = []
        dashboard = _Dashboard(events, interrupt_wait=True)
        autonomy_done = threading.Event()

        def autonomy(stop_event):
            stop_event.wait(1)
            events.append("autonomy_stop")
            autonomy_done.set()
            return {"status": "stopped", "reason": "external_stop"}

        app = AssistantApplication(autonomy_runner=autonomy,
            readiness_probe=lambda: True, dashboard_factory=lambda: dashboard,
            join_timeout=0.5, poll_interval=0.005)
        result = app.run()
        self.assertEqual(("stopped", "keyboard_interrupt"), (result.status, result.reason))
        self.assertTrue(autonomy_done.is_set())
        self.assertLess(events.index("dashboard_close"), events.index("autonomy_stop"))

    def test_autonomy_unexpected_exit_closes_dashboard(self):
        events = []
        dashboard = _Dashboard(events)

        def autonomy(_stop_event):
            self.assertTrue(dashboard.started.wait(0.5))
            return {"status": "faulted", "reason": "injected"}

        app = AssistantApplication(autonomy_runner=autonomy,
            readiness_probe=lambda: True, dashboard_factory=lambda: dashboard,
            join_timeout=0.5, poll_interval=0.005)
        result = app.run()
        self.assertEqual("faulted", result.status)
        self.assertEqual("autonomy_runtime_failed", result.reason)
        self.assertTrue(dashboard.closed)

    def test_dashboard_unexpected_exit_stops_autonomy(self):
        events = []
        dashboard = _Dashboard(events)
        autonomy_done = threading.Event()

        def autonomy(stop_event):
            stop_event.wait(1)
            autonomy_done.set()
            return {"status": "stopped", "reason": "external_stop"}

        app = AssistantApplication(autonomy_runner=autonomy,
            readiness_probe=lambda: True, dashboard_factory=lambda: dashboard,
            join_timeout=0.5, poll_interval=0.005)
        result_box = []
        host = threading.Thread(target=lambda: result_box.append(app.run()))
        host.start()
        deadline = time.monotonic() + 1
        while "dashboard_start" not in events and time.monotonic() < deadline:
            time.sleep(0.005)
        dashboard.exited.set()
        host.join(1)
        self.assertFalse(host.is_alive())
        self.assertTrue(autonomy_done.is_set())
        self.assertEqual(("faulted", "dashboard_exited"),
                         (result_box[0].status, result_box[0].reason))

    def test_join_timeout_is_reported_as_fault(self):
        dashboard = _Dashboard([])
        release = threading.Event()

        def autonomy(_stop_event):
            release.wait(1)
            return {"status": "stopped", "reason": "late"}

        app = AssistantApplication(autonomy_runner=autonomy,
            readiness_probe=lambda: True, dashboard_factory=lambda: dashboard,
            join_timeout=0.02, poll_interval=0.005)
        host_stop = threading.Event()
        result_box = []
        host = threading.Thread(target=lambda: result_box.append(app.run(stop_event=host_stop)))
        host.start()
        deadline = time.monotonic() + 1
        while "dashboard_start" not in dashboard.events and time.monotonic() < deadline:
            time.sleep(0.005)
        host_stop.set()
        host.join(0.5)
        release.set()
        self.assertFalse(host.is_alive())
        self.assertEqual(("faulted", "autonomy_join_timeout"),
                         (result_box[0].status, result_box[0].reason))


if __name__ == "__main__":
    unittest.main()
