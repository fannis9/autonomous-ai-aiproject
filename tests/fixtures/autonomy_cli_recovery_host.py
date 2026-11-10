"""Fixed subprocess bootstrap for the autonomy-run CLI recovery acceptance."""

from __future__ import annotations

import json
import sys
import threading
import traceback
from pathlib import Path

from autonomous_ai import __main__ as cli
from autonomous_ai.contracts import ModelResponse
from autonomous_ai.goals import GoalManager, GoalStatus
from autonomous_ai.runtime import RuntimeResult
from autonomous_ai.supervisor import EventAnalysis, ObservationSnapshot


RAW_SYNTHETIC_TEXT = "RAW SYNTHETIC PRIVATE TEXT MUST NOT PERSIST"
GOAL_ID = "cli-recovery-zero-tool-sentinel"
COUNTER_LOCK = threading.Lock()


class SyntheticSource:
    def __init__(self, counters: dict[str, int], markers: Path):
        self.counters, self.markers = counters, markers

    def observe(self) -> ObservationSnapshot:
        self.counters["observe"] += 1
        write_counters(self.markers, self.counters)
        return ObservationSnapshot("synthetic_recovery", "fixed-recovery-fingerprint", RAW_SYNTHETIC_TEXT)


class SyntheticInterpreter:
    timeout_seconds = 0.05

    def __init__(self, mode: str, counters: dict[str, int], markers: Path):
        self.mode, self.counters, self.markers = mode, counters, markers

    def interpret(self, snapshot: ObservationSnapshot, *, memories=()):
        self.counters["interpret"] += 1
        write_counters(self.markers, self.counters)
        (self.markers / f"{self.mode}-interpreter-entered").write_text("entered", encoding="utf-8")
        if self.mode == "first":
            # The parent test terminates this host after it observes the durable pending checkpoint.
            threading.Event().wait()
        response = ModelResponse(f"{self.mode}-synthetic-request", "", "in-memory-fake", "test")
        analysis = EventAnalysis("none", "simple", "sensitive", 0.1,
                                 "synthetic recovery event", None, "in-memory-fake", "test", None)
        return analysis, response


def write_counters(markers: Path, counters: dict[str, int]) -> None:
    with COUNTER_LOCK:
        temporary = markers / "counters.json.tmp"
        temporary.write_text(json.dumps(counters, sort_keys=True), encoding="utf-8")
        temporary.replace(markers / "counters.json")


def main() -> int:
    mode, database_text, marker_text = sys.argv[1:]
    if mode not in {"first", "second"}:
        raise ValueError("mode must be first or second")
    database = Path(database_text)
    markers = Path(marker_text)
    markers.mkdir(parents=True, exist_ok=True)
    counters = {name: 0 for name in (
        "observe", "interpret", "runner", "probe", "launcher", "cloud", "model",
        "network", "tool", "desktop")}
    write_counters(markers, counters)

    def runner_factory(goals: GoalManager):
        goals.create(GOAL_ID, "Synthetic zero-tool recovery sentinel",
                     max_cycles=1, max_tool_calls=0)

        def run_goal(goal_id: str, *, cancel_check):
            if goal_id != GOAL_ID or cancel_check():
                raise AssertionError("unexpected sentinel dispatch state")
            counters["runner"] += 1
            write_counters(markers, counters)
            goals.transition(goal_id, GoalStatus.IN_PROGRESS,
                             command_id=f"{mode}-sentinel-start")
            goals.transition(goal_id, GoalStatus.COMPLETED,
                             command_id=f"{mode}-sentinel-complete")
            return RuntimeResult(goal_id, "completed", 1, 0,
                                 last_summary="synthetic zero-tool completion")
        return run_goal

    def probe():
        counters["probe"] += 1
        write_counters(markers, counters)
        return True, None

    def disabled_launcher():
        def launch() -> bool:
            counters["launcher"] += 1
            write_counters(markers, counters)
            return True
        return launch

    dependencies = cli.AutonomyRunTestDependencies(
        observation_source_factory=lambda: SyntheticSource(counters, markers),
        interpreter_factory=lambda: SyntheticInterpreter(mode, counters, markers),
        scheduled_goal_runner_factory=runner_factory,
        health_probe_factory=lambda: probe,
        disabled_launcher_factory=disabled_launcher,
    )
    try:
        code = cli.main([
            "autonomy-run", "--monitor-interval", "0.1", "--scheduler-poll", "0.1",
            "--dispatch-runtime-limit", "1",
        ], autonomy_test_dependencies=dependencies)
        report = {"mode": mode, "main_exit_code": code, "counters": counters}
        (markers / "host-report.json").write_text(json.dumps(report, sort_keys=True), encoding="utf-8")
        return code
    except BaseException as exc:
        report = {"mode": mode, "error_type": type(exc).__name__, "error": str(exc),
                  "traceback": traceback.format_exc(), "counters": counters}
        (markers / "host-error.json").write_text(json.dumps(report, sort_keys=True), encoding="utf-8")
        raise


if __name__ == "__main__":
    raise SystemExit(main())
