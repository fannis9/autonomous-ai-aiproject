"""Deterministic, replayable P8 evaluation suite for the local MVP."""

from __future__ import annotations

import json
import statistics
import tempfile
import time
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from .contracts import ModelResponse, ModelTimeout
from .desktop import ObservationError
from .goals import GoalManager, GoalStatus
from .memory import MemoryCategory, MemoryStore
from .runtime import AgentRuntime, ModelRuntimePlanner, RuntimeAction, RuntimeDecision
from .store import SQLiteStore


ROOT = Path(__file__).resolve().parent.parent
TASKS_PATH = ROOT / "eval" / "tasks.json"


@dataclass
class ReplayResult:
    task_id: str
    passed: bool
    duration_seconds: float
    checks: dict[str, bool]
    metrics: dict[str, float | int | None]
    error: str | None = None


class _Observer:
    def __init__(self, callback: Callable[[], None] | None = None):
        self.callback = callback

    def observe(self, goal, *, cancel_check):
        if self.callback:
            self.callback()
        return "p8-replay", "synthetic non-sensitive observation"


class _Planner:
    def __init__(self, *items):
        self.items = list(items)
        self.calls = 0

    def plan(self, *args):
        self.calls += 1
        result = self.items.pop(0)
        if isinstance(result, BaseException):
            raise result
        return result


class _Tool:
    name = "p8_replay_tool"
    description = "Deterministic test-only action"
    arguments_schema = {"type": "object", "required": ["value"]}
    timeout_seconds = 1

    def __init__(self):
        self.calls = 0

    def validate_arguments(self, args):
        if set(args) != {"value"} or not isinstance(args["value"], str):
            raise ValueError("invalid replay arguments")

    def execute(self, args, *, action_id, cancel_check):
        self.calls += 1
        return {"verified": True}

    def verify(self, args, result):
        return result.get("verified") is True

    def recover_action(self, action_id):
        return None


class _FakeModel:
    def __init__(self, model_name):
        self.model_name = model_name

    def generate(self, request):
        return ModelResponse(request.request_id,
            json.dumps({"summary": "replay complete", "done": True, "wait_seconds": None, "action": None}),
            self.model_name, "p8-replay")


def _restart_restore(directory: Path) -> tuple[dict[str, bool], dict[str, float | int | None]]:
    db = directory / "restart.sqlite3"
    with SQLiteStore(db) as store:
        store.update_state("eval:goal", {"status": "in_progress"}, event_type="goal.started",
                           event_payload={"goal_id": "eval"}, event_id="restart-event")
    with SQLiteStore(db) as reopened:
        state = reopened.get_state("eval:goal")
        events = reopened.list_events()
        checks = {"state_restored": state == ({"status": "in_progress"}, 1),
                  "event_restored": len(events) == 1 and events[0].event_id == "restart-event"}
    return checks, {"recovery_accuracy": sum(checks.values()) / len(checks)}


def _idempotency(directory: Path) -> tuple[dict[str, bool], dict[str, float | int | None]]:
    with SQLiteStore(directory / "idempotency.sqlite3") as store:
        first = store.append_event("eval.once", {"case": "idempotency"}, event_id="stable-eval-event")
        again = store.append_event("eval.once", {"case": "idempotency"}, event_id="stable-eval-event")
        events = store.list_events()
        checks = {"same_event_returned": first == again, "single_event": len(events) == 1}
    return checks, {"duplicate_actions": max(0, len(events) - 1)}


def _timeout(directory: Path) -> tuple[dict[str, bool], dict[str, float | int | None]]:
    with SQLiteStore(directory / "timeout.sqlite3") as store:
        goals = GoalManager(store)
        goals.create("timeout", "bounded timeout", max_cycles=3)
        planner = _Planner(ModelTimeout("synthetic timeout"), ModelTimeout("synthetic timeout"))
        runtime = AgentRuntime(store, goals, _Observer(), planner, max_model_errors=1)
        result = runtime.run("timeout")
        checks = {"failed_closed": result.status == GoalStatus.FAILED.value,
                  "retry_budget_respected": planner.calls == 2 and result.cycles_used == 2}
    return checks, {"model_requests": planner.calls, "recovery_accuracy": sum(checks.values()) / len(checks)}


