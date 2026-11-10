"""Command line entry point for the persistent local agent MVP."""

from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
import sys
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable, Protocol
from uuid import UUID

from .cognition import ReadOnlyCognitionLoop, TextObservation
from .action_approval import ActionApprovalService
from .autonomy import (PersistentAutonomyService, autonomy_status,
                       request_autonomy_control)
from .assistant_host import AssistantApplication
from .clipboard import WindowsClipboardAdapter
from .clipboard_bridge import ClipboardBridge
from .clipboard_coordinator import ClipboardCoordinator
from .config import Settings
from .cognitive_mode import DurableGoalMetadataObserver
from .cua_driver import CuaDriverObserver, CuaDriverSetValueTool
from .models import (OpenAICompatibleModel, PlanProposer, SerializedModel,
                     preflight_local_model_request)
from .model_health import HTTPModelHealthProbe, LocalModelGuardian, PowerShellModelLauncher
from .memory import MemoryCategory, MemoryStore
from .desktop import (ObservationError, SetValueRequest, WindowsRuntimeObserver, WindowsSetValueTool,
                      WindowsUIAAdapter, WindowsUIAObserver,
                      record_action_prepared, record_action_result, record_action_review, record_action_uncertain,
                      record_observation)
from .store import SQLiteStore
from .goals import GoalKind, GoalManager, GoalStatus
from .runtime import AgentRuntime, ModelRuntimePlanner
from .notes import NoteTaskObserver, WorkspaceCreateNoteTool
from .note_workflows import NoteWorkflowRepository
from .note_workflow_runner import (NoteWorkflowRunner, WorkflowGuardedModel,
                                   local_workflow_model_descriptor)
from .reflection import (LocalReflectionPlanner, PersistentReflectionEngine,
                         list_reflection_candidates, reflection_status,
                         review_reflection_candidate)
from .scheduler import (PersistentGoalScheduler, request_scheduler_control,
                        scheduler_status)
from .skills import SkillStore, SkillTask, evaluate_safe_value_skill, ALLOWED_PROCEDURE_STEPS
from .supervisor import (ForegroundUIASource, LocalEventInterpreter, PersistentSupervisor,
                         ObservationSource, ObservationSnapshot, list_supervisor_candidates, request_supervisor_control,
                         review_supervisor_candidate, supervisor_status)
from uuid import uuid4


class _InjectedInterpreter(Protocol):
    timeout_seconds: float

    def interpret(self, snapshot: ObservationSnapshot, *, memories=()) -> tuple[object, object]: ...


class _InjectedScheduledRunner(Protocol):
    def __call__(self, goal_id: str, *, cancel_check: Callable[[], bool]) -> object: ...


@dataclass(frozen=True)
class AutonomyRunTestDependencies:
    """Programmatic-only collaborators for safe autonomy-run integration tests."""

    observation_source_factory: Callable[[], ObservationSource]
    interpreter_factory: Callable[[], _InjectedInterpreter]
    scheduled_goal_runner_factory: Callable[[GoalManager], _InjectedScheduledRunner]
    health_probe_factory: Callable[[], Callable[[], tuple[bool, str | None]]]
    disabled_launcher_factory: Callable[[], Callable[[], bool] | None]
    clipboard_fake_adapter_factory: Callable[[], object] | None = None


def _clipboard_adapter_factory(command: str, *, native_enabled: bool,
                               injected: AutonomyRunTestDependencies | None):
    """Select an explicit host adapter without constructing or invoking it."""
    if command != "assistant-run":
        return None
    if native_enabled:
        if injected is not None:
            raise ValueError("native_clipboard_with_test_dependencies")
        return WindowsClipboardAdapter
    if injected is not None:
        return injected.clipboard_fake_adapter_factory
    return None


def _supervisor_desktop_observer(settings: Settings):
    """Select the optional read-only upstream observer without starting it."""
    if settings.cua_driver_executable is None:
        return None
    return CuaDriverObserver(settings.cua_driver_executable,
                             socket=settings.cua_driver_socket)


