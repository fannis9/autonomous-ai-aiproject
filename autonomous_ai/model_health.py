"""Bounded health monitoring and opt-in recovery for a local model server."""

from __future__ import annotations

import json
import math
import subprocess
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from .store import SQLiteStore, StateVersionConflict


Probe = Callable[[], tuple[bool, str | None]]
Launcher = Callable[[], bool]


def health_url_for(model_url: str) -> str:
    """Map an OpenAI-compatible /v1 endpoint to llama.cpp's health endpoint."""
    base = model_url.rstrip("/")
    if base.endswith("/v1"):
        base = base[:-3]
    return f"{base}/health"


class HTTPModelHealthProbe:
    def __init__(self, model_url: str, *, timeout_seconds: float = 3.0):
        if not model_url.strip() or not math.isfinite(timeout_seconds) or timeout_seconds <= 0:
            raise ValueError("model URL and health timeout must be valid")
        self.url = health_url_for(model_url)
        self.timeout_seconds = timeout_seconds

    def __call__(self) -> tuple[bool, str | None]:
        try:
            with urlopen(Request(self.url, headers={"Accept": "application/json"}),
                         timeout=self.timeout_seconds) as response:
                if response.status != 200:
                    return False, f"http_{response.status}"
                payload = json.loads(response.read(4096).decode("utf-8"))
        except HTTPError as exc:
            status = exc.code
            try:
                if exc.fp is not None:
                    exc.close()
            except Exception:
                pass
            return False, f"http_{status}"
        except (URLError, TimeoutError, OSError):
            return False, "unavailable"
        except (UnicodeDecodeError, json.JSONDecodeError, ValueError):
            return False, "invalid_response"
        return (payload.get("status") == "ok", None if payload.get("status") == "ok"
                else "not_ready") if isinstance(payload, dict) else (False, "invalid_response")


class PowerShellModelLauncher:
    """Launch one reviewed PowerShell script; model output can never choose it."""

    def __init__(self, script_path: Path, *, timeout_seconds: float = 120.0):
        path = script_path.expanduser().resolve()
        if not path.is_absolute() or path.suffix.lower() != ".ps1":
            raise ValueError("model restart script must be an absolute .ps1 file")
        if not path.is_file():
            raise ValueError("model restart script does not exist")
        if not math.isfinite(timeout_seconds) or timeout_seconds <= 0:
            raise ValueError("launcher timeout must be positive")
        self.script_path = path
        self.timeout_seconds = timeout_seconds

    def __call__(self) -> bool:
        try:
            result = subprocess.run(
                ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                 str(self.script_path), "-Wait"],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                timeout=self.timeout_seconds, check=False,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except (OSError, subprocess.TimeoutExpired):
            return False
        return result.returncode == 0


class LocalModelGuardian:
    """Keep health state durable and restart only under explicit bounded policy."""

    STATE_KEY = "model-health:local"

    def __init__(self, store: SQLiteStore, probe: Probe, *, interval_seconds: float = 10.0,
                 failure_threshold: int = 3, launcher: Launcher | None = None,
                 restart_enabled: bool = False, restart_cooldown_seconds: float = 300.0,
                 restart_daily_limit: int = 3, heartbeat_seconds: float = 300.0):
        if (not math.isfinite(interval_seconds) or interval_seconds <= 0
                or isinstance(failure_threshold, bool) or failure_threshold < 1
                or not math.isfinite(restart_cooldown_seconds) or restart_cooldown_seconds < 0
                or isinstance(restart_daily_limit, bool) or not 0 <= restart_daily_limit <= 20
                or not math.isfinite(heartbeat_seconds) or heartbeat_seconds <= 0):
            raise ValueError("model guardian policy bounds are invalid")
        if restart_enabled and launcher is None:
            raise ValueError("restart requires an explicit launcher")
        self.store = store
        self.probe = probe
        self.interval_seconds = interval_seconds
        self.failure_threshold = failure_threshold
        self.launcher = launcher
        self.restart_enabled = restart_enabled
        self.restart_cooldown_seconds = restart_cooldown_seconds
        self.restart_daily_limit = restart_daily_limit
        self.heartbeat_seconds = heartbeat_seconds

    @staticmethod
    def _now() -> datetime:
        return datetime.now(timezone.utc)

    def _state(self) -> tuple[dict[str, Any], int]:
        found = self.store.get_state(self.STATE_KEY)
        return found if found else ({}, 0)

    def _write(self, value: dict[str, Any], event_type: str,
               event_payload: dict[str, Any]) -> None:
        for attempt in range(5):
            _current, version = self._state()
            try:
                self.store.update_state(self.STATE_KEY, value, event_type=event_type,
                    event_payload=event_payload, expected_version=version)
                return
            except StateVersionConflict:
                if attempt == 4:
                    raise
                time.sleep(0.005 * (attempt + 1))

    def run(self, stop_event: threading.Event) -> dict[str, Any]:
        previous, _version = self._state()
        status = previous.get("status")
        failures = int(previous.get("consecutive_failures", 0))
        restart_day = previous.get("restart_day")
        restart_count = int(previous.get("restart_count", 0))
        last_restart_timestamp = float(previous.get("last_restart_timestamp", 0))
        last_persisted = 0.0
        checks = 0

        while not stop_event.is_set():
            now = self._now()
            today = now.date().isoformat()
            if restart_day != today:
                restart_day, restart_count = today, 0
            healthy, error_code = self.probe()
            checks += 1
            failures = 0 if healthy else failures + 1
            current_status = "healthy" if healthy else "unhealthy"
            value = {
                "status": current_status,
                "checked_at": now.isoformat(),
                "consecutive_failures": failures,
                "error_code": error_code,
                "restart_enabled": self.restart_enabled,
                "restart_day": restart_day,
                "restart_count": restart_count,
                "last_restart_timestamp": last_restart_timestamp,
            }
            transition = current_status != status
            heartbeat_due = time.monotonic() - last_persisted >= self.heartbeat_seconds
            if transition or heartbeat_due:
                event_type = "model.health_changed" if transition else "model.health_heartbeat"
                self._write(value, event_type, {"status": current_status,
                    "error_code": error_code, "consecutive_failures": failures})
                last_persisted = time.monotonic()
                status = current_status

            cooldown_elapsed = now.timestamp() - last_restart_timestamp >= self.restart_cooldown_seconds
            can_restart = (not healthy and failures >= self.failure_threshold
                           and self.restart_enabled and self.launcher is not None
                           and restart_count < self.restart_daily_limit and cooldown_elapsed)
            if can_restart:
                restart_count += 1
                last_restart_timestamp = now.timestamp()
                started = self.launcher()
                value.update({"status": "restart_started" if started else "restart_failed",
                              "restart_count": restart_count,
                              "last_restart_timestamp": last_restart_timestamp,
                              "last_restart_at": now.isoformat()})
                self._write(value, "model.restart_attempted", {
                    "started": started, "restart_count": restart_count,
                    "daily_limit": self.restart_daily_limit})
                status = value["status"]
                last_persisted = time.monotonic()

            if stop_event.wait(self.interval_seconds):
                break
        return {"status": "stopped", "checks": checks,
                "last_health": status, "restart_count": restart_count}


def model_health_status(store: SQLiteStore) -> dict[str, Any] | None:
    found = store.get_state(LocalModelGuardian.STATE_KEY)
    return found[0] if found else None