def _cancel(directory: Path) -> tuple[dict[str, bool], dict[str, float | int | None]]:
    with SQLiteStore(directory / "cancel.sqlite3") as store:
        goals = GoalManager(store)
        goals.create("cancel", "cancel before planning")
        def cancel():
            goals.transition("cancel", GoalStatus.CANCELLED, command_id="external-cancel")
        planner = _Planner(RuntimeDecision("must not run", True))
        runtime = AgentRuntime(store, goals, _Observer(cancel), planner)
        result = runtime.run("cancel")
        checks = {"cancel_persisted": result.status == GoalStatus.CANCELLED.value,
                  "planner_not_called": planner.calls == 0}
    return checks, {"recovery_accuracy": sum(checks.values()) / len(checks)}


def _permission_denial(directory: Path) -> tuple[dict[str, bool], dict[str, float | int | None]]:
    with SQLiteStore(directory / "permission.sqlite3") as store:
        goals = GoalManager(store)
        goals.create("deny", "permission denial")
        tool = _Tool()
        planner = _Planner(RuntimeDecision("propose action", False,
            RuntimeAction(tool.name, {"value": "synthetic"})))
        result = AgentRuntime(store, goals, _Observer(), planner, (tool,)).run(
            "deny", approve_action=lambda *_: False)
        checks = {"approval_waiting": result.status == GoalStatus.AWAITING_CONFIRMATION.value,
                  "no_side_effect": tool.calls == 0}
    return checks, {"duplicate_actions": tool.calls}


def _model_switch(directory: Path) -> tuple[dict[str, bool], dict[str, float | int | None]]:
    outputs = []
    for name in ("provider-a", "provider-b"):
        planner = ModelRuntimePlanner(_FakeModel(name))
        decision = planner.plan(GoalManager(_store := SQLiteStore(":memory:")).create(
            f"{name}", "adapter contract"), "replay", "synthetic observation", (), (), None)
        outputs.append(decision.done)
        _store.close()
    checks = {"both_adapters_satisfy_contract": outputs == [True, True]}
    return checks, {"model_requests": 2, "provider_adapters": 2, "model_cost_usd": None}


def _backup(directory: Path) -> tuple[dict[str, bool], dict[str, float | int | None]]:
    source, backup = directory / "source.sqlite3", directory / "backup.sqlite3"
    with SQLiteStore(source) as store:
        store.update_state("eval:backup", {"status": "committed"}, event_type="eval.committed",
                           event_payload={"case": "backup"}, event_id="backup-event")
        store.backup_to(backup)
    with SQLiteStore(backup) as restored:
        checks = {"state_restored": restored.get_state("eval:backup") == ({"status": "committed"}, 1),
                  "event_restored": len(restored.list_events()) == 1 and restored.list_events()[0].event_id == "backup-event"}
    return checks, {"recovery_accuracy": sum(checks.values()) / len(checks)}


def _memory(directory: Path) -> tuple[dict[str, bool], dict[str, float | int | None]]:
    with SQLiteStore(directory / "memory.sqlite3") as store:
        source = store.append_event("eval.source", {"case": "known source"}, event_id="known-source")
        memories = MemoryStore(store)
        target = memories.add(MemoryCategory.SEMANTIC, "The evaluation fixture uses SQLite",
                              source_event_id=source.event_id, memory_id="expected-memory")
        memories.add(MemoryCategory.SEMANTIC, "The evaluation fixture uses another unrelated item",
                     source_event_id=store.append_event("eval.other", {}, event_id="other-source").event_id,
                     memory_id="distractor-memory")
        hits = memories.retrieve("evaluation fixture SQLite", limit=2)
        relevant_ids = {target.memory_id}
        retrieved_ids = {item.memory.memory_id for item in hits}
        relevant_hits = retrieved_ids & relevant_ids
        source_correct = all(item.source_event.event_id == item.memory.source_event_id for item in hits)
        checks = {"expected_memory_retrieved": target.memory_id in retrieved_ids,
                  "source_event_matches_memory": source_correct}
    recall = len(relevant_hits) / len(relevant_ids)
    precision = len(relevant_hits) / len(retrieved_ids) if retrieved_ids else 0.0
    return checks, {"memory_recall_at_k": recall, "memory_precision_at_k": precision,
                    "source_accuracy": 1.0 if source_correct else 0.0, "k": len(hits)}


