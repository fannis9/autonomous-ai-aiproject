# ADR 0003: Bounded goal runtime

- **Status:** Accepted for P6
- **Date:** 2026-10-28

## Context

The prior cognition loop produced one text proposal per turn and did not coordinate observing, tool execution, verification, or goal scheduling. P6 needs a resumable loop while retaining the P5 rule that model output never grants permission.

## Decision

Introduce `AgentRuntime` as the owner of the observe → retrieve → structured plan → permission → action → verify → record cycle. It accepts replaceable observer, planner, and tool contracts. The planner can select only a registered tool; action arguments are validated before the runtime asks a per-action approval callback. Prepared state and its event must commit before a tool begins. The tool's verifier must return success before the runtime records a verified result.

Persist goal kind (`user_task`, `commitment`, `system_maintenance`, `exploration`), priority, cycle/tool-call budgets, usage counters, optional deadline, and lifecycle status in SQLite. Model errors have a finite retry budget. Tool errors and uncertain actions stop; restart recovery accepts a tool's verification record or requires manual review, never a blind replay. Runtime checkpoints save hashes and evidence IDs instead of raw observations, model summaries, or action arguments.

## Consequences

One cycle can be resumed or stopped at explicit state boundaries, and a process restart cannot silently replay an uncertain desktop operation. Waits are durable and can be woken by a separate CLI command. Pause/cancel is observed at cycle boundaries and by interrupt-aware Windows UIA subprocesses; a synchronous model request may take up to its configured timeout to return before the runner observes an external stop.

The initial registry contains only the P5 foreground Edit `set_value` tool. New tools must declare argument validation, a bounded execution contract, independent verification, and uncertainty recovery behavior before registration.
