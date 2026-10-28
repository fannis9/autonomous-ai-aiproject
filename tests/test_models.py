"""Model contract, validation, and local HTTP adapter tests."""

import json
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer

from autonomous_ai.contracts import ModelOutputError, ModelRequest, ModelResponse
from autonomous_ai.models import OpenAICompatibleModel, PlanProposer


class FakeModel:
    def __init__(self, content: str, request_id: str = "r1"):
        self.content, self.request_id = content, request_id

    def generate(self, request: ModelRequest) -> ModelResponse:
        return ModelResponse(self.request_id, self.content, "fake", "test")


class ModelContractTests(unittest.TestCase):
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
            response = model.generate(ModelRequest("r1", "system", "user", timeout_seconds=2))
            self.assertEqual("local-qwen", response.model_name)
            self.assertEqual("system", captured["body"]["messages"][0]["content"])
            self.assertEqual({"prompt_tokens": 7, "completion_tokens": 4, "total_tokens": 11}, response.usage)
            self.assertEqual({"enable_thinking": False}, captured["body"]["chat_template_kwargs"])
        finally:
            server.shutdown()
            server.server_close()
            thread.join()


if __name__ == "__main__":
    unittest.main()
