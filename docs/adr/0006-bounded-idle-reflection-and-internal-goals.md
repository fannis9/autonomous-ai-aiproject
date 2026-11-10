# ADR 0006: Bounded Idle Reflection and Internal Read-Only Goals

- Status: Accepted; local-model prototype and real Qwen smoke test complete.
- Date: 2026-10-29

## Context

A persistent agent that only waits for user-created goals still behaves like a task runner. The desired system needs an idle phase that reviews experience, maintains memory, and can select useful follow-up work. Letting a model freely rewrite memory, permissions, skills, or principles would make that autonomy unauditable and could create an unbounded self-triggering loop.

Letta's current sleeptime design uses explicit event-count/compaction triggers for background reflection, while its memory guidance separates durable memory from procedural skills and harness-enforced permissions. OpenHands treats `IDLE` as a live non-terminal state rather than completion. These patterns fit the existing event log and scheduler.

## Decision

Add a separate `PersistentReflectionEngine` as the scheduler's bounded idle hook:

1. A durable event-sequence cursor accumulates privacy-filtered event metadata. Reflection runs only after a configurable number of meaningful events; scheduler/lease/reflection bookkeeping is excluded.
2. The local model receives a bounded event batch and bounded active-memory context. Raw screen observations are not read from the event log or included.
3. Every proposed memory or goal must cite event IDs from the supplied batch. Unknown evidence IDs invalidate the complete response.
4. Semantic, prospective, and self-state memory changes remain reviewable candidates. Reflection cannot create procedural memories, skills, tools, permissions, or principle changes.
5. High-confidence exploration or system-maintenance goals may be admitted automatically only with `max_tool_calls=0`, at most two cycles, and a daily creation limit. Existing goal titles are suppressed before entering the review queue.
6. Lower-confidence goal candidates and all memory candidates require explicit approval. Sensitive/credential-like output is rejected before persistence.
7. A reflection lease prevents concurrent passes. Model failures retain the pending evidence batch and use a durable retry delay. Pause/stop after inference discards the uncommitted output.

## Consequences

- The system now has an engineering form of a rest/consolidation phase and limited internal initiative.
- Automatic internal goals can observe and reason but cannot execute any tool. Broader autonomous actions remain behind the existing action confirmation and future policy review.
- Reflection outputs can still be wrong. Evidence links, strict schemas, review gates, duplicate suppression, cycle limits, and daily budgets make errors inspectable and bounded rather than proving the inference true.
- This is not subjective consciousness, unrestricted self-modification, or a replacement for long-term stability testing.

## Upstream references

- [Letta sleeptime trigger configuration](https://github.com/letta-ai/lettabot/blob/main/docs/configuration.md)
- [Letta background reflection contract](https://github.com/letta-ai/letta-code/blob/main/src/agent/subagents/builtin/reflection.md)
- [Letta context, memory, skill, and harness separation](https://github.com/letta-ai/letta-code/blob/main/src/agent/prompts/letta.md)
- [OpenHands execution status semantics](https://github.com/OpenHands/software-agent-sdk/blob/main/openhands-sdk/openhands/sdk/conversation/state.py)
