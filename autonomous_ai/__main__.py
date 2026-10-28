"""Command line entry point for the persistent local agent MVP."""

from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
import sys
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .cognition import ReadOnlyCognitionLoop, TextObservation
from .config import Settings
from .models import OpenAICompatibleModel, PlanProposer
from .memory import MemoryCategory, MemoryStore
from .desktop import (ObservationError, SetValueRequest, WindowsRuntimeObserver, WindowsSetValueTool,
                      WindowsUIAAdapter, WindowsUIAObserver,
                      record_action_prepared, record_action_result, record_action_review, record_action_uncertain,
                      record_observation)
from .store import SQLiteStore
from .goals import GoalKind, GoalManager, GoalStatus
from .runtime import AgentRuntime, ModelRuntimePlanner
from .skills import SkillStore, SkillTask, evaluate_safe_value_skill, ALLOWED_PROCEDURE_STEPS
from uuid import uuid4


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
    commands.add_parser("demo", help="show database path and model configuration")
    return parser


def _print_result(result: object) -> None:
    print(json.dumps({"session_id": result.session_id, "status": result.status,
        "completed_turns": result.completed_turns, "proposals": result.proposals}, ensure_ascii=False, indent=2))


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    settings = Settings.from_env()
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
    try:
        with SQLiteStore(settings.database_path) as store:
            memories = MemoryStore(store)
            skills = SkillStore(store)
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
                    runtime = AgentRuntime(store, goals, WindowsRuntimeObserver(store), None,
                        (WindowsSetValueTool(store),), memory_store=memories)
                    runtime.review_action(args.goal_id, args.action_id, outcome=args.outcome, confirmed_inspection=True)
                    print(json.dumps({"goal_id": args.goal_id, "action_id": args.action_id,
                                      "outcome": args.outcome, "automatic_retry": False}, ensure_ascii=False, indent=2))
                    return 0
                if not settings.model_url or not settings.model_name:
                    print("Configure AUTONOMOUS_AI_MODEL_URL and AUTONOMOUS_AI_MODEL_NAME first.", file=sys.stderr)
                    return 2
                model = OpenAICompatibleModel(settings.model_url, settings.model_name, api_key=settings.model_api_key,
                    chat_template_kwargs=settings.model_chat_template_kwargs)
                runtime = AgentRuntime(store, goals, WindowsRuntimeObserver(store),
                    ModelRuntimePlanner(model, timeout_seconds=settings.model_timeout, skill_store=skills),
                    (WindowsSetValueTool(store),), memory_store=memories,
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
            if args.command in {"observe-foreground", "observe-and-reason"}:
                if not args.confirm_readonly:
                    print("Refusing capture without --confirm-readonly.", file=sys.stderr)
                    return 2
                observation = WindowsUIAObserver().observe_foreground(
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
                    model = OpenAICompatibleModel(settings.model_url, settings.model_name, api_key=settings.model_api_key,
                        chat_template_kwargs=settings.model_chat_template_kwargs)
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
                    result = WindowsUIAAdapter().set_value(request, confirmed=True, action_id=action_id)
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
            model = OpenAICompatibleModel(settings.model_url, settings.model_name, api_key=settings.model_api_key,
                chat_template_kwargs=settings.model_chat_template_kwargs)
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
