"""Provider-neutral contracts. Implementations are deliberately not bundled yet."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Protocol


@dataclass(frozen=True)
class Event:
    event_id: str
    event_type: str
    occurred_at: datetime
    payload: dict[str, Any]
    correlation_id: str | None = None


class Model(Protocol):
    """A replaceable model boundary; returned content is always untrusted."""

    def generate(self, request: "ModelRequest") -> "ModelResponse": ...


@dataclass(frozen=True)
class ModelRequest:
    request_id: str
    system_prompt: str
    user_prompt: str
    json_schema: dict[str, Any] | None = None
    timeout_seconds: float = 30.0
    max_output_tokens: int | None = None


@dataclass(frozen=True)
class ModelResponse:
    request_id: str
    content: str
    model_name: str
    provider: str
    usage: dict[str, int] | None = None


@dataclass(frozen=True)
class PlanProposal:
    """Untrusted model suggestion; it does not grant permission to act."""

    summary: str
    steps: tuple[str, ...]
    needs_user_confirmation: bool


class ModelError(RuntimeError):
    """Base error for model transport or output problems."""


class ModelTimeout(ModelError):
    pass


class ModelUnavailable(ModelError):
    pass


class ModelOutputError(ModelError):
    pass


class Tool(Protocol):
    """A replaceable tool boundary; future execution must be permission-gated."""

    @property
    def name(self) -> str: ...

    def execute(self, arguments: dict[str, Any]) -> dict[str, Any]: ...
