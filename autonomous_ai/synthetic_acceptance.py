"""Fixed no-external-I/O collaborators for literal autonomy-run acceptance."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
import traceback
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable
from uuid import UUID

from .config import Settings
from .contracts import ModelResponse
from .goals import GoalManager, GoalStatus
from .runtime import RuntimeResult
from .store import SQLiteStore
from .supervisor import EventAnalysis, ObservationSnapshot


_ROOT_NAME = "autonomous-ai-synthetic-acceptance"
_GOAL_ID = "literal-cli-recovery-zero-tool-sentinel"
_RAW_TEXT = "SYNTHETIC PRIVATE OBSERVATION MUST NEVER PERSIST"


def acceptance_root(acceptance_id: str) -> Path:
    try:
        parsed = UUID(acceptance_id)
    except (ValueError, TypeError, AttributeError) as exc:
        raise ValueError("acceptance id must be a canonical UUID") from exc
    if str(parsed) != acceptance_id:
        raise ValueError("acceptance id must be a canonical UUID")
    base = (Path(tempfile.gettempdir()) / _ROOT_NAME).resolve()
    candidate = base / str(parsed)
    resolved = candidate.resolve()
    if resolved != candidate:
        raise ValueError("acceptance path must remain inside the fixed temporary directory")
    return candidate


class _Counters:
    def __init__(self, path: Path):
        self.path = path
        self.lock = threading.Lock()
        self.values = {name: 0 for name in (
            "observe", "interpret", "runner", "probe", "launcher", "cloud", "model",
            "network", "tool", "desktop")}
        self.write()

    def increment(self, name: str) -> None:
        with self.lock:
            self.values[name] += 1
            self._write_locked()

    def write(self) -> None:
        with self.lock:
            self._write_locked()

    def _write_locked(self) -> None:
        temporary = self.path.with_suffix(".tmp")
        temporary.write_text(json.dumps(self.values, sort_keys=True), encoding="utf-8")
        temporary.replace(self.path)


class _Source:
    def __init__(self, counters: _Counters):
        self.counters = counters

    def observe(self) -> ObservationSnapshot:
        self.counters.increment("observe")
        return ObservationSnapshot("synthetic_literal_cli", "fixed-literal-fingerprint", _RAW_TEXT)


class _Interpreter:
    timeout_seconds = 0.05

    def __init__(self, phase: str, counters: _Counters, markers: Path):
        self.phase, self.counters, self.markers = phase, counters, markers

    def interpret(self, snapshot: ObservationSnapshot, *, memories=()):
        self.counters.increment("interpret")
        (self.markers / f"{self.phase}-interpreter-entered").write_text("entered", encoding="utf-8")
        if self.phase == "first":
            # The test controller terminates the host only after pending state is durable.
            threading.Event().wait()
        response = ModelResponse(f"literal-{self.phase}-request", "", "fixed-fake", "synthetic")
        analysis = EventAnalysis("none", "simple", "sensitive", 0.1,
                                 "synthetic event", None, "fixed-fake", "synthetic", None)
        return analysis, response


def _settings(database: Path) -> Settings:
    """Build isolated settings without consulting any environment variable."""
    return Settings(
        database_path=database,
        model_url=None,
        model_name=None,
        model_api_key=None,
        model_timeout=0.05,
        max_retries=0,
        persist_observation_text=False,
        model_chat_template_kwargs={},
        cloud_model_url=None,
        cloud_model_name=None,
        cloud_model_api_key=None,
        cloud_model_enabled=False,
        cloud_daily_token_budget=20_000,
        cloud_daily_request_budget=20,
        reflection_enabled=False,
        reflection_min_events=12,
        autonomous_readonly_goals_enabled=False,
        autonomous_readonly_goals_daily_limit=0,
        model_health_interval=0.1,
        model_health_timeout=0.1,
        model_autorestart_enabled=False,
        model_restart_script=None,
        model_restart_failure_threshold=3,
        model_restart_cooldown=300.0,
        model_restart_daily_limit=0,
        document_converter_python=None,
        cua_driver_executable=None,
        cua_driver_socket=None,
        cua_driver_action_socket=None,
        cua_driver_set_value_enabled=False,
    )


def run_literal_synthetic_acceptance(acceptance_id: str, phase: str, *, dispatch: Callable,
                                    dependency_type: Callable) -> int:
    if phase not in {"first", "second", "deployment"}:
        raise ValueError("synthetic acceptance phase is invalid")
    root = acceptance_root(acceptance_id)
    database = root / "autonomy.sqlite3"
    if phase == "deployment":
        markers = root / "markers" / "deployment"
        if root.exists() or database.exists() or markers.exists():
            raise RuntimeError("synthetic deployment requires a fresh UUID directory")
        root.parent.mkdir(parents=True, exist_ok=True)
        root.mkdir(exist_ok=False)
    else:
        root.mkdir(parents=True, exist_ok=True)
    markers = root / "markers" / phase
    markers.mkdir(parents=True, exist_ok=True)
    if phase == "deployment":
        host_metadata = {
            "acceptance_id": acceptance_id,
            "phase": phase,
            "pid": os.getpid(),
            "executable": str(Path(sys.executable).resolve()),
            "cwd": str(Path.cwd().resolve()),
            "argv": list(sys.argv),
        }
        (markers / "host-metadata.json").write_text(
            json.dumps(host_metadata, sort_keys=True), encoding="utf-8")
    counters = _Counters(markers / "counters.json")

    def runner_factory(goals: GoalManager):
        for goal in goals.list():
            if (goal.goal_id != _GOAL_ID
                    and goal.status in {GoalStatus.PENDING, GoalStatus.IN_PROGRESS, GoalStatus.WAITING}):
                raise RuntimeError("non-sentinel runnable goal found in synthetic acceptance database")
        goals.create(_GOAL_ID, "Synthetic zero-tool recovery sentinel",
                     max_cycles=1, max_tool_calls=0)

        def run_goal(goal_id: str, *, cancel_check: Callable[[], bool]) -> RuntimeResult:
            if goal_id != _GOAL_ID or cancel_check():
                raise RuntimeError("synthetic runner received an unexpected dispatch")
            counters.increment("runner")
            goals.transition(_GOAL_ID, GoalStatus.IN_PROGRESS,
                             command_id=f"literal-{phase}-sentinel-start")
            goals.transition(_GOAL_ID, GoalStatus.COMPLETED,
                             command_id=f"literal-{phase}-sentinel-complete")
            return RuntimeResult(_GOAL_ID, "completed", 1, 0,
                                 last_summary="synthetic zero-tool completion")
        return run_goal

    def probe() -> tuple[bool, str | None]:
        counters.increment("probe")
        return True, None

    def disabled_launcher():
        def launch() -> bool:
            counters.increment("launcher")
            return True
        return launch

    dependencies = dependency_type(
        observation_source_factory=lambda: _Source(counters),
        interpreter_factory=lambda: _Interpreter(phase, counters, markers),
        scheduled_goal_runner_factory=runner_factory,
        health_probe_factory=lambda: probe,
        disabled_launcher_factory=disabled_launcher,
    )

    try:
        if phase in {"first", "deployment"}:
            if database.exists():
                raise RuntimeError(f"{phase} synthetic phase requires a fresh acceptance database")
            with SQLiteStore(database):
                pass
            (root / "database-initialized").write_text("ready", encoding="utf-8")
        elif phase == "second":
            if not database.exists() or not (root / "database-initialized").exists():
                raise RuntimeError("second synthetic phase requires a prepared first-phase database")
            _validate_recovery_preconditions(database)
        _validate_no_other_runnable_goals(database)
        code = dispatch([
            "autonomy-run", "--monitor-interval", "0.1", "--scheduler-poll", "0.1",
            "--dispatch-runtime-limit", "1",
        ], autonomy_test_dependencies=dependencies, _settings_override=_settings(database))
        report = {"phase": phase, "main_exit_code": code, "counters": counters.values}
        (markers / "host-report.json").write_text(json.dumps(report, sort_keys=True), encoding="utf-8")
        return code
    except BaseException as exc:
        report = {"phase": phase, "error_type": type(exc).__name__, "error": str(exc),
                  "traceback": traceback.format_exc(), "counters": counters.values}
        (markers / "host-error.json").write_text(json.dumps(report, sort_keys=True), encoding="utf-8")
        raise


def _validate_recovery_preconditions(database: Path) -> None:
    with SQLiteStore(database) as store:
        def state(key: str) -> dict:
            found = store.get_state(key)
            if not found:
                raise RuntimeError(f"recovery prerequisite is missing: {key}")
            return found[0]

        parent_lease = state("autonomy:lease")
        parent_run = state("autonomy:run")
        supervisor_lease = state("supervisor:lease")
        supervisor_run = state("supervisor:run")
        checkpoint = state("supervisor:checkpoint")
        scheduler_lease = state("scheduler:lease")
        scheduler_run = state("scheduler:run")
        scheduler_checkpoint = state("scheduler:checkpoint")
        sentinel = state(f"goal:{_GOAL_ID}")
        health = state("model-health:local")
        now = datetime.now(timezone.utc).timestamp()
        parent_id = parent_lease.get("run_id")
        if (not parent_lease.get("owner") or parent_run.get("status") != "running"
                or parent_run.get("run_id") != parent_id
                or float(parent_lease.get("expires_at", 0)) > now):
            raise RuntimeError("first parent lease must be present, running, and naturally expired")
        if (not supervisor_lease.get("owner")
                or supervisor_lease.get("parent_run_id") != parent_id
                or float(supervisor_lease.get("expires_at", 0)) <= now
                or supervisor_run.get("status") != "monitoring"
                or checkpoint.get("status") != "thinking"
                or not checkpoint.get("pending_event_id")):
            raise RuntimeError("first supervisor must retain a live lease and pending observation")
        if (not scheduler_lease.get("owner_id")
                or scheduler_lease.get("parent_run_id") != parent_id
                or float(scheduler_lease.get("expires_at", 0)) <= now
                or scheduler_run.get("dispatches") != 1
                or scheduler_checkpoint.get("result", {}).get("tool_calls_used") != 0
                or sentinel.get("status") != "completed"
                or int(sentinel.get("max_tool_calls", -1)) != 0
                or int(sentinel.get("max_cycles", -1)) != 1):
            raise RuntimeError("first scheduler must retain its live lease and completed zero-tool sentinel")
        if health.get("status") != "healthy":
            raise RuntimeError("first synthetic health probe must be durably healthy")


def _validate_no_other_runnable_goals(database: Path) -> None:
    with SQLiteStore(database) as store:
        for goal in GoalManager(store).list():
            if (goal.goal_id != _GOAL_ID
                    and goal.status in {GoalStatus.PENDING, GoalStatus.IN_PROGRESS, GoalStatus.WAITING}):
                raise RuntimeError("non-sentinel runnable goal found in synthetic acceptance database")
