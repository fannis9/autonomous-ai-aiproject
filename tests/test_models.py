"""Model contract, validation, and local HTTP adapter tests."""

import json
from io import BytesIO
import os
import tempfile
import threading
import unittest
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import urlopen, ProxyHandler, build_opener
from unittest.mock import patch

from autonomous_ai.config import Settings
from autonomous_ai.contracts import ModelOutputError, ModelRequest, ModelResponse, ModelTimeout, ModelUnavailable
from autonomous_ai.models import (LocalModelContextExceeded, LocalModelPreflightUnavailable,
                                  OpenAICompatibleModel, PlanProposer, SerializedModel,
                                  preflight_local_model_request)
from autonomous_ai.runtime import RUNTIME_DECISION_SCHEMA
from autonomous_ai.store import SQLiteStore


class FakeModel:
    def __init__(self, content: str, request_id: str = "r1"):
        self.content, self.request_id = content, request_id

    def generate(self, request: ModelRequest) -> ModelResponse:
        return ModelResponse(self.request_id, self.content, "fake", "test")


class ModelContractTests(unittest.TestCase):
    def test_local_preflight_renders_and_counts_loopback_prompt_without_proxy(self) -> None:
        received: list[tuple[str, dict[str, object]]] = []
        rendered = "<|im_start|>system\nsynthetic system<|im_end|>\n<|im_start|>user\n" + "synthetic source " * 80

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                received.append((self.path, {}))
                payload = json.dumps({"data": [{"id": "test-model", "architecture": {"n_ctx": 8192}}]}).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def do_POST(self) -> None:
                length = int(self.headers["Content-Length"])
                body = json.loads(self.rfile.read(length))
                received.append((self.path, body))
                if self.path == "/apply-template":
                    result = {"prompt": rendered}
                elif self.path == "/tokenize":
                    if body["content"] != rendered or body["add_special"] is not False:
                        self.send_error(400)
                        return
                    result = {"tokens": list(range(5000))}
                else:
                    self.send_error(404)
                    return
                payload = json.dumps(result).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def log_message(self, *_: object) -> None:
                pass

        server = HTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        proxies = {name: "http://127.0.0.1:1" for name in
                   ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy")}
        try:
            with patch.dict(os.environ, proxies):
                count = preflight_local_model_request(
                    base_url=f"http://127.0.0.1:{server.server_port}/v1", model_name="test-model",
                    request=ModelRequest("synthetic", "synthetic system", "synthetic source " * 80,
                                         timeout_seconds=2), runtime_context_tokens=8192)
            self.assertEqual(5000, count)
            self.assertEqual(["/v1/models", "/apply-template", "/tokenize"],
                             [path for path, _ in received])
            self.assertEqual({"enable_thinking": False}, received[1][1]["chat_template_kwargs"])
            self.assertIs(received[2][1]["add_special"], False)
        finally:
            server.shutdown()
            server.server_close()
            thread.join()

    def test_local_preflight_fails_closed_for_over_budget_and_bad_identity(self) -> None:
        requests: list[str] = []

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                requests.append(self.path)
                payload = json.dumps({"data": [{"id": "expected-model", "architecture": {"n_ctx": 8192}}]}).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def do_POST(self) -> None:
                requests.append(self.path)
                length = int(self.headers["Content-Length"])
                body = json.loads(self.rfile.read(length))
                if self.path == "/apply-template":
                    result = {"prompt": body["messages"][1]["content"]}
                else:
                    result = {"tokens": list(range(6000))}
                payload = json.dumps(result).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def log_message(self, *_: object) -> None:
                pass

        server = HTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base = f"http://127.0.0.1:{server.server_port}/v1"
        request = ModelRequest("synthetic", "system", "synthetic source", timeout_seconds=2)
        try:
            with self.assertRaises(LocalModelContextExceeded) as caught:
                preflight_local_model_request(base_url=base, model_name="expected-model", request=request,
                                              runtime_context_tokens=8192)
            self.assertEqual("workflow_context_exceeded", caught.exception.code)
            self.assertEqual(["/v1/models", "/apply-template", "/tokenize"], requests)

            requests.clear()
            with self.assertRaises(LocalModelPreflightUnavailable) as caught:
                preflight_local_model_request(base_url=base, model_name="wrong-model", request=request,
                                              runtime_context_tokens=8192)
            self.assertEqual("workflow_context_preflight_unavailable", caught.exception.code)
            self.assertEqual(["/v1/models"], requests)
        finally:
            server.shutdown()
            server.server_close()
            thread.join()

    def test_local_preflight_accepts_unique_model_path_basename_alias(self) -> None:
        received: list[str] = []

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                received.append(self.path)
                payload = json.dumps({"data": [{
                    "id": r"E:\dsh\local-llm\models\Qwen3-8B-Q4_K_M.gguf",
                    "aliases": [r"E:\dsh\local-llm\models\Qwen3-8B-Q4_K_M.gguf"],
                    "name": None,
                    "model": None,
                    "meta": {"n_ctx": 8192},
                }]}).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def do_POST(self) -> None:
                received.append(self.path)
                length = int(self.headers["Content-Length"])
                body = json.loads(self.rfile.read(length))
                result = ({"prompt": "rendered synthetic prompt"} if self.path == "/apply-template"
                          else {"tokens": [1, 2, 3]})
                payload = json.dumps(result).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def log_message(self, *_: object) -> None:
                pass

        server = HTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            count = preflight_local_model_request(
                base_url=f"http://127.0.0.1:{server.server_port}/v1",
                model_name="Qwen3-8B-Q4_K_M.gguf",
                request=ModelRequest("synthetic", "synthetic system", "synthetic source"),
                runtime_context_tokens=None)
            self.assertEqual(3, count)
            self.assertEqual(["/v1/models", "/apply-template", "/tokenize"], received)
        finally:
            server.shutdown()
            server.server_close()
            thread.join()

    def test_local_preflight_rejects_non_loopback_endpoint(self) -> None:
        with self.assertRaises(LocalModelPreflightUnavailable) as caught:
            preflight_local_model_request(base_url="http://model.example/v1", model_name="model",
                request=ModelRequest("synthetic", "system", "source"), runtime_context_tokens=8192)
        self.assertEqual("workflow_context_preflight_unavailable", caught.exception.code)

    def test_local_model_template_defaults_to_thinking_disabled(self) -> None:
        with patch.dict(os.environ, {}, clear=True):
            settings = Settings.from_env()
        self.assertIs(settings.model_chat_template_kwargs["enable_thinking"], False)

    def test_valid_proposal_is_typed_but_not_executed(self) -> None:
        model = FakeModel(json.dumps({"summary": "Read status", "steps": ["inspect"], "needs_user_confirmation": True}))
        response, proposal = PlanProposer(model).propose(ModelRequest("r1", "system", "task"))
        self.assertEqual("fake", response.model_name)
        self.assertEqual(("inspect",), proposal.steps)
        self.assertTrue(proposal.needs_user_confirmation)

    def test_rejects_extra_fields_and_wrong_request_id(self) -> None:
        request = ModelRequest("r1", "system", "task")
        with self.assertRaises(ModelOutputError):
            PlanProposer(FakeModel('{"summary":"x","steps":[],"needs_user_confirmation":false,"tool":"run"}')).propose(request)
        with self.assertRaises(ModelOutputError):
            PlanProposer(FakeModel('{"summary":"x","steps":[],"needs_user_confirmation":false}', "other")).propose(request)

    def test_openai_compatible_adapter_sends_request_and_parses_response(self) -> None:
        captured: dict[str, object] = {}

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                length = int(self.headers["Content-Length"])
                captured["body"] = json.loads(self.rfile.read(length))
                response = json.dumps({"choices": [{"message": {"content": '{"summary":"ok","steps":[],"needs_user_confirmation":false}'}}],
                    "usage": {"prompt_tokens": 7, "completion_tokens": 4, "total_tokens": 11}}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(response)))
                self.end_headers()
                self.wfile.write(response)

            def log_message(self, *_: object) -> None:
                pass

        server = HTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            model = OpenAICompatibleModel(f"http://127.0.0.1:{server.server_port}/v1", "local-qwen",
                                         chat_template_kwargs={"enable_thinking": False})
            schema = RUNTIME_DECISION_SCHEMA
            response = model.generate(ModelRequest("r1", "system", "user", timeout_seconds=2,
                                                    json_schema=schema, max_output_tokens=128))
            self.assertEqual("local-qwen", response.model_name)
            self.assertEqual("system", captured["body"]["messages"][0]["content"])
            self.assertEqual({"prompt_tokens": 7, "completion_tokens": 4, "total_tokens": 11}, response.usage)
            self.assertEqual({"enable_thinking": False}, captured["body"]["chat_template_kwargs"])
            self.assertEqual(128, captured["body"]["max_tokens"])
            self.assertEqual({"type": "json_schema", "json_schema": {
                "name": "proposal", "strict": True, "schema": schema}},
                captured["body"]["response_format"])
        finally:
            server.shutdown()
            server.server_close()
            thread.join()

    def test_local_adapter_bypasses_proxy_environment_and_refuses_redirect(self) -> None:
        observations: list[dict[str, object]] = []
        redirect_target = "http://192.0.2.123:9/collect"

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                length = int(self.headers["Content-Length"])
                body = self.rfile.read(length)
                observations.append({"path": self.path, "body": body})
                self.send_response(302)
                self.send_header("Location", redirect_target)
                self.send_header("Content-Length", "0")
                self.end_headers()

            def log_message(self, *_: object) -> None:
                pass

        server = HTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        prompt_secret = "private-prompt-must-not-appear-in-error"
        proxy_environment = {
            "HTTP_PROXY": "http://127.0.0.1:1",
            "HTTPS_PROXY": "http://127.0.0.1:1",
            "ALL_PROXY": "http://127.0.0.1:1",
            "http_proxy": "http://127.0.0.1:1",
            "https_proxy": "http://127.0.0.1:1",
            "all_proxy": "http://127.0.0.1:1",
        }
        try:
            with patch.dict(os.environ, proxy_environment):
                model = OpenAICompatibleModel(
                    f"http://127.0.0.1:{server.server_port}/v1", "local-qwen", local_only=True)
                with self.assertRaises(ModelUnavailable) as caught:
                    model.generate(ModelRequest("r-local-redirect", "system", prompt_secret, timeout_seconds=2))

            self.assertEqual(1, len(observations))
            self.assertEqual("/v1/chat/completions", observations[0]["path"])
            self.assertIn(prompt_secret.encode(), observations[0]["body"])
            self.assertNotIn(prompt_secret, str(caught.exception))
            self.assertNotIn(redirect_target, str(caught.exception))
        finally:
            server.shutdown()
            server.server_close()
            thread.join()

    def test_default_adapter_keeps_standard_proxy_opener(self) -> None:
        model = OpenAICompatibleModel("https://example.invalid/v1", "cloud-model")
        self.assertIsNone(model._local_opener)
        response = BytesIO(b'{"choices":[{"message":{"content":"ok"}}]}')
        with patch("autonomous_ai.models.urlopen", return_value=response) as mocked_urlopen:
            result = model.generate(ModelRequest("r-default", "system", "user"))
        mocked_urlopen.assert_called_once()
        self.assertEqual("ok", result.content)

    def test_openai_compatible_adapter_maps_transport_timeout(self) -> None:
        model = OpenAICompatibleModel("http://127.0.0.1:8080/v1", "local-qwen")
        with patch("autonomous_ai.models.urlopen", side_effect=TimeoutError):
            with self.assertRaises(ModelTimeout):
                model.generate(ModelRequest("r-timeout", "system", "user", timeout_seconds=0.1))

    def test_openai_compatible_adapter_maps_http_failure(self) -> None:
        model = OpenAICompatibleModel("http://127.0.0.1:8080/v1", "local-qwen")
        error = HTTPError(model.base_url + "/chat/completions", 503, "unavailable", None, None)
        with patch("autonomous_ai.models.urlopen", side_effect=error):
            with self.assertRaises(ModelUnavailable):
                model.generate(ModelRequest("r-http", "system", "user"))

    def test_openai_compatible_adapter_closes_real_http_error_response(self) -> None:
        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                self.send_response(503, "unavailable")
                self.send_header("Content-Length", "12")
                self.end_headers()
                self.wfile.write(b"secret body!")

            def log_message(self, *_: object) -> None:
                pass

        server = HTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        captured: dict[str, object] = {}
        real_urlopen = urlopen

        def capture_http_error(*args: object, **kwargs: object):
            try:
                return real_urlopen(*args, **kwargs)
            except HTTPError as error:
                captured["error"] = error
                captured["fp"] = error.fp
                raise

        try:
            model = OpenAICompatibleModel(
                f"http://127.0.0.1:{server.server_port}/v1", "local-qwen")
            with patch("autonomous_ai.models.urlopen", side_effect=capture_http_error):
                with self.assertRaises(ModelUnavailable) as caught:
                    model.generate(ModelRequest("r-real-http", "system", "user", timeout_seconds=2))
            self.assertEqual("model endpoint returned HTTP 503", str(caught.exception))
            self.assertIsNone(caught.exception.__cause__)
            self.assertIsNone(caught.exception.__context__)
            self.assertTrue(captured["fp"].isclosed())
            self.assertTrue(captured["error"].fp.isclosed())
        finally:
            server.shutdown()
            server.server_close()
            thread.join()

    def test_openai_compatible_adapter_rejects_invalid_json_response(self) -> None:
        model = OpenAICompatibleModel("http://127.0.0.1:8080/v1", "local-qwen")
        with patch("autonomous_ai.models.urlopen", return_value=BytesIO(b"not-json")):
            with self.assertRaises(ModelOutputError):
                model.generate(ModelRequest("r-invalid-json", "system", "user"))

    def test_openai_compatible_adapter_rejects_missing_or_invalid_chat_content(self) -> None:
        model = OpenAICompatibleModel("http://127.0.0.1:8080/v1", "local-qwen")
        for body in (b'{"choices": []}', b'{"choices": [{"message": {"content": null}}]}'):
            with self.subTest(body=body), patch("autonomous_ai.models.urlopen", return_value=BytesIO(body)):
                with self.assertRaises(ModelOutputError):
                    model.generate(ModelRequest("r-no-content", "system", "user"))

    def test_serialized_model_releases_lease_and_times_out_when_busy(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            with SQLiteStore(Path(directory) / "model.sqlite3") as store:
                inner = FakeModel('{"ok":true}')
                model = SerializedModel(store, inner, lease_name="local-qwen",
                                        max_wait_seconds=0.03, poll_interval=0.005)
                response = model.generate(ModelRequest("r1", "system", "user", timeout_seconds=1))
                self.assertEqual("fake", response.model_name)
                self.assertIsNone(store.get_state(model.key)[0]["owner"])

                found = store.get_state(model.key)
                store.update_state(model.key,
                    {"owner": "other", "request_id": "other",
                     "expires_at": datetime.now(timezone.utc).timestamp() + 60},
                    event_type="test.model_busy", event_payload={"owner": "other"},
                    expected_version=found[1])
                with self.assertRaises(ModelTimeout):
                    model.generate(ModelRequest("r2", "system", "user", timeout_seconds=1))


if __name__ == "__main__":
    unittest.main()
