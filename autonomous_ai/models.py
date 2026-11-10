"""Model adapters and strict validation for untrusted structured proposals."""

from __future__ import annotations

import json
import hashlib
import ipaddress
import socket
import time
from datetime import datetime, timezone
from uuid import uuid4
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit, urlunsplit
from urllib.request import Request, urlopen, build_opener, ProxyHandler, HTTPRedirectHandler

from .contracts import Model, ModelOutputError, ModelRequest, ModelResponse, ModelTimeout, ModelUnavailable, PlanProposal
from .store import SQLiteStore, StateVersionConflict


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


class _NoModelRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class LocalModelPreflightError(Exception):
    """Base error with a stable, body-free code for a local preflight failure."""

    code = "workflow_context_preflight_unavailable"


class LocalModelContextExceeded(LocalModelPreflightError):
    """The rendered input plus reserved output exceeds the server context."""

    code = "workflow_context_exceeded"


class LocalModelPreflightUnavailable(LocalModelPreflightError):
    """The local server could not safely provide a trustworthy token count."""


def preflight_local_model_request(*, base_url: str, model_name: str, request: ModelRequest,
                                  runtime_context_tokens: int | None = None, max_output_tokens: int = 2048,
                                  safety_margin_tokens: int = 512) -> int:
    """Return exact rendered prompt token count, failing closed on uncertain local identity.

    This seam is intended for M23 uploaded-file workflow calls only. It sends the
    same system/user messages to llama-server's local template and tokenizer APIs;
    it never logs prompt contents or token IDs and never follows redirects/proxies.
    """
    try:
        endpoint = urlsplit(base_url.rstrip("/"))
        if (endpoint.scheme != "http" or endpoint.hostname not in {"127.0.0.1", "::1"}
                or not ipaddress.ip_address(endpoint.hostname).is_loopback
                or endpoint.username is not None or endpoint.password is not None
                or endpoint.query or endpoint.fragment or endpoint.path not in {"", "/", "/v1"}
                or not 1 <= (endpoint.port or 80) <= 65535
                or type(model_name) is not str or not model_name
                or (runtime_context_tokens is not None and
                    (type(runtime_context_tokens) is not int or runtime_context_tokens <= 0))
                or type(max_output_tokens) is not int or max_output_tokens <= 0
                or type(safety_margin_tokens) is not int or safety_margin_tokens < 0):
            raise ValueError
        host = f"[{endpoint.hostname}]" if ":" in endpoint.hostname else endpoint.hostname
        origin = urlunsplit(("http", f"{host}:{endpoint.port or 80}", "", "", ""))
        opener = build_opener(ProxyHandler({}), _NoModelRedirect())

        def decode_response(response) -> dict[str, object]:
            raw = response.read(4 * 1024 * 1024 + 1)
            if len(raw) > 4 * 1024 * 1024:
                raise ValueError
            result = json.loads(raw.decode("utf-8"))
            if type(result) is not dict:
                raise ValueError
            return result

        def post(path: str, value: dict[str, object]) -> dict[str, object]:
            http_request = Request(origin + path, data=json.dumps(value).encode("utf-8"),
                                   headers={"Content-Type": "application/json"})
            with opener.open(http_request, timeout=request.timeout_seconds) as response:
                return decode_response(response)

        def get(path: str) -> dict[str, object]:
            with opener.open(Request(origin + path), timeout=request.timeout_seconds) as response:
                return decode_response(response)

        models = get("/v1/models")
        entries = models.get("data")
        if type(entries) is not list:
            entries = models.get("models")
        if type(entries) is not list:
            raise ValueError
        matching = []
        for entry in entries:
            if type(entry) is not dict:
                continue
            identities = []
            for key in ("id", "name", "model"):
                value = entry.get(key)
                if type(value) is str:
                    identities.append(value)
            aliases = entry.get("aliases")
            if type(aliases) is list:
                identities.extend(alias for alias in aliases if type(alias) is str)
            if any(identity == model_name or
                   (identity.replace("\\", "/").rsplit("/", 1)[-1] == model_name)
                   for identity in identities):
                matching.append(entry)
        if len(matching) != 1:
            raise ValueError
        entry = matching[0]
        architecture = entry.get("architecture")
        meta = entry.get("meta")
        context = architecture.get("n_ctx") if type(architecture) is dict else None
        if context is None and type(meta) is dict:
            context = meta.get("n_ctx")
        if (type(context) is not int or context <= 0
                or (runtime_context_tokens is not None and context != runtime_context_tokens)):
            raise ValueError
        runtime_context_tokens = context

        messages = [
            {"role": "system", "content": request.system_prompt},
            {"role": "user", "content": request.user_prompt},
        ]
        template = post("/apply-template", {
            "messages": messages,
            "chat_template_kwargs": {"enable_thinking": False},
        })
        rendered = template.get("prompt")
        if type(rendered) is not str or not rendered:
            raise ValueError
        tokenized = post("/tokenize", {"content": rendered, "add_special": False})
        tokens = tokenized.get("tokens")
        if (type(tokens) is not list or any(type(token) is not int for token in tokens)):
            raise ValueError
        prompt_tokens = len(tokens)
        if prompt_tokens + max_output_tokens + safety_margin_tokens > runtime_context_tokens:
            raise LocalModelContextExceeded
        return prompt_tokens
    except LocalModelContextExceeded:
        raise
    except Exception:
        raise LocalModelPreflightUnavailable from None


