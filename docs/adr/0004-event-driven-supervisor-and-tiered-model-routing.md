# ADR 0004: Event-Driven Supervisor and Tiered Model Routing

- Status: Accepted; an event-monitoring prototype is implemented, operational acceptance remains incomplete.
- Date: 2026-10-28

## Context

The frozen MVP is a bounded, caller-started runtime. The requested next stage needs a long-lived process, durable progress across restart, event-triggered observation/reasoning, local Qwen as the default monitor, and cloud escalation for complex work. A fixed “call the model every few seconds” loop would spend inference budget on unchanged screens and can grow unbounded logs. Sending every desktop observation to a cloud model would expose more data than necessary and could incur unpredictable cost.

## Decision

Add a single-instance, event-driven supervisor as a distinct lifecycle above the existing bounded `AgentRuntime`:

1. A sensor process polls the current UIA state initially; it normalizes and hashes observations, debounces transient changes, and journals only change metadata by default.
2. A durable SQLite event cursor and versioned checkpoint support restart recovery. A lease prevents duplicate monitor processes. If the screen has changed while the process was down, recovery re-observes the current screen rather than replaying stale raw text.
3. The local model is the default event interpreter and complexity classifier. Unchanged input does not invoke a model. Complex tasks can route to a separately configured cloud model only when cloud routing, data policy, and token/request budgets allow it.
4. Cloud prompts contain a minimized task bundle, not the complete screen/history. Sensitive or unredactable content stays local until the user authorizes that specific transfer. Cloud output cannot grant tool permission or change runtime policy.
5. High-confidence ordinary-sensitivity goal proposals are persisted as reviewable candidates. Approval creates a low-priority, budgeted exploration goal; any action still delegates to the existing bounded runtime, tool allowlist, per-action confirmation, and independent verifier.
6. Start as a foreground process with explicit pause/resume/stop controls. Add Windows service/scheduled-task installation only after restart and lease recovery are proven.

## Consequences

- Preserves the Python + SQLite foundation and avoids a message broker or vector database at this stage.
- Adds event queue/cursor semantics, a single-process lease, a periodic sensor loop, and distinct local/cloud usage accounting.
- “Continuous monitoring” is continuous sensor observation with model inference on meaningful events, not continuous LLM generation.
- No external cloud calls happen unless the cloud endpoint is configured and routing is explicitly enabled; local-only mode remains functional.
- This architecture provides persistent system behavior, not evidence of subjective consciousness.

## Acceptance plan

See `docs/project/CONTINUOUS_COGNITION_DESIGN.md` milestones M10–M13. M10 and M11 are prerequisites for turning on cloud escalation; M12 uses a fake cloud adapter before any live API smoke test.