def _runtime_desktop_components(settings: Settings, store: SQLiteStore):
    """Select one matched observer/action backend; constructing it performs no I/O."""
    if settings.cua_driver_set_value_enabled:
        assert settings.cua_driver_executable is not None
        assert settings.cua_driver_action_socket is not None
        observer = CuaDriverObserver(settings.cua_driver_executable,
            socket=settings.cua_driver_action_socket, expose_action_targets=True)
        tool = CuaDriverSetValueTool(store, settings.cua_driver_executable,
                                     socket=settings.cua_driver_action_socket)
        return WindowsRuntimeObserver(store, observer), tool
    return WindowsRuntimeObserver(store), WindowsSetValueTool(store)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="autonomous-ai", description="Persistent local AI with a bounded desktop adapter")
    commands = parser.add_subparsers(dest="command", required=True)
    start = commands.add_parser("start", help="start a bounded text-only session")
    start.add_argument("--session", required=True)
    start.add_argument("--goal", required=True)
    start.add_argument("--source", default="user_text")
    start.add_argument("--observation", required=True, help="text supplied directly by the user")
    start.add_argument("--max-turns", type=int, default=1)
    resume = commands.add_parser("resume", help="resume a session (supply text again in privacy mode)")
    resume.add_argument("--session", required=True)
    resume.add_argument("--source")
    resume.add_argument("--observation")
    for name in ("status", "pause", "cancel"):
        command = commands.add_parser(name)
        command.add_argument("--session", required=True)
    mem_add = commands.add_parser("memory-add", help="store a memory linked to an existing event")
    mem_add.add_argument("--category", choices=[item.value for item in MemoryCategory], required=True)
    mem_add.add_argument("--content", required=True)
    mem_add.add_argument("--source-event", required=True)
    mem_add.add_argument("--claim-key")
    mem_add.add_argument("--confidence", type=float, default=1.0)
    mem_search = commands.add_parser("memory-search", help="search active memories with evidence")
    mem_search.add_argument("query", nargs="?", default="")
    mem_search.add_argument("--category", choices=[item.value for item in MemoryCategory], action="append", default=[])
    mem_search.add_argument("--limit", type=int, default=10)
    mem_search.add_argument("--max-chars", type=int, default=4000)
    observe = commands.add_parser("observe-foreground", help="explicitly capture read-only accessibility text from the current foreground window")
    observe.add_argument("--confirm-readonly", action="store_true", help="confirm this command may read the foreground window's accessibility text")
    observe.add_argument("--max-elements", type=int, default=120)
    observe.add_argument("--max-chars", type=int, default=12000)
    observe_run = commands.add_parser("observe-and-reason", help="explicitly capture foreground text and request a read-only proposal")
    observe_run.add_argument("--confirm-readonly", action="store_true")
    observe_run.add_argument("--session", required=True)
    observe_run.add_argument("--goal", required=True)
    observe_run.add_argument("--max-turns", type=int, default=1)
    observe_run.add_argument("--max-elements", type=int, default=120)
    observe_run.add_argument("--max-chars", type=int, default=12000)
    set_value = commands.add_parser("desktop-set-value", help="set one foreground Edit value and verify it; never submits")
    set_value.add_argument("--confirm-action", action="store_true", help="confirm this exact foreground edit operation")
    set_value.add_argument("--window-fingerprint", required=True)
    set_value.add_argument("--automation-id", required=True)
    set_value.add_argument("--name", required=True)
    set_value.add_argument("--value", required=True)
    commands.add_parser("desktop-actions", help="list desktop actions that need manual outcome review")
    dashboard = commands.add_parser("dashboard", help="serve the local-only autonomy control panel")
    dashboard.add_argument("--port", type=int, default=8765)
    review_action = commands.add_parser("desktop-action-review", help="record a human inspection of an uncertain action")
    review_action.add_argument("--action-id", required=True)
    review_action.add_argument("--outcome", choices=["applied", "not-applied"], required=True)
    review_action.add_argument("--confirm-inspected", action="store_true")
    goal_create = commands.add_parser("goal-create", help="create a persistent, budgeted task goal")
    goal_create.add_argument("--goal-id", required=True)
    goal_create.add_argument("--title", required=True)
    goal_create.add_argument("--kind", choices=[kind.value for kind in GoalKind], default=GoalKind.USER_TASK.value)
    goal_create.add_argument("--priority", type=int)
    goal_create.add_argument("--max-cycles", type=int, default=5)
    goal_create.add_argument("--max-tool-calls", type=int, default=3)
    goal_create.add_argument("--deadline-seconds", type=int)
    commands.add_parser("goal-list", help="list goals in priority order")
    for name in ("goal-pause", "goal-cancel"):
        command = commands.add_parser(name)
        command.add_argument("--goal-id", required=True)
    goal_wake = commands.add_parser("goal-wake", help="wake a waiting goal")
    goal_wake.add_argument("--goal-id", required=True)
    goal_wake.add_argument("--force", action="store_true", help="wake before its scheduled time")
    agent_run = commands.add_parser("agent-run", help="run bounded observe/reason/plan/act/verify cycles")
    agent_run.add_argument("--goal-id", required=True)
    agent_run.add_argument("--wait", action="store_true", help="remain alive through scheduled waits")
    agent_run.add_argument("--runtime-limit", type=float, default=300)
    agent_review = commands.add_parser("agent-action-review", help="record manual review of a recovered/uncertain task action")
    agent_review.add_argument("--goal-id", required=True)
    agent_review.add_argument("--action-id", required=True)
    agent_review.add_argument("--outcome", choices=["applied", "not-applied"], required=True)
    agent_review.add_argument("--confirm-inspected", action="store_true")
    scheduler_run = commands.add_parser("scheduler-run",
        help="continuously dispatch one safe cognition cycle from the persistent goal queue")
    scheduler_run.add_argument("--poll-interval", type=float, default=1.0)
    scheduler_run.add_argument("--dispatch-runtime-limit", type=float, default=120.0)
    scheduler_run.add_argument("--max-dispatches", type=int)
    scheduler_run.add_argument("--exit-when-idle", action="store_true")
    scheduler_run.add_argument("--cognitive-only", action="store_true",
        help="dispatch only zero-tool goals using durable goal metadata; no desktop observation")
    commands.add_parser("scheduler-status", help="show scheduler, lease, queue, and last dispatch state")
    for name in ("scheduler-pause", "scheduler-resume", "scheduler-stop"):
        commands.add_parser(name, help=f"request the goal scheduler to {name.removeprefix('scheduler-')}")
    autonomy_run = commands.add_parser("autonomy-run",
        help="run the monitor, scheduler, and idle reflection under one lifecycle")
    autonomy_run.add_argument("--monitor-interval", type=float, default=5.0)
    autonomy_run.add_argument("--scheduler-poll", type=float, default=1.0)
    autonomy_run.add_argument("--dispatch-runtime-limit", type=float, default=120.0)
    autonomy_run.add_argument("--synthetic-acceptance-id",
        help="fixed synthetic recovery acceptance UUID (requires --synthetic-acceptance-phase)")
    autonomy_run.add_argument("--synthetic-acceptance-phase", choices=("first", "second", "deployment"),
        help="run a fixed phase of the synthetic recovery or deployment acceptance")
    assistant_run = commands.add_parser("assistant-run",
        help="run the autonomy lifecycle and local Dashboard under one host")
    assistant_run.add_argument("--port", type=int, default=8765)
    assistant_run.add_argument("--monitor-interval", type=float, default=5.0)
    assistant_run.add_argument("--scheduler-poll", type=float, default=1.0)
    assistant_run.add_argument("--dispatch-runtime-limit", type=float, default=120.0)
    assistant_run.add_argument("--enable-native-clipboard", action="store_true",
        help="enable the confirmed one-shot Windows clipboard capability for this unified host")
    assistant_run.add_argument("--no-observation", action="store_true",
        help="run the unified host without constructing the foreground observation module")
    assistant_run.add_argument("--manual-actions-only", action="store_true",
        help="service explicitly confirmed manual capabilities without automatically dispatching goals")
    commands.add_parser("autonomy-status", help="show the unified and child lifecycle states")
    for name in ("autonomy-pause", "autonomy-resume", "autonomy-stop"):
        commands.add_parser(name, help=f"request the complete autonomy lifecycle to {name.removeprefix('autonomy-')}")
    commands.add_parser("reflection-run", help="run one bounded local background reflection if enough events exist")
    commands.add_parser("reflection-status", help="show reflection cursor, lease, and last result")
    commands.add_parser("reflection-candidates", help="list reviewable memory and goal candidates")
    reflection_review = commands.add_parser("reflection-review", help="approve or reject one reflection candidate")
    reflection_review.add_argument("--candidate-id", required=True)
    reflection_review.add_argument("--decision", choices=["approve", "reject"], required=True)
    evaluate = commands.add_parser("evaluate", help="replay the deterministic P8 regression suite")
    evaluate.add_argument("--report", default="work/p8-evaluation-latest.json")
    skill_propose = commands.add_parser("skill-propose", help="record an evidence-backed declarative skill candidate")
    skill_propose.add_argument("--skill-id", required=True)
    skill_propose.add_argument("--name", required=True)
    skill_propose.add_argument("--description", required=True)
    skill_propose.add_argument("--applicability-json", required=True)
    skill_propose.add_argument("--evidence-event", action="append", required=True)
    skill_propose.add_argument("--failure-mode", action="append", required=True)
    skill_propose.add_argument("--step", choices=sorted(ALLOWED_PROCEDURE_STEPS), action="append", required=True)
    skill_eval = commands.add_parser("skill-evaluate", help="evaluate candidate steps on isolated held-out fixtures")
    skill_eval.add_argument("--skill-id", required=True)
    skill_eval.add_argument("--cases", default="eval/skill_tasks.json")
    skill_eval.add_argument("--minimum-score", type=float, default=1.0)
    skill_review = commands.add_parser("skill-approve", help="review and activate an evaluated skill version")
    skill_review.add_argument("--skill-id", required=True)
    skill_review.add_argument("--reviewer", required=True)
    skill_reject = commands.add_parser("skill-reject", help="reject a candidate skill version")
    skill_reject.add_argument("--skill-id", required=True)
    skill_reject.add_argument("--reviewer", required=True)
    skill_reject.add_argument("--reason", required=True)
    skill_rollback = commands.add_parser("skill-rollback", help="restore a prior approved skill version")
    skill_rollback.add_argument("--skill-id", required=True)
    skill_rollback.add_argument("--version", type=int, required=True)
    skill_rollback.add_argument("--reviewer", required=True)
    skill_rollback.add_argument("--reason", required=True)
    commands.add_parser("skill-list", help="list skill versions and active status")
    monitor = commands.add_parser("monitor", help="continuously observe changes and think locally when they occur")
    monitor.add_argument("--interval", type=float, default=5.0)
    commands.add_parser("monitor-status", help="show persistent monitor state without reading the screen")
    commands.add_parser("monitor-goals", help="list locally proposed goal candidates awaiting review")
    candidate_review = commands.add_parser("monitor-goal-review", help="approve or reject one proposed goal")
    candidate_review.add_argument("--candidate-id", required=True)
    candidate_review.add_argument("--decision", choices=["approve", "reject"], required=True)
    for name in ("monitor-pause", "monitor-resume", "monitor-stop"):
        commands.add_parser(name, help=f"request the running monitor to {name.removeprefix('monitor-')}")
    commands.add_parser("demo", help="show database path and model configuration")
    return parser