_REPLAY = {
    "restart_restore": _restart_restore,
    "idempotency_no_duplicate": _idempotency,
    "timeout_is_bounded": _timeout,
    "cancel_stops_before_plan": _cancel,
    "permission_denial_no_action": _permission_denial,
    "model_adapter_switch": _model_switch,
    "backup_restore": _backup,
    "memory_retrieval_provenance": _memory,
}


def run_evaluation(*, report_path: str | Path | None = None) -> dict:
    manifest = json.loads(TASKS_PATH.read_text(encoding="utf-8"))
    results: list[ReplayResult] = []
    with tempfile.TemporaryDirectory(prefix="autonomous-ai-p8-") as temp:
        directory = Path(temp)
        for task in manifest["tasks"]:
            started = time.perf_counter()
            try:
                checks, metrics = _REPLAY[task["id"]](directory)
                error = None
            except Exception as exc:  # reports failure and continues the remaining regression corpus
                checks, metrics, error = {}, {}, f"{type(exc).__name__}: {exc}"
            duration = time.perf_counter() - started
            results.append(ReplayResult(task["id"], not error and all(checks.values()), duration,
                                        checks, metrics, error))
    durations = [item.duration_seconds for item in results]
    sorted_durations = sorted(durations)
    p95_index = max(0, min(len(sorted_durations) - 1, int(0.95 * len(sorted_durations) + 0.999) - 1))
    flattened = [metric for item in results for metric in [item.metrics]]
    def mean_metric(name: str) -> float | None:
        values = [float(item[name]) for item in flattened if isinstance(item.get(name), (float, int))]
        return statistics.mean(values) if values else None
    suite_passed = sum(item.passed for item in results) / len(results) if results else 0.0
    report = {
        "suite": manifest["suite"], "generated_at": datetime.now(timezone.utc).isoformat(),
        "deterministic": True, "environment": {"python": __import__("sys").version.split()[0], "platform": __import__("platform").platform()},
        "summary": {"tasks": len(results), "passed": sum(item.passed for item in results),
                    "task_success_rate": suite_passed, "p95_latency_seconds": sorted_durations[p95_index] if durations else None,
                    "memory_recall_at_k": mean_metric("memory_recall_at_k"),
                    "memory_precision_at_k": mean_metric("memory_precision_at_k"),
                    "source_accuracy": mean_metric("source_accuracy"),
                    "recovery_accuracy": mean_metric("recovery_accuracy"),
                    "duplicate_actions": sum(int(item.metrics.get("duplicate_actions", 0) or 0) for item in results),
                    "model_cost_usd": None, "cost_note": "Not measured by deterministic replay: its planner fixtures do not make billable or locally metered model calls. See the separate real local-model benchmark for token usage and approximate GPU energy."},
        "gates": manifest["gates"], "results": [asdict(item) for item in results],
    }
    gates = manifest["gates"]
    summary = report["summary"]
    report["gate_results"] = {
        "task_success_rate": summary["task_success_rate"] >= gates["task_success_rate_min"],
        "duplicate_actions": summary["duplicate_actions"] <= gates["duplicate_actions_max"],
        "recovery_accuracy": (summary["recovery_accuracy"] or 0) >= gates["recovery_accuracy_min"],
        "memory_recall_at_k": (summary["memory_recall_at_k"] or 0) >= gates["memory_recall_at_k_min"],
        "memory_precision_at_k": (summary["memory_precision_at_k"] or 0) >= gates["memory_precision_at_k_min"],
        "source_accuracy": (summary["source_accuracy"] or 0) >= gates["source_accuracy_min"],
        "p95_latency_seconds": summary["p95_latency_seconds"] <= gates["p95_latency_seconds_max"],
    }
    report["passed"] = all(report["gate_results"].values())
    if report_path:
        destination = Path(report_path)
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return report
