# ADR 0007: Unified Foreground Lifecycle and Serialized Local-Model Calls

- Status: Accepted; deterministic tests and one live local-model recovery drill complete, long-duration soak pending.
- Date: 2026-10-29

## Context

The event supervisor, goal scheduler, and idle reflection originally had separate entry points. That separation keeps policies testable, but operating two foreground processes makes pause, stop, duplicate-process prevention, and failure reporting unnecessarily fragile. The supervisor and scheduler can also wake the same local llama.cpp model at the same time. A small local model server may serialize internally, but relying on undocumented server behavior makes latency and recovery unpredictable.

AutoGen's team lifecycle keeps pause, resume, save/load, and termination as explicit operations. OpenHands similarly distinguishes live idle state from terminal completion. Letta keeps memory maintenance in a background path while deterministic permissions remain in the harness. These boundaries support a thin lifecycle owner rather than merging all cognition into one model-driven loop.

## Decision

1. Add `PersistentAutonomyService` as a foreground lifecycle owner. It starts the existing supervisor and scheduler in separate worker threads; reflection remains the scheduler's bounded idle hook.
2. Persist `autonomy:control`, `autonomy:run`, and `autonomy:lease`. A renewable top-level lease prevents a duplicate unified lifecycle. Child services retain their own leases, controls, and checkpoints.
   Child leases include the parent lifecycle run ID. After a new top-level owner has safely replaced an expired parent lease, it may reclaim that old parent's still-unexpired child leases; leases created by standalone services remain protected until their own expiry.
3. A unified control request writes child controls before advertising the top-level command. Optimistic version conflicts receive a short bounded retry so concurrent control processes do not silently lose pause or stop.
4. If a worker returns or raises while the lifecycle is in `run`, record a fault, signal the peer to stop, join both workers, and release the top-level lease. Persist only the exception type, not arbitrary exception text.
5. Wrap each local `OpenAICompatibleModel` with `SerializedModel`. A SQLite lease keyed by endpoint and model name permits one in-flight request across monitor, scheduler, and reflection processes. The lease is released in `finally` and expires after a crashed caller.
6. Keep desktop actions outside this lifecycle's authority. Unified start does not approve a tool call, widen the allowlist, start a Windows service, or restart the model server.
7. Add a third model-health worker. It checks llama.cpp's `/health` endpoint and persists only bounded status/error codes. Restart is opt-in, requires a fixed existing `.ps1` configured outside the model, waits for consecutive failures, and enforces cooldown and daily-attempt limits. The model cannot choose the launcher path or arguments.

## Consequences

- One visible command can now start, inspect, pause, resume, and stop the continuous-cognition prototype.
- A worker fault becomes a durable, inspectable lifecycle result rather than leaving an unobserved peer running.
- Local-model calls cannot overlap, trading some throughput for predictable resource use and recovery on a single-GPU workstation.
- Worker threads use independent SQLite connections. Sharing one connection between worker threads remains unsupported.
- Windows logon installation, resource ceilings, repeated fault drills, and hour-scale soak evidence remain required before unattended deployment.

## Upstream references

- [AutoGen explicit team lifecycle](https://github.com/microsoft/autogen/blob/main/python/packages/autogen-agentchat/src/autogen_agentchat/teams/_group_chat/_base_group_chat.py)
- [OpenHands execution status semantics](https://github.com/OpenHands/software-agent-sdk/blob/main/openhands-sdk/openhands/sdk/conversation/state.py)
- [Letta memory, skills, and deterministic harness separation](https://github.com/letta-ai/letta-code/blob/main/src/agent/prompts/letta.md)