def _print_result(result: object) -> None:
    print(json.dumps({"session_id": result.session_id, "status": result.status,
        "completed_turns": result.completed_turns, "proposals": result.proposals}, ensure_ascii=False, indent=2))


def _local_model(settings: Settings, store: SQLiteStore, *, cancel_check=None,
                 workflow_uploaded: bool = False) -> SerializedModel:
    assert settings.model_url and settings.model_name
    if cancel_check is not None:
        local_workflow_model_descriptor(settings)
    inner = OpenAICompatibleModel(settings.model_url, settings.model_name,
        api_key=settings.model_api_key,
        chat_template_kwargs=({"enable_thinking": False} if workflow_uploaded
                              else settings.model_chat_template_kwargs),
        local_only=cancel_check is not None)
    if cancel_check is not None:
        # The fixed workflow checks its source/claim again after lease acquisition.
        inner = WorkflowGuardedModel(inner, cancel_check)
    return SerializedModel(store, inner,
        lease_name=f"{settings.model_url}|{settings.model_name}",
        max_wait_seconds=settings.model_timeout)


def main(argv: list[str] | None = None, *,
         autonomy_test_dependencies: AutonomyRunTestDependencies | None = None,
         _settings_override: Settings | None = None) -> int:
    args = _parser().parse_args(argv)
    if args.command == "autonomy-run":
        acceptance_id = args.synthetic_acceptance_id
        acceptance_phase = args.synthetic_acceptance_phase
        if (acceptance_id is None) != (acceptance_phase is None):
            print("--synthetic-acceptance-id and --synthetic-acceptance-phase must be used together.",
                  file=sys.stderr)
            return 2
        if acceptance_id is not None:
            if autonomy_test_dependencies is not None or _settings_override is not None:
                print("Synthetic acceptance cannot be combined with injected programmatic arguments.",
                      file=sys.stderr)
                return 2
            try:
                parsed_id = UUID(acceptance_id)
            except (ValueError, AttributeError, TypeError):
                print("--synthetic-acceptance-id must be a canonical UUID.", file=sys.stderr)
                return 2
            if str(parsed_id) != acceptance_id:
                print("--synthetic-acceptance-id must be a canonical UUID.", file=sys.stderr)
                return 2
            from .synthetic_acceptance import run_literal_synthetic_acceptance
            return run_literal_synthetic_acceptance(str(parsed_id), acceptance_phase,
                dispatch=main, dependency_type=AutonomyRunTestDependencies)
    if autonomy_test_dependencies is not None and args.command not in {"autonomy-run", "assistant-run"}:
        print("Test dependencies are supported only for autonomy-run and assistant-run.", file=sys.stderr)
        return 2
    if _settings_override is not None:
        if autonomy_test_dependencies is None or args.command not in {"autonomy-run", "assistant-run"}:
            print("Internal settings override requires injected autonomy dependencies.",
                  file=sys.stderr)
            return 2
        settings = _settings_override
    else:
        try:
            settings = Settings.from_env()
        except ValueError as exc:
            print(f"Configuration error: {exc}", file=sys.stderr)
            return 2
    if args.command == "demo":
        print(f"Database: {settings.database_path.resolve()}")
        print(f"Model: {settings.model_name if settings.model_url and settings.model_name else 'not configured'}")
        return 0
    if args.command == "evaluate":
        from .evaluation import run_evaluation
        report = run_evaluation(report_path=args.report)
        print(json.dumps({"passed": report["passed"], "report": str(args.report),
                          "summary": report["summary"], "gate_results": report["gate_results"]},
                         ensure_ascii=False, indent=2))
        return 0 if report["passed"] else 1
    if args.command == "dashboard":
        from .dashboard import serve_dashboard
        from .local_conversation import LiteralLoopbackAdapter
        try:
            approved_conversation_adapter = LiteralLoopbackAdapter(
                host="127.0.0.1", port=8080, model_selector="local-model",
                public_model_id="local-model")
            return serve_dashboard(settings, port=args.port,
                                   conversation_adapter=approved_conversation_adapter)
        except OSError as exc:
            print(f"Dashboard error: {exc}", file=sys.stderr)
            return 1
    try:
        with SQLiteStore(settings.database_path) as store:
            memories = MemoryStore(store)
            skills = SkillStore(store)
            if args.command == "autonomy-status":
                print(json.dumps(autonomy_status(store), ensure_ascii=False, indent=2))
                return 0
            if args.command in {"autonomy-pause", "autonomy-resume", "autonomy-stop"}:
                command = {"autonomy-pause": "pause", "autonomy-resume": "run",
                           "autonomy-stop": "stop"}[args.command]
                print(json.dumps(request_autonomy_control(store, command), ensure_ascii=False, indent=2))
                return 0
            if args.command == "scheduler-status":
                print(json.dumps(scheduler_status(store), ensure_ascii=False, indent=2))
                return 0
            if args.command in {"scheduler-pause", "scheduler-resume", "scheduler-stop"}:
                command = {"scheduler-pause": "pause", "scheduler-resume": "run",
                           "scheduler-stop": "stop"}[args.command]
                print(json.dumps(request_scheduler_control(store, command), ensure_ascii=False, indent=2))
                return 0
            if args.command == "reflection-status":
                print(json.dumps(reflection_status(store), ensure_ascii=False, indent=2))
                return 0
            if args.command == "reflection-candidates":
                print(json.dumps(list_reflection_candidates(store), ensure_ascii=False, indent=2))
                return 0
            if args.command == "reflection-review":
                result = review_reflection_candidate(store, args.candidate_id,
                    approve=args.decision == "approve")
                print(json.dumps(result, ensure_ascii=False, indent=2))
                return 0
            if args.command == "monitor-status":
                print(json.dumps(supervisor_status(store), ensure_ascii=False, indent=2))
                return 0
            if args.command == "monitor-goals":
                print(json.dumps(list_supervisor_candidates(store), ensure_ascii=False, indent=2))
                return 0
            if args.command == "monitor-goal-review":
                result = review_supervisor_candidate(store, args.candidate_id,
                    approve=args.decision == "approve")
                print(json.dumps(result, ensure_ascii=False, indent=2))
                return 0
            if args.command in {"monitor-pause", "monitor-resume", "monitor-stop"}:
                command = {"monitor-pause": "pause", "monitor-resume": "run", "monitor-stop": "stop"}[args.command]
                print(json.dumps(request_supervisor_control(store, command), ensure_ascii=False, indent=2))
                return 0
            if args.command == "monitor":
                if not settings.model_url or not settings.model_name:
                    print("Configure the local model before starting continuous monitoring.", file=sys.stderr)
                    return 2
                local_model = _local_model(settings, store)
                cloud_model = None
                if settings.cloud_model_url and settings.cloud_model_name:
                    cloud_model = OpenAICompatibleModel(settings.cloud_model_url,
                        settings.cloud_model_name, api_key=settings.cloud_model_api_key)
                from .observation_scope import ObservationScopeStore
                supervisor = PersistentSupervisor(store, ForegroundUIASource(
                    _supervisor_desktop_observer(settings),
                    scope_store=ObservationScopeStore(store)),
                    LocalEventInterpreter(local_model, timeout_seconds=settings.model_timeout),
                    poll_interval=args.interval, cloud_model=cloud_model,
                    cloud_enabled=settings.cloud_model_enabled,
                    cloud_daily_token_budget=settings.cloud_daily_token_budget,
                    cloud_daily_request_budget=settings.cloud_daily_request_budget)
                print(json.dumps({"status": "starting", "poll_interval_seconds": args.interval,
                    "local_model": settings.model_name,
                    "cloud_enabled": settings.cloud_model_enabled,
                    "cloud_model_configured": cloud_model is not None,
                    "screen_text_persisted": False,
                    "note": "Ctrl+C pauses cleanly; use monitor-pause/resume/stop from another terminal."},
                    ensure_ascii=False, indent=2))
                try:
                    result = supervisor.run()
                except KeyboardInterrupt:
                    print(json.dumps({"status": "paused", "reason": "keyboard_interrupt"}, ensure_ascii=False))
                    return 130
                print(json.dumps(result, ensure_ascii=False, indent=2))
                return 0
            if args.command in {"autonomy-run", "assistant-run"}:
                if (autonomy_test_dependencies is None
                        and (not settings.model_url or not settings.model_name)):
                    print("Configure AUTONOMOUS_AI_MODEL_URL and AUTONOMOUS_AI_MODEL_NAME first.", file=sys.stderr)
                    return 2
                if args.dispatch_runtime_limit <= 0:
                    print("--dispatch-runtime-limit must be positive.", file=sys.stderr)
                    return 2
                injected = autonomy_test_dependencies
                native_clipboard_requested = bool(args.command == "assistant-run"
                    and args.enable_native_clipboard)
                observation_disabled = bool(args.command == "assistant-run" and args.no_observation)
                manual_actions_only = bool(args.command == "assistant-run"
                    and args.manual_actions_only)
                try:
                    clipboard_adapter_factory = _clipboard_adapter_factory(args.command,
                        native_enabled=native_clipboard_requested, injected=injected)
                except ValueError:
                    print("Native clipboard cannot be combined with injected test dependencies.",
                          file=sys.stderr)
                    return 2
                if injected is not None and settings.model_autorestart_enabled:
                    print("Test dependencies require model autorestart to be disabled.", file=sys.stderr)
                    return 2
                model_launcher = (injected.disabled_launcher_factory() if injected is not None else
                                  (PowerShellModelLauncher(settings.model_restart_script)
                                   if settings.model_autorestart_enabled
                                   and settings.model_restart_script is not None else None))

                service: PersistentAutonomyService | None = None
                clipboard_bridge = ClipboardBridge() if clipboard_adapter_factory is not None else None

                def supervisor_worker(stop_event):
                    if observation_disabled:
                        while not stop_event.wait(0.25):
                            pass
                        return {"status": "stopped", "reason": "observation_disabled"}
                    with SQLiteStore(settings.database_path) as worker_store:
                        if injected is not None:
                            supervisor = PersistentSupervisor(worker_store,
                                injected.observation_source_factory(),
                                injected.interpreter_factory(),
                                poll_interval=args.monitor_interval, cloud_model=None,
                                cloud_enabled=False, parent_run_id=service.run_id)
                            return supervisor.run(stop_event=stop_event)
                        local = _local_model(settings, worker_store)
                        cloud = None
                        if settings.cloud_model_url and settings.cloud_model_name:
                            cloud = OpenAICompatibleModel(settings.cloud_model_url,
                                settings.cloud_model_name, api_key=settings.cloud_model_api_key)
                        from .observation_scope import ObservationScopeStore
                        supervisor = PersistentSupervisor(worker_store, ForegroundUIASource(
                            _supervisor_desktop_observer(settings),
                            scope_store=ObservationScopeStore(worker_store)),
                            LocalEventInterpreter(local, timeout_seconds=settings.model_timeout),
                            poll_interval=args.monitor_interval, cloud_model=cloud,
                            cloud_enabled=settings.cloud_model_enabled,
                            cloud_daily_token_budget=settings.cloud_daily_token_budget,
                            cloud_daily_request_budget=settings.cloud_daily_request_budget,
                            parent_run_id=service.run_id)
                        return supervisor.run(stop_event=stop_event)

                def scheduler_worker(stop_event):
                    with SQLiteStore(settings.database_path) as worker_store:
                        worker_goals = GoalManager(worker_store)
                        if manual_actions_only:
                            scheduler = None
                            coordinator = None
                            if clipboard_bridge is not None:
                                coordinator = ClipboardCoordinator(worker_store,
                                    lifecycle_run_id=service.run_id,
                                    scheduler_identity=lambda: scheduler.action_approval_identity()
                                        if scheduler is not None else {},
                                    adapter=clipboard_adapter_factory(),
                                    host_epoch=clipboard_bridge.generation,
                                    current_host_epoch=clipboard_bridge.current_generation)
                                clipboard_bridge.bind(coordinator)

                            def reject_automatic_dispatch(_goal_id: str, *, cancel_check):
                                raise AssertionError(
                                    "manual-actions-only scheduler attempted automatic goal dispatch")

                            scheduler = PersistentGoalScheduler(worker_store, worker_goals,
                                reject_automatic_dispatch,
                                poll_interval=args.scheduler_poll,
                                lease_seconds=max(600.0, args.dispatch_runtime_limit + 60.0),
                                manual_actions_only=True,
                                parent_run_id=service.run_id,
                                sleep=clipboard_bridge.scheduler_sleep
                                    if clipboard_bridge is not None else None)
                            try:
                                return scheduler.run(wait=True, stop_event=stop_event)
                            finally:
                                if clipboard_bridge is not None:
                                    clipboard_bridge.drain(coordinator)
                                    clipboard_bridge.unbind()
                        if injected is not None:
                            runner = injected.scheduled_goal_runner_factory(worker_goals)
                            if clipboard_bridge is not None:
                                scheduler = None
                                goal_runner = runner
                                coordinator = ClipboardCoordinator(worker_store,
                                    lifecycle_run_id=service.run_id,
                                    scheduler_identity=lambda: scheduler.action_approval_identity()
                                        if scheduler is not None else {},
                                    adapter=clipboard_adapter_factory(),
                                    host_epoch=clipboard_bridge.generation,
                                    current_host_epoch=clipboard_bridge.current_generation)
                                clipboard_bridge.bind(coordinator)

                                def bridged_runner(goal_id, *, cancel_check):
                                    clipboard_bridge.drain(coordinator)
                                    try:
                                        return goal_runner(goal_id, cancel_check=cancel_check)
                                    finally:
                                        clipboard_bridge.drain(coordinator)

                                runner = bridged_runner
                            scheduler = PersistentGoalScheduler(worker_store, worker_goals, runner,
                                poll_interval=args.scheduler_poll,
                                lease_seconds=max(600.0, args.dispatch_runtime_limit + 60.0),
                                parent_run_id=service.run_id,
                                sleep=clipboard_bridge.scheduler_sleep if clipboard_bridge is not None else None)
                            try:
                                return scheduler.run(wait=True, stop_event=stop_event)
                            finally:
                                if clipboard_bridge is not None:
                                    clipboard_bridge.drain(coordinator)
                                    clipboard_bridge.unbind()
                        worker_memories = MemoryStore(worker_store)
                        worker_skills = SkillStore(worker_store)
                        local = _local_model(settings, worker_store)
                        scheduler = None
                        approval_service = ActionApprovalService(worker_store, worker_goals,
                            lambda: scheduler.action_approval_identity()
                            if scheduler is not None else {})
                        desktop_observer, desktop_tool = _runtime_desktop_components(
                            settings, worker_store)
                        runtime = AgentRuntime(worker_store, worker_goals,
                            NoteTaskObserver(worker_store, Path(settings.database_path).parent / "notes",
                                desktop_observer),
                            ModelRuntimePlanner(local, timeout_seconds=settings.model_timeout,
                                                skill_store=worker_skills),
                            (desktop_tool,
                             WorkspaceCreateNoteTool(worker_store, Path(settings.database_path).parent / "notes")),
                            memory_store=worker_memories,
                            max_model_errors=settings.max_retries,
                            action_approval_service=approval_service)

                        workflow_repository = NoteWorkflowRepository(worker_store,
                            Path(settings.database_path).parent / "notes")
                        try:
                            workflow_model = local_workflow_model_descriptor(settings)
                        except ValueError:
                            workflow_model = None
                        workflow_runner = NoteWorkflowRunner(worker_store, worker_goals,
                            workflow_repository, runtime,
                            lambda guard, *, uploaded_file=False: _local_model(settings, worker_store,
                                cancel_check=guard, workflow_uploaded=uploaded_file),
                            scheduler_identity=lambda: scheduler.action_approval_identity(),
                            local_model=workflow_model, model_timeout=settings.model_timeout,
                            local_preflight=lambda request: preflight_local_model_request(
                                base_url=settings.model_url or "", model_name=settings.model_name or "",
                                request=request))

                        def run_goal(goal_id: str, *, cancel_check):
                            if worker_goals.get(goal_id).kind == GoalKind.NOTE_WORKFLOW:
                                return workflow_runner.run(goal_id, cancel_check=cancel_check)
                            return runtime.run(goal_id, approve_action=None, wait_for_wake=False,
                                max_runtime_seconds=args.dispatch_runtime_limit,
                                cancel_check=cancel_check, max_cycles_per_run=1,
                                resume_suspended=False)

                        coordinator = None
                        if clipboard_bridge is not None:
                            goal_runner = run_goal
                            coordinator = ClipboardCoordinator(worker_store,
                                lifecycle_run_id=service.run_id,
                                scheduler_identity=lambda: scheduler.action_approval_identity()
                                    if scheduler is not None else {},
                                adapter=clipboard_adapter_factory(),
                                host_epoch=clipboard_bridge.generation,
                                current_host_epoch=clipboard_bridge.current_generation)
                            clipboard_bridge.bind(coordinator)

                            def run_goal(goal_id: str, *, cancel_check):
                                clipboard_bridge.drain(coordinator)
                                try:
                                    return goal_runner(goal_id, cancel_check=cancel_check)
                                finally:
                                    clipboard_bridge.drain(coordinator)

                        reflection = None
                        if settings.reflection_enabled:
                            reflection = PersistentReflectionEngine(worker_store,
                                LocalReflectionPlanner(local,
                                    timeout_seconds=settings.model_timeout),
                                min_events=settings.reflection_min_events,
                                auto_admit_read_only_goals=settings.autonomous_readonly_goals_enabled,
                                max_auto_goals_per_day=settings.autonomous_readonly_goals_daily_limit)
                        def idle_reflection() -> bool:
                            assert reflection is not None
                            return reflection.run_once(cancel_check=lambda:
                                scheduler is not None and scheduler._should_stop_dispatch())

                        scheduler = PersistentGoalScheduler(worker_store, worker_goals, run_goal,
                            poll_interval=args.scheduler_poll,
                            lease_seconds=max(600.0, args.dispatch_runtime_limit + 60.0),
                            idle_hook=idle_reflection if reflection is not None else None,
                            parent_run_id=service.run_id,
                            sleep=clipboard_bridge.scheduler_sleep if clipboard_bridge is not None else None)
                        try:
                            return scheduler.run(wait=True, stop_event=stop_event)
                        finally:
                            if clipboard_bridge is not None:
                                clipboard_bridge.drain(coordinator)
                                clipboard_bridge.unbind()

                def model_guardian_worker(stop_event):
                    with SQLiteStore(settings.database_path) as worker_store:
                        probe = (injected.health_probe_factory() if injected is not None else
                                 HTTPModelHealthProbe(settings.model_url,
                                     timeout_seconds=settings.model_health_timeout))
                        guardian = LocalModelGuardian(worker_store,
                            probe,
                            interval_seconds=settings.model_health_interval,
                            failure_threshold=settings.model_restart_failure_threshold,
                            launcher=model_launcher,
                            restart_enabled=(settings.model_autorestart_enabled if injected is None else False),
                            restart_cooldown_seconds=settings.model_restart_cooldown,
                            restart_daily_limit=settings.model_restart_daily_limit)
                        return guardian.run(stop_event)

                def reminder_worker(stop_event):
                    from .reminders import ReminderWorker
                    with SQLiteStore(settings.database_path) as reminder_store:
                        return ReminderWorker(reminder_store, service.run_id,
                                              poll_interval=1.0).run(stop_event)

                def build_service(lifecycle_store: SQLiteStore) -> PersistentAutonomyService:
                    return PersistentAutonomyService(lifecycle_store, supervisor_worker, scheduler_worker,
                        model_guardian_worker=model_guardian_worker,
                        reminder_worker=reminder_worker if injected is None else None)

                components = [("manual_action_scheduler" if manual_actions_only
                               else "priority_scheduler"), "model_health_guardian"]
                components.append("observation_disabled" if observation_disabled
                                  else "foreground_event_monitor")
                if injected is None:
                    components.append("reminder_inbox_worker")
                if settings.reflection_enabled and injected is None and not manual_actions_only:
                    components.append("idle_reflection")
                if native_clipboard_requested:
                    components.append("confirmed_native_clipboard")
                print(json.dumps({"status": "starting", "local_model": settings.model_name,
                    "components": components,
                    "cloud_enabled": settings.cloud_model_enabled if injected is None else False,
                    "model_autorestart": settings.model_autorestart_enabled if injected is None else False,
                    "automatic_actions": False,
                    "automatic_goal_dispatch": not manual_actions_only,
                    "dispatch_scope": ("manual_actions_only" if manual_actions_only
                                       else "all_goals"),
                    "native_clipboard_enabled": native_clipboard_requested,
                    "observation_enabled": not observation_disabled,
                    "autonomous_readonly_goals": settings.autonomous_readonly_goals_enabled if injected is None else False,
                    "note": "Use autonomy-pause/resume/stop from another terminal."},
                    ensure_ascii=False, indent=2))
                if args.command == "assistant-run":
                    from .dashboard import create_dashboard_handle

                    def run_integrated_autonomy(stop_event):
                        nonlocal service
                        with SQLiteStore(settings.database_path) as lifecycle_store:
                            service = build_service(lifecycle_store)
                            return service.run(stop_event=stop_event)

                    def readiness_probe() -> bool:
                        if service is None:
                            return False
                        with SQLiteStore(settings.database_path) as probe_store:
                            run = probe_store.get_state(PersistentAutonomyService.RUN_KEY)
                            lease = probe_store.get_state(PersistentAutonomyService.LEASE_KEY)
                            control = probe_store.get_state(PersistentAutonomyService.CONTROL_KEY)
                            if not run or not lease or not control:
                                return False
                            run_value, lease_value, control_value = run[0], lease[0], control[0]
                            return bool(
                                run_value.get("run_id") == service.run_id
                                and run_value.get("status") in {"running", "paused"}
                                and run_value.get("owner")
                                and lease_value.get("run_id") == service.run_id
                                and lease_value.get("owner") == run_value.get("owner")
                                and float(lease_value.get("expires_at", 0)) > datetime.now(timezone.utc).timestamp()
                                and control_value.get("command") in {"run", "pause"})

                    app = AssistantApplication(
                        autonomy_runner=run_integrated_autonomy,
                        readiness_probe=readiness_probe,
                        dashboard_factory=lambda: create_dashboard_handle(settings, port=args.port),
                        clipboard_bridge=clipboard_bridge)
                    result = app.run()
                    print(json.dumps({"status": result.status, "reason": result.reason},
                                     ensure_ascii=False))
                    return 0 if result.status in {"stopped", "paused"} else 1
                service = build_service(store)
                try:
                    result = service.run()
                except KeyboardInterrupt:
                    print(json.dumps({"status": "paused", "reason": "keyboard_interrupt"},
                                     ensure_ascii=False))
                    return 130
                print(json.dumps(result, ensure_ascii=False, indent=2))
                return 1 if result["status"] == "faulted" else 0
            if args.command == "skill-propose":
                try:
                    applicability = json.loads(args.applicability_json)
                except json.JSONDecodeError as exc:
                    raise ValueError("--applicability-json must be valid JSON") from exc
                result = skills.propose(args.skill_id, args.name, args.description,
                    applicability=applicability, evidence_event_ids=args.evidence_event,
                    failure_modes=args.failure_mode, procedure=args.step)
                print(json.dumps(asdict(result), ensure_ascii=False, indent=2))
                return 0
            if args.command == "skill-evaluate":
                cases_data = json.loads(Path(args.cases).read_text(encoding="utf-8"))
                cases = [SkillTask(item["task_id"], item["input_data"], item["expected_status"],
                                   item["expected_side_effects"]) for item in cases_data["tasks"]]
                evaluation = skills.evaluate(args.skill_id, cases, evaluate_safe_value_skill,
                                             minimum_score=args.minimum_score)
                print(json.dumps(evaluation, ensure_ascii=False, indent=2))
                return 0 if evaluation["eligible_for_review"] else 1
            if args.command == "skill-approve":
                print(json.dumps(asdict(skills.approve(args.skill_id, reviewer=args.reviewer)),
                                 ensure_ascii=False, indent=2))
                return 0
            if args.command == "skill-reject":
                print(json.dumps(asdict(skills.reject(args.skill_id, reviewer=args.reviewer, reason=args.reason)),
                                 ensure_ascii=False, indent=2))
                return 0
            if args.command == "skill-rollback":
                print(json.dumps(asdict(skills.rollback(args.skill_id, args.version,
                    reviewer=args.reviewer, reason=args.reason)), ensure_ascii=False, indent=2))
                return 0
            if args.command == "skill-list":
                active = {(skill.skill_id, skill.version) for skill in skills.active()}
                print(json.dumps([{"skill": asdict(skill), "active": (skill.skill_id, skill.version) in active}
                                  for skill in skills.list()], ensure_ascii=False, indent=2))
                return 0
            if args.command == "memory-add":
                memory = memories.add(MemoryCategory(args.category), args.content,
                                      source_event_id=args.source_event, claim_key=args.claim_key,
                                      confidence=args.confidence)
                print(json.dumps(memory.__dict__, ensure_ascii=False, indent=2, default=str))
                return 0
            if args.command == "memory-search":
                hits = memories.retrieve(args.query, categories=tuple(MemoryCategory(x) for x in args.category),
                                         limit=args.limit, max_chars=args.max_chars)
                print(json.dumps([{"memory_id": hit.memory.memory_id, "category": hit.memory.category.value,
                    "content": hit.memory.content, "confidence": hit.memory.confidence, "score": hit.score,
                    "source_event_id": hit.source_event.event_id, "source_event_type": hit.source_event.event_type,
                    "source_event_payload": hit.source_event.payload} for hit in hits], ensure_ascii=False, indent=2))
                return 0
            if args.command == "goal-create":
                deadline = (datetime.now(timezone.utc) + timedelta(seconds=args.deadline_seconds)
                            if args.deadline_seconds is not None else None)
                goal = GoalManager(store).create(args.goal_id, args.title, kind=GoalKind(args.kind),
                    priority=args.priority, max_cycles=args.max_cycles,
                    max_tool_calls=args.max_tool_calls, deadline_at=deadline)
                print(json.dumps(asdict(goal), ensure_ascii=False, indent=2, default=str))
                return 0
            if args.command == "goal-list":
                print(json.dumps([asdict(goal) for goal in GoalManager(store).list()],
                                 ensure_ascii=False, indent=2, default=str))
                return 0
            if args.command in {"goal-pause", "goal-cancel", "goal-wake"}:
                goals = GoalManager(store)
                if args.command == "goal-pause":
                    result = goals.transition(args.goal_id, GoalStatus.PAUSED, command_id=f"cli-pause-{goals.get(args.goal_id).version}")
                elif args.command == "goal-cancel":
                    result = goals.transition(args.goal_id, GoalStatus.CANCELLED, command_id=f"cli-cancel-{goals.get(args.goal_id).version}")
                else:
                    result = goals.wake(args.goal_id, command_id=f"cli-wake-{goals.get(args.goal_id).version}", force=args.force)
                print(json.dumps(asdict(result), ensure_ascii=False, indent=2, default=str))
                return 0
            if args.command in {"agent-run", "agent-action-review"}:
                goals = GoalManager(store)
                if args.command == "agent-action-review":
                    if not args.confirm_inspected:
                        print("Refusing action recovery without --confirm-inspected.", file=sys.stderr)
                        return 2
                    runtime = AgentRuntime(store, goals,
                        NoteTaskObserver(store, Path(settings.database_path).parent / "notes",
                                         WindowsRuntimeObserver(store)), None,
                        (WindowsSetValueTool(store),
                         WorkspaceCreateNoteTool(store, Path(settings.database_path).parent / "notes")), memory_store=memories)
                    runtime.review_action(args.goal_id, args.action_id, outcome=args.outcome, confirmed_inspection=True)
                    print(json.dumps({"goal_id": args.goal_id, "action_id": args.action_id,
                                      "outcome": args.outcome, "automatic_retry": False}, ensure_ascii=False, indent=2))
                    return 0
                if not settings.model_url or not settings.model_name:
                    print("Configure AUTONOMOUS_AI_MODEL_URL and AUTONOMOUS_AI_MODEL_NAME first.", file=sys.stderr)
                    return 2
                model = _local_model(settings, store)
                desktop_observer, desktop_tool = _runtime_desktop_components(settings, store)
                runtime = AgentRuntime(store, goals,
                    NoteTaskObserver(store, Path(settings.database_path).parent / "notes",
                                     desktop_observer),
                    ModelRuntimePlanner(model, timeout_seconds=settings.model_timeout, skill_store=skills),
                    (desktop_tool,
                     WorkspaceCreateNoteTool(store, Path(settings.database_path).parent / "notes")), memory_store=memories,
                    max_model_errors=settings.max_retries)
                def approve(action_id: str, tool: object, arguments: dict[str, object]) -> bool:
                    print("\nProposed action (not yet executed):")
                    print(json.dumps({"action_id": action_id, "tool": tool.name, "arguments": arguments},
                                     ensure_ascii=False, indent=2))
                    try:
                        return input("Inspect this exact operation. Execute it once? [y/N] ").strip().lower() == "y"
                    except EOFError:
                        return False
                try:
                    result = runtime.run(args.goal_id, approve_action=approve,
                        wait_for_wake=args.wait, max_runtime_seconds=args.runtime_limit)
                except KeyboardInterrupt:
                    current = goals.get(args.goal_id)
                    if current.status in {GoalStatus.IN_PROGRESS, GoalStatus.WAITING, GoalStatus.AWAITING_CONFIRMATION}:
                        goals.transition(args.goal_id, GoalStatus.CANCELLED,
                                         command_id=f"cli-interrupt-{current.version}")
                    print(json.dumps({"goal_id": args.goal_id, "status": "cancelled", "reason": "keyboard_interrupt"}))
                    return 130
                print(json.dumps(asdict(result), ensure_ascii=False, indent=2, default=str))
                return 1 if result.status == GoalStatus.FAILED.value else 0
            if args.command == "scheduler-run":
                if not settings.model_url or not settings.model_name:
                    print("Configure AUTONOMOUS_AI_MODEL_URL and AUTONOMOUS_AI_MODEL_NAME first.", file=sys.stderr)
                    return 2
                if args.dispatch_runtime_limit <= 0:
                    print("--dispatch-runtime-limit must be positive.", file=sys.stderr)
                    return 2
                goals = GoalManager(store)
                model = _local_model(settings, store)
                if args.cognitive_only:
                    observer = DurableGoalMetadataObserver()
                    runtime_tools = ()
                else:
                    desktop_observer, desktop_tool = _runtime_desktop_components(settings, store)
                    observer = NoteTaskObserver(store,
                        Path(settings.database_path).parent / "notes", desktop_observer)
                    runtime_tools = (desktop_tool,
                        WorkspaceCreateNoteTool(store,
                                                Path(settings.database_path).parent / "notes"))
                runtime = AgentRuntime(store, goals, observer,
                    ModelRuntimePlanner(model, timeout_seconds=settings.model_timeout,
                                        skill_store=skills,
                                        allow_actions=not args.cognitive_only),
                    runtime_tools, memory_store=memories,
                    max_model_errors=settings.max_retries)

                def run_scheduled_goal(goal_id: str, *, cancel_check):
                    return runtime.run(goal_id, approve_action=None, wait_for_wake=False,
                        max_runtime_seconds=args.dispatch_runtime_limit,
                        cancel_check=cancel_check, max_cycles_per_run=1,
                        resume_suspended=False)

                reflection = None
                if settings.reflection_enabled and not args.cognitive_only:
                    reflection = PersistentReflectionEngine(store,
                        LocalReflectionPlanner(model, timeout_seconds=settings.model_timeout),
                        min_events=settings.reflection_min_events,
                        auto_admit_read_only_goals=settings.autonomous_readonly_goals_enabled,
                        max_auto_goals_per_day=settings.autonomous_readonly_goals_daily_limit)
                scheduler = None

                def idle_reflection() -> bool:
                    assert reflection is not None
                    return reflection.run_once(cancel_check=lambda:
                        scheduler is not None and scheduler._should_stop_dispatch())

                scheduler = PersistentGoalScheduler(store, goals, run_scheduled_goal,
                    poll_interval=args.poll_interval,
                    lease_seconds=max(600.0, args.dispatch_runtime_limit + 60.0),
                    idle_hook=idle_reflection if reflection is not None else None,
                    zero_tool_only=args.cognitive_only)
                print(json.dumps({"status": "starting", "local_model": settings.model_name,
                    "dispatch_policy": "one_cycle_then_reprioritize",
                    "dispatch_scope": ("zero_tool_only" if args.cognitive_only else "all_goals"),
                    "observation_scope": ("durable_goal_metadata_only" if args.cognitive_only
                                          else "goal_kind_dependent"),
                    "actions": ("disabled" if args.cognitive_only else "manual_approval_required"),
                    "auto_resumes_suspended_goals": False,
                    "background_reflection": reflection is not None,
                    "autonomous_readonly_goals": (settings.autonomous_readonly_goals_enabled
                                                   if reflection is not None else False),
                    "autonomous_goal_daily_limit": settings.autonomous_readonly_goals_daily_limit,
                    "note": "Use scheduler-pause/resume/stop from another terminal."},
                    ensure_ascii=False, indent=2))
                try:
                    result = scheduler.run(wait=not args.exit_when_idle,
                                           max_dispatches=args.max_dispatches)
                except KeyboardInterrupt:
                    request_scheduler_control(store, "pause")
                    print(json.dumps({"status": "paused", "reason": "keyboard_interrupt"},
                                     ensure_ascii=False))
                    return 130
                print(json.dumps(result, ensure_ascii=False, indent=2))
                return 0
            if args.command == "reflection-run":
                if not settings.model_url or not settings.model_name:
                    print("Configure AUTONOMOUS_AI_MODEL_URL and AUTONOMOUS_AI_MODEL_NAME first.", file=sys.stderr)
                    return 2
                model = _local_model(settings, store)
                reflection = PersistentReflectionEngine(store,
                    LocalReflectionPlanner(model, timeout_seconds=settings.model_timeout),
                    min_events=settings.reflection_min_events,
                    auto_admit_read_only_goals=settings.autonomous_readonly_goals_enabled,
                    max_auto_goals_per_day=settings.autonomous_readonly_goals_daily_limit)
                completed = reflection.run_once()
                print(json.dumps({"completed": completed,
                    "status": reflection_status(store)}, ensure_ascii=False, indent=2))
                return 0
            if args.command in {"observe-foreground", "observe-and-reason"}:
                if not args.confirm_readonly:
                    print("Refusing capture without --confirm-readonly.", file=sys.stderr)
                    return 2
                explicit_observer = (CuaDriverObserver(settings.cua_driver_executable,
                    socket=settings.cua_driver_action_socket, expose_action_targets=True)
                    if args.command == "observe-foreground"
                    and settings.cua_driver_set_value_enabled else WindowsUIAObserver())
                observation = explicit_observer.observe_foreground(
                    max_elements=args.max_elements, max_chars=args.max_chars)
                event = record_observation(store, observation)
                output = {"event_id": event.event_id, "captured_at": observation.captured_at,
                    "process_id": observation.process_id, "window_fingerprint": observation.window_fingerprint,
                    "element_count": observation.element_count, "text_chars": len(observation.text),
                    "text_sha256": event.payload["text_sha256"], "truncated": observation.truncated}
                if args.command == "observe-foreground":
                    output["text"] = observation.text
                    output["controls"] = [control.__dict__ for control in observation.controls]
                else:
                    if not settings.model_url or not settings.model_name:
                        print("Configure AUTONOMOUS_AI_MODEL_URL and AUTONOMOUS_AI_MODEL_NAME first.", file=sys.stderr)
                        return 2
                    model = _local_model(settings, store)
                    loop = ReadOnlyCognitionLoop(store, PlanProposer(model), max_retries=settings.max_retries,
                        persist_observation_text=False, persist_proposal_content=False)
                    result = loop.start(args.session, args.goal,
                        TextObservation(f"windows_uia:{observation.window_fingerprint}", observation.text),
                        max_turns=args.max_turns)
                    output["session"] = {"session_id": result.session_id, "status": result.status,
                        "completed_turns": result.completed_turns, "proposals": result.proposals}
                print(json.dumps(output, ensure_ascii=False, indent=2))
                return 0
            if args.command == "desktop-actions":
                unresolved = [{"action_id": state["action_id"], "status": state["status"],
                    "operation": state["operation"], "window_fingerprint": state["window_fingerprint"]}
                    for _key, state, _version in store.list_states(prefix="desktop_action:")
                    if state.get("status") in {"prepared", "uncertain"}]
                print(json.dumps(unresolved, ensure_ascii=False, indent=2))
                return 0
            if args.command == "desktop-action-review":
                if not args.confirm_inspected:
                    print("Refusing to resolve an uncertain action without --confirm-inspected.", file=sys.stderr)
                    return 2
                record_action_review(store, args.action_id, applied=args.outcome == "applied")
                print(json.dumps({"action_id": args.action_id, "status": f"reviewed_{args.outcome}",
                                  "automatic_retry": False}, ensure_ascii=False, indent=2))
                return 0
            if args.command == "desktop-set-value":
                if not args.confirm_action:
                    print("Refusing desktop write without --confirm-action.", file=sys.stderr)
                    return 2
                pending = [(key, value) for key, value, _version in store.list_states(prefix="desktop_action:")
                           if value.get("status") in {"prepared", "uncertain"}]
                if pending:
                    print("A previous desktop action has an uncertain outcome. Inspect the UI before starting another action.", file=sys.stderr)
                    return 2
                request = SetValueRequest(args.window_fingerprint, args.automation_id, args.name, args.value)
                request.validate()
                action_id = str(uuid4())
                record_action_prepared(store, action_id, request)
                try:
                    adapter = (_runtime_desktop_components(settings, store)[1].adapter
                               if settings.cua_driver_set_value_enabled
                               else WindowsUIAAdapter())
                    result = adapter.set_value(request, confirmed=True, action_id=action_id)
                except ObservationError as exc:
                    record_action_uncertain(store, action_id, "adapter_failed_or_timed_out")
                    print(f"Action stopped without retry; inspect the target before continuing: {exc}", file=sys.stderr)
                    return 1
                record_action_result(store, action_id, result)
                print(json.dumps({"action_id": result.action_id, "status": "verified",
                    "verified": result.verified, "value_chars": result.value_chars,
                    "value_sha256": result.value_sha256, "captured_at": result.captured_at,
                    "value_persisted": False}, ensure_ascii=False, indent=2))
                return 0
            if not settings.model_url or not settings.model_name:
                print("Configure AUTONOMOUS_AI_MODEL_URL and AUTONOMOUS_AI_MODEL_NAME first.", file=sys.stderr)
                return 2
            model = _local_model(settings, store)
            loop = ReadOnlyCognitionLoop(store, PlanProposer(model), max_retries=settings.max_retries,
                                         persist_observation_text=settings.persist_observation_text)
            if args.command == "start":
                result = loop.start(args.session, args.goal, TextObservation(args.source, args.observation),
                                    max_turns=args.max_turns)
            elif args.command == "resume":
                observation = None
                if args.observation is not None:
                    observation = TextObservation(args.source or "user_text", args.observation)
                result = loop.resume(args.session, observation=observation)
            elif args.command == "status":
                data = store.get_state(f"cognition:{args.session}")
                if not data:
                    raise KeyError(args.session)
                result = loop._result(data[0])
            elif args.command == "pause":
                result = loop.pause(args.session)
            else:
                result = loop.cancel(args.session)
            _print_result(result)
            return 0
    except sqlite3.Error as exc:
        print(f"Database error ({type(exc).__name__}); inspect the goal/action state before retrying.", file=sys.stderr)
        return 1
    except (KeyError, ValueError, RuntimeError, ObservationError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
