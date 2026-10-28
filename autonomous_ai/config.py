"""Runtime configuration loaded from environment without external dependencies."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Settings:
    database_path: Path
    model_url: str | None
    model_name: str | None
    model_api_key: str | None
    model_timeout: float
    max_retries: int
    persist_observation_text: bool
    model_chat_template_kwargs: dict[str, object]

    @classmethod
    def from_env(cls) -> "Settings":
        timeout = float(os.environ.get("AUTONOMOUS_AI_MODEL_TIMEOUT", "60"))
        retries = int(os.environ.get("AUTONOMOUS_AI_MAX_RETRIES", "2"))
        if timeout <= 0 or retries < 0:
            raise ValueError("model timeout must be positive and max retries non-negative")
        persist = os.environ.get("AUTONOMOUS_AI_PERSIST_OBSERVATIONS", "false").lower() in {"1", "true", "yes"}
        try:
            chat_template_kwargs = json.loads(os.environ.get("AUTONOMOUS_AI_CHAT_TEMPLATE_KWARGS", "{}"))
        except json.JSONDecodeError as exc:
            raise ValueError("AUTONOMOUS_AI_CHAT_TEMPLATE_KWARGS must be a JSON object") from exc
        if not isinstance(chat_template_kwargs, dict):
            raise ValueError("AUTONOMOUS_AI_CHAT_TEMPLATE_KWARGS must be a JSON object")
        return cls(
            Path(os.environ.get("AUTONOMOUS_AI_DB", "data/agent.sqlite3")),
            os.environ.get("AUTONOMOUS_AI_MODEL_URL"), os.environ.get("AUTONOMOUS_AI_MODEL_NAME"),
            os.environ.get("AUTONOMOUS_AI_MODEL_API_KEY"), timeout, retries, persist, chat_template_kwargs,
        )
