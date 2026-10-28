"""Model adapters and strict validation for untrusted structured proposals."""

from __future__ import annotations

import json
import socket
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from .contracts import Model, ModelOutputError, ModelRequest, ModelResponse, ModelTimeout, ModelUnavailable, PlanProposal


class PlanProposer:
    """Gets a model suggestion and validates its shape; never executes suggestions."""

    def __init__(self, model: Model):
        self.model = model

    def propose(self, request: ModelRequest) -> tuple[ModelResponse, PlanProposal]:
        response = self.model.generate(request)
        if response.request_id != request.request_id:
            raise ModelOutputError("model response request_id does not match request")
        try:
            raw = json.loads(response.content)
        except json.JSONDecodeError as exc:
            raise ModelOutputError("model response is not valid JSON") from exc
        if not isinstance(raw, dict) or set(raw) != {"summary", "steps", "needs_user_confirmation"}:
            raise ModelOutputError("proposal must contain exactly summary, steps, needs_user_confirmation")
        summary, steps, confirm = raw["summary"], raw["steps"], raw["needs_user_confirmation"]
        if not isinstance(summary, str) or not summary.strip():
            raise ModelOutputError("summary must be a non-empty string")
        if not isinstance(steps, list) or not all(isinstance(s, str) and s.strip() for s in steps):
            raise ModelOutputError("steps must be a list of non-empty strings")
        if not isinstance(confirm, bool):
            raise ModelOutputError("needs_user_confirmation must be a boolean")
        return response, PlanProposal(summary.strip(), tuple(s.strip() for s in steps), confirm)


class OpenAICompatibleModel:
    """Minimal adapter for local llama.cpp/Ollama OpenAI-compatible chat endpoints."""

    def __init__(self, base_url: str, model_name: str, *, api_key: str | None = None,
                 chat_template_kwargs: dict[str, object] | None = None):
        self.base_url = base_url.rstrip("/")
        self.model_name = model_name
        self.api_key = api_key
        self.chat_template_kwargs = dict(chat_template_kwargs or {})

    def generate(self, request: ModelRequest) -> ModelResponse:
        if request.timeout_seconds <= 0:
            raise ValueError("timeout_seconds must be positive")
        body: dict[str, object] = {
            "model": self.model_name,
            "messages": [
                {"role": "system", "content": request.system_prompt},
                {"role": "user", "content": request.user_prompt},
            ],
            "stream": False,
        }
        if request.json_schema:
            body["response_format"] = {"type": "json_schema", "json_schema": {"name": "proposal", "schema": request.json_schema}}
        if self.chat_template_kwargs:
            body["chat_template_kwargs"] = self.chat_template_kwargs
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        http_request = Request(f"{self.base_url}/chat/completions", data=json.dumps(body).encode("utf-8"), headers=headers)
        try:
            with urlopen(http_request, timeout=request.timeout_seconds) as response:
                payload = json.loads(response.read().decode("utf-8"))
        except (TimeoutError, socket.timeout) as exc:
            raise ModelTimeout("model request timed out") from exc
        except HTTPError as exc:
            raise ModelUnavailable(f"model endpoint returned HTTP {exc.code}") from exc
        except (URLError, OSError) as exc:
            if isinstance(getattr(exc, "reason", None), (TimeoutError, socket.timeout)):
                raise ModelTimeout("model request timed out") from exc
            raise ModelUnavailable("model endpoint is unavailable") from exc
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ModelOutputError("model endpoint returned invalid JSON") from exc
        try:
            content = payload["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as exc:
            raise ModelOutputError("model endpoint response is missing chat content") from exc
        if not isinstance(content, str):
            raise ModelOutputError("model content must be text")
        usage_data = payload.get("usage")
        usage = None
        if isinstance(usage_data, dict):
            parsed = {key: usage_data[key] for key in ("prompt_tokens", "completion_tokens", "total_tokens")
                      if isinstance(usage_data.get(key), int) and not isinstance(usage_data.get(key), bool)
                      and usage_data[key] >= 0}
            usage = parsed or None
        return ModelResponse(request.request_id, content, self.model_name, "openai-compatible", usage)