class OpenAICompatibleModel:
    """Minimal adapter for local llama.cpp/Ollama OpenAI-compatible chat endpoints."""

    def __init__(self, base_url: str, model_name: str, *, api_key: str | None = None,
                 chat_template_kwargs: dict[str, object] | None = None,
                 local_only: bool = False):
        self.base_url = base_url.rstrip("/")
        self.model_name = model_name
        self.api_key = api_key
        self.chat_template_kwargs = dict(chat_template_kwargs or {})
        self._local_opener = None
        if local_only:
            endpoint = urlsplit(self.base_url)
            if (endpoint.scheme != "http" or endpoint.hostname not in {"127.0.0.1", "::1"}
                    or endpoint.username is not None or endpoint.password is not None
                    or endpoint.query or endpoint.fragment
                    or endpoint.path not in {"", "/", "/v1", "/v1/"}):
                raise ValueError("local model endpoint must be literal loopback")
            self._local_opener = build_opener(ProxyHandler({}), _NoModelRedirect())

    def generate(self, request: ModelRequest) -> ModelResponse:
        if request.timeout_seconds <= 0:
            raise ValueError("timeout_seconds must be positive")
        if request.max_output_tokens is not None and (
                isinstance(request.max_output_tokens, bool) or not isinstance(request.max_output_tokens, int)
                or request.max_output_tokens < 1):
            raise ValueError("max_output_tokens must be a positive integer")
        body: dict[str, object] = {
            "model": self.model_name,
            "messages": [
                {"role": "system", "content": request.system_prompt},
                {"role": "user", "content": request.user_prompt},
            ],
            "stream": False,
        }
        if request.max_output_tokens is not None:
            body["max_tokens"] = request.max_output_tokens
        if request.json_schema:
            body["response_format"] = {"type": "json_schema", "json_schema": {
                "name": "proposal", "strict": True, "schema": request.json_schema}}
        if self.chat_template_kwargs:
            body["chat_template_kwargs"] = self.chat_template_kwargs
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        http_request = Request(f"{self.base_url}/chat/completions", data=json.dumps(body).encode("utf-8"), headers=headers)
        http_error_status = None
        try:
            opener = self._local_opener.open if self._local_opener is not None else urlopen
            with opener(http_request, timeout=request.timeout_seconds) as response:
                payload = json.loads(response.read().decode("utf-8"))
        except (TimeoutError, socket.timeout) as exc:
            raise ModelTimeout("model request timed out") from exc
        except HTTPError as exc:
            http_error_status = exc.code
            try:
                if exc.fp is not None:
                    exc.close()
            except Exception:
                pass
        except (URLError, OSError) as exc:
            if isinstance(getattr(exc, "reason", None), (TimeoutError, socket.timeout)):
                raise ModelTimeout("model request timed out") from exc
            raise ModelUnavailable("model endpoint is unavailable") from exc
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ModelOutputError("model endpoint returned invalid JSON") from exc
        if http_error_status is not None:
            raise ModelUnavailable(f"model endpoint returned HTTP {http_error_status}")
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


class SerializedModel:
    """Serialize calls to one local model across monitor/scheduler processes."""

    def __init__(self, store: SQLiteStore, model: Model, *, lease_name: str,
                 max_wait_seconds: float = 60.0, poll_interval: float = 0.1):
        if not lease_name.strip() or max_wait_seconds <= 0 or poll_interval <= 0:
            raise ValueError("model lease name and timing values must be positive")
        self.store = store
        self.model = model
        self.max_wait_seconds = max_wait_seconds
        self.poll_interval = poll_interval
        self.key = "model-lease:" + hashlib.sha256(lease_name.encode()).hexdigest()[:24]

    def generate(self, request: ModelRequest) -> ModelResponse:
        owner = str(uuid4())
        deadline = time.monotonic() + min(self.max_wait_seconds, request.timeout_seconds)
        acquired = False
        while time.monotonic() < deadline:
            found = self.store.get_state(self.key)
            current, version = found if found else ({}, 0)
            now = datetime.now(timezone.utc)
            if (not current.get("owner") or float(current.get("expires_at", 0)) <= now.timestamp()):
                value = {"owner": owner, "request_id": request.request_id,
                         "acquired_at": now.isoformat(),
                         "expires_at": now.timestamp() + request.timeout_seconds + 30.0}
                try:
                    self.store.update_state(self.key, value,
                        event_type="model.lease_acquired",
                        event_payload={"owner": owner, "request_id": request.request_id},
                        expected_version=version)
                    acquired = True
                    break
                except StateVersionConflict:
                    pass
            time.sleep(self.poll_interval)
        if not acquired:
            raise ModelTimeout("local model remained busy past the acquisition deadline")
        try:
            return self.model.generate(request)
        finally:
            found = self.store.get_state(self.key)
            if found and found[0].get("owner") == owner:
                try:
                    self.store.update_state(self.key,
                        {**found[0], "owner": None, "expires_at": 0,
                         "released_at": datetime.now(timezone.utc).isoformat()},
                        event_type="model.lease_released",
                        event_payload={"owner": owner, "request_id": request.request_id},
                        expected_version=found[1])
                except StateVersionConflict:
                    pass
