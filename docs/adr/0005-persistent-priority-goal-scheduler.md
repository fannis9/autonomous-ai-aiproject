# ADR 0005: Persistent Priority Goal Scheduler

- Status: Accepted; bounded scheduler implementation and isolated tests complete.
- Date: 2026-10-29

## Context

The existing `AgentRuntime` can finish a caller-selected goal, and the supervisor can propose reviewable exploration goals, but no durable component chooses among approved goals after a restart. Turning `agent-run` into one endless loop would mix lifecycle control, priority selection, cognition, and tool permission. It would also risk silently resuming paused, failed, or approval-gated work.

Recent upstream review reinforced four useful patterns: LangGraph persists state before a human interrupt; OpenHands separates its controller, event log, state, and runtime; Browser Use exposes an external stop callback; and AutoGen makes pause/resume behavior the responsibility of the runtime component that owns state. These patterns fit the existing Python + SQLite design and do not justify adopting a second agent framework.

## Decision

Add `PersistentGoalScheduler` above the bounded runtime:

1. It acquires a renewable SQLite lease, persists run/control/checkpoint state, and supports cross-process pause, resume, stop, and status commands.
2. It selects only `pending`, `in_progress`, or due `waiting` goals, in existing priority order. It never automatically resumes `paused`, `failed`, or `awaiting_confirmation` goals.
3. Each dispatch runs at most one cognition cycle and returns to the priority queue. This allows a newly created commitment to pre-empt lower-priority exploration between cycles.
4. Scheduler dispatch never supplies tool approval. A proposed desktop action moves the goal to `awaiting_confirmation` and stops there.
5. The runtime accepts an external stop callback and checks it before observation, planning checkpoints, confirmation, and tool execution. A failing control callback fails closed.
6. Every `AgentRuntime.run` also acquires a renewable per-goal SQLite lease. This closes the race between a scheduled dispatch and a simultaneous manual `agent-run`, not only the race between two schedulers.
7. The scheduler stores only goal IDs, counters, status, and termination metadata; observation and plan bodies retain their existing privacy rules.

## Consequences

- Approved monitor candidates can now enter the same persistent queue as user tasks without bypassing permissions.
- A scheduler restart continues durable `in_progress` work, while explicit suspension remains sticky.
- The design remains single-machine and SQLite-backed. It is not a distributed task queue and does not provide concurrent execution.
- A synchronous model call cannot be pre-empted inside the HTTP library; the external stop is enforced immediately before and after it, and the configured model timeout remains the upper bound.
- Windows service/logon installation and unattended real-desktop acceptance remain separate deployment work.

## Upstream references

- [LangGraph human-in-the-loop persistence](https://github.com/langchain-ai/docs/blob/main/src/oss/langchain/human-in-the-loop.mdx)
- [OpenHands persisted conversation state and event log](https://github.com/OpenHands/software-agent-sdk/blob/main/openhands-sdk/openhands/sdk/conversation/state.py)
- [Browser Use external stop callback and injected state](https://github.com/browser-use/browser-use/blob/main/browser_use/agent/service.py)
- [AutoGen pause/resume and save/load lifecycle](https://github.com/microsoft/autogen/blob/main/python/packages/autogen-agentchat/src/autogen_agentchat/teams/_group_chat/_base_group_chat.py)
