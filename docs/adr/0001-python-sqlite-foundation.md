# ADR 0001: Python and SQLite foundation

- **Status:** Accepted
- **Date:** 2026-10-28

## Context

The first milestone must prove continuity across process restarts, retain traceable experience, and leave model/tool providers replaceable. It must be easy to run locally on Windows and should avoid premature infrastructure.

## Decision

Use Python 3.11+ and the standard-library `sqlite3` module. Store an append-only ordered event log and versioned JSON state snapshots. A state update and its causal event are written in the same transaction. Keep model and tool boundaries as small protocols; do not add a model or computer-control implementation in this milestone. Future tool execution must have a policy gate and interruption path.

## Alternatives and reuse

- **Letta:** useful reference for persistent agent state and identity; broader runtime than the initial acceptance path.
- **Mem0:** useful reference for separating memory extraction from retrieval; not needed until evidence records and retrieval requirements are established.
- **Graphiti / Cognee:** useful references for temporal or graph memory pipelines; defer until structured memories and conflict cases justify them.
- **LangGraph SQLite checkpoints:** useful if a graph-based runtime is later selected; adopting it now would couple the first persistence contract to a broader orchestration framework.

The conversation's earlier GitHub review supplied these candidates. A fresh public-source check on 2026-10-28 confirmed the project documentation still describes the cited persistence, memory, and checkpoint patterns. No dependency is adopted in this milestone.

## Consequences

The store is intentionally simple and queryable. JSON payloads preserve flexible event data, while SQLite provides local transactions. By the v0.1 freeze, schema migration through version 2, online backup/restore, and bounded keyword memory retrieval have been implemented and tested in later milestones. Automated backup scheduling, semantic/vector retrieval, schema downgrade, and application-level concurrent multi-process coordination remain out of scope. The initial decision not to adopt a framework remains unchanged; P1's comparative source audit is still deferred.
