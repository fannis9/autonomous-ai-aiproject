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
    cloud_model_url: str | None
    cloud_model_name: str | None
    cloud_model_api_key: str | None
    cloud_model_enabled: bool
    cloud_daily_token_budget: int
    cloud_daily_request_budget: int
    reflection_enabled: bool
    reflection_min_events: int
    autonomous_readonly_goals_enabled: bool
    autonomous_readonly_goals_daily_limit: int
    model_health_interval: float
    model_health_timeout: float
    model_autorestart_enabled: bool
    model_restart_script: Path | None
    model_restart_failure_threshold: int
    model_restart_cooldown: float
    model_restart_daily_limit: int
    document_converter_python: Path | None
    cua_driver_executable: Path | None
    cua_driver_socket: str | None
    cua_driver_action_socket: str | None
    cua_driver_set_value_enabled: bool
    cua_driver_launch_app_enabled: bool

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
        # Structured local planning should not spend the output budget on hidden reasoning.
        # An explicit operator setting can still override this model-template default.
        chat_template_kwargs = {"enable_thinking": False, **chat_template_kwargs}
        cloud_enabled = os.environ.get("AUTONOMOUS_AI_CLOUD_ENABLED", "false").lower() in {"1", "true", "yes"}
        cloud_budget = int(os.environ.get("AUTONOMOUS_AI_CLOUD_DAILY_TOKEN_BUDGET", "20000"))
        cloud_requests = int(os.environ.get("AUTONOMOUS_AI_CLOUD_DAILY_REQUEST_BUDGET", "20"))
        reflection_enabled = os.environ.get("AUTONOMOUS_AI_REFLECTION_ENABLED", "true").lower() in {"1", "true", "yes"}
        reflection_min_events = int(os.environ.get("AUTONOMOUS_AI_REFLECTION_MIN_EVENTS", "12"))
        autonomous_goals = os.environ.get("AUTONOMOUS_AI_AUTONOMOUS_READONLY_GOALS", "true").lower() in {"1", "true", "yes"}
        autonomous_goal_limit = int(os.environ.get("AUTONOMOUS_AI_AUTONOMOUS_GOALS_DAILY_LIMIT", "3"))
        health_interval = float(os.environ.get("AUTONOMOUS_AI_MODEL_HEALTH_INTERVAL", "10"))
        health_timeout = float(os.environ.get("AUTONOMOUS_AI_MODEL_HEALTH_TIMEOUT", "3"))
        autorestart = os.environ.get("AUTONOMOUS_AI_MODEL_AUTORESTART", "false").lower() in {"1", "true", "yes"}
        restart_script_text = os.environ.get("AUTONOMOUS_AI_MODEL_RESTART_SCRIPT")
        restart_script = Path(restart_script_text) if restart_script_text else None
        restart_threshold = int(os.environ.get("AUTONOMOUS_AI_MODEL_RESTART_FAILURE_THRESHOLD", "3"))
        restart_cooldown = float(os.environ.get("AUTONOMOUS_AI_MODEL_RESTART_COOLDOWN", "300"))
        restart_limit = int(os.environ.get("AUTONOMOUS_AI_MODEL_RESTART_DAILY_LIMIT", "3"))
        converter_text = os.environ.get("AUTONOMOUS_AI_DOCUMENT_CONVERTER_PYTHON")
        converter_python = Path(converter_text).expanduser().resolve() if converter_text else None
        cua_driver_text = os.environ.get("AUTONOMOUS_AI_CUA_DRIVER_EXECUTABLE")
        cua_driver_executable = (Path(cua_driver_text).expanduser().resolve()
                                 if cua_driver_text else None)
        cua_driver_socket = os.environ.get("AUTONOMOUS_AI_CUA_DRIVER_SOCKET") or None
        cua_driver_action_socket = os.environ.get("AUTONOMOUS_AI_CUA_DRIVER_ACTION_SOCKET") or None
        cua_set_value = os.environ.get(
            "AUTONOMOUS_AI_CUA_SET_VALUE_ENABLED", "false").lower() in {"1", "true", "yes"}
        cua_launch_app = os.environ.get(
            "AUTONOMOUS_AI_CUA_LAUNCH_APP_ENABLED", "false").lower() in {"1", "true", "yes"}
        if cloud_budget < 1 or cloud_requests < 1:
            raise ValueError("cloud daily token and request budgets must be positive")
        if not 2 <= reflection_min_events <= 40 or not 0 <= autonomous_goal_limit <= 20:
            raise ValueError("reflection event threshold or autonomous goal daily limit is invalid")
        if (health_interval <= 0 or health_timeout <= 0 or restart_threshold < 1
                or restart_cooldown < 0 or not 0 <= restart_limit <= 20):
            raise ValueError("model health and restart policy values are invalid")
        if autorestart and restart_script is None:
            raise ValueError("model autorestart requires AUTONOMOUS_AI_MODEL_RESTART_SCRIPT")
        if ((cua_set_value or cua_launch_app)
                and (cua_driver_executable is None or not cua_driver_action_socket)):
            raise ValueError("Cua actions require executable and dedicated action socket")
        if ((cua_set_value or cua_launch_app) and cua_driver_socket is not None
                and cua_driver_action_socket == cua_driver_socket):
            raise ValueError("Cua observer and action sockets must be different")
        return cls(
            Path(os.environ.get("AUTONOMOUS_AI_DB", "data/agent.sqlite3")),
            os.environ.get("AUTONOMOUS_AI_MODEL_URL"), os.environ.get("AUTONOMOUS_AI_MODEL_NAME"),
            os.environ.get("AUTONOMOUS_AI_MODEL_API_KEY"), timeout, retries, persist, chat_template_kwargs,
            os.environ.get("AUTONOMOUS_AI_CLOUD_MODEL_URL"),
            os.environ.get("AUTONOMOUS_AI_CLOUD_MODEL_NAME"),
            os.environ.get("AUTONOMOUS_AI_CLOUD_MODEL_API_KEY"), cloud_enabled, cloud_budget, cloud_requests,
            reflection_enabled, reflection_min_events, autonomous_goals, autonomous_goal_limit,
            health_interval, health_timeout, autorestart, restart_script,
            restart_threshold, restart_cooldown, restart_limit, converter_python,
            cua_driver_executable, cua_driver_socket, cua_driver_action_socket,
            cua_set_value, cua_launch_app,
        )
