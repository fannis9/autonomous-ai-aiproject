# Autonomous AI foundation

An intentionally small Python + SQLite foundation for a persistent, auditable autonomous AI system. The current local MVP includes evidence-linked memory, a bounded read-only cognition loop, and a narrowly permissioned Windows UI Automation adapter.

## Scope and milestones

**Current status (2026-10-28):** v0.1.0 is frozen at P9; P0–P6 and the P8 evaluation baseline are implemented. The project includes SQLite event/state persistence, evidence-linked six-category memory, bounded retrieval, prioritized durable goals, a checkpointed observe/reason/plan/act/verify loop, local Qwen planning, and a permission-gated Windows UI Automation adapter. Sixty-four standard-library tests pass. The deterministic P8 replay suite has eight tasks and gates for retrieval/provenance, task success, duplicate actions, recovery, and latency. Real Qwen planning, real Windows UIA text-field write/read-back, and a combined P6 runtime action path through UIA have been exercised. P1 component research and P7 controlled skill learning are deferred. P6 only registers the bounded `desktop_set_value` tool; it does not enable clicking, form submission, keyboard/clipboard input, file/network tools, cloud routing, vector/graph retrieval, or agent self-modification. The design archive and phased roadmap are under [`docs/project/`](docs/project/README.md).

Out of scope: unbounded autonomous planning, vector databases, complex multi-agent orchestration, automatic changes to core principles, and learned memories without evidence.

## Requirements

- Python 3.11 or newer; runtime and tests use only the standard library.
- SQLite is included with Python. No external service or model is required.

## Run

From this directory:

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m unittest discover -s tests -v
python -m autonomous_ai evaluate --report work/p8-evaluation-latest.json
python -m autonomous_ai demo
```

Set `AUTONOMOUS_AI_DB` to choose another database path. Configure `AUTONOMOUS_AI_MODEL_URL` (for example, `http://127.0.0.1:8080/v1`) and `AUTONOMOUS_AI_MODEL_NAME`; `AUTONOMOUS_AI_MODEL_API_KEY` is optional. `AUTONOMOUS_AI_MODEL_TIMEOUT` defaults to 60 seconds, `AUTONOMOUS_AI_MAX_RETRIES` to 2, and `AUTONOMOUS_AI_PERSIST_OBSERVATIONS` to false. The CLI:

```powershell
python -m autonomous_ai start --session daily-1 --goal "Summarize these notes" --source user_text --observation "Paste text here" --max-turns 1
python -m autonomous_ai status --session daily-1
python -m autonomous_ai resume --session daily-1 --source user_text --observation "Paste the exact same text here"
python -m autonomous_ai pause --session daily-1
python -m autonomous_ai cancel --session daily-1
python -m autonomous_ai memory-add --category semantic --content "The user prefers local Qwen" --source-event <existing-event-id> --claim-key model.preference --confidence 0.95
python -m autonomous_ai memory-search "local Qwen" --category semantic --limit 5 --max-chars 1800
python -m autonomous_ai observe-foreground --confirm-readonly
python -m autonomous_ai goal-create --goal-id daily-summary --title "Summarize the foreground window" --kind user_task --max-cycles 4 --max-tool-calls 1
python -m autonomous_ai goal-list
python -m autonomous_ai agent-run --goal-id daily-summary
```

In privacy mode, the database stores observation source, length, and SHA-256, not the observation body. Resume requires the original text and verifies its hash before any state changes. Proposals remain untrusted; model-generated proposals are never automatically dispatched to tools.

### Restricted Windows UI Automation

`observe-foreground --confirm-readonly` reads a bounded accessibility tree from the current foreground window. It returns a window fingerprint and control descriptors; password controls are masked. Text is printed for the caller/model but only hashes and metadata are stored.

The only desktop write operation is an exact, one-shot `ValuePattern.SetValue` on a uniquely matched, enabled, non-password `Edit` control. It never clicks, submits a form, sends keystrokes, or touches another window. Example (use the fingerprint and target control returned by the preceding observation):

```powershell
python -m autonomous_ai desktop-set-value --confirm-action --window-fingerprint <fingerprint> --automation-id <id> --name <exact-name> --value "test text"
python -m autonomous_ai desktop-actions
```

Every write requires `--confirm-action`. The helper rechecks the foreground-window fingerprint and exact selector, writes once, then reads the value back and compares it. The event log stores the selector ID, value length/hash, status, and verification evidence, never the value itself. A timeout or error is recorded as uncertain, is never automatically retried, and blocks later desktop writes until the caller has inspected the UI and records a manual review:

```powershell
python -m autonomous_ai desktop-action-review --action-id <id> --outcome not-applied --confirm-inspected
```

Treat command-line arguments as visible to local process inspection and shell history; do not pass sensitive text through `--value`. This adapter is Windows-only and real acceptance covers a controlled WPF test window, not every third-party application's accessibility provider.

Memory categories are `working`, `episodic`, `semantic`, `procedural`, `prospective`, and `self_state`. Every memory requires an existing source event. Reusing a claim key with different content marks claims contested; resolution keeps one active and versions the superseded records. Retrieval defaults to active, currently valid memories and is bounded by both result count and character budget. Each cognition proposal records the exact memory IDs supplied to its prompt.

## Data model

- **Events** are append-only, ordered records with unique IDs, UTC timestamps, type, JSON payload, and optional correlation ID.
- **State** is a versioned JSON snapshot keyed by name. State updates and their corresponding event append commit in one SQLite transaction.
- **Goals** are versioned durable state plus lifecycle events. Legal transitions are explicit; steps are persisted so resume can skip completed work.
- **Desktop actions** persist `prepared` state before execution; success requires a direct UIA value read-back match. Failures become `uncertain`, block subsequent desktop writes, and require manual review. The action value is not persisted.
- Event records provide provenance. State is a convenient current view, not a replacement for the event history.

The database enables foreign keys, WAL journaling, and a busy timeout. SQLite serializes writers; this implementation is aimed at one local process and does not promise application-level multi-process coordination. Versioned schema migration through schema v2 and SQLite online backup/restore are implemented and tested. Automated backup scheduling, restore drills for arbitrary external databases, and schema downgrade/rollback are not provided.

## Architecture

```mermaid
flowchart LR
    User[User input] --> Loop[Bounded runtime]
    Loop --> ModelPort[Model interface]
    ModelPort --> Local[Local model adapter]
    ModelPort --> Cloud[Optional cloud adapter]
    Loop --> Policy[Permission and interrupt gate]
    Policy --> ToolPort[Tool interface]
    ToolPort --> Adapters[Windows UIA adapter: observe / confirmed set-value]
    Loop --> Store[Persistence interface]
    Store --> Events[(Append-only SQLite events)]
    Store --> Snapshot[(Versioned state snapshot)]
    Events --> Retrieval[Bounded evidence-linked memory retrieval]
    Snapshot --> Retrieval
```

`AgentRuntime` owns the cycle, persistence, budgets, and stop checks. Model proposals do not dispatch themselves: the runtime validates the tool name and arguments against its allowlist, persists the prepared action, and requests fresh per-action confirmation before execution. Each desktop write is anchored to the latest observed foreground-window fingerprint. The model is not the authority for durable identity, goals, or permissions.

### Bounded goals and runtime

Goals persist one of four caller-selected kinds: `user_task`, `commitment`, `system_maintenance`, or `exploration`. Their default priorities are 80, 100, 50, and 20 respectively; callers can override priority from 0–100. Each goal persists a cycle budget, tool-call budget, usage counters, and optional UTC deadline. Terminal states are completed, cancelled, failed, and budget exhausted.

```powershell
python -m autonomous_ai goal-create --goal-id weekly --title "Review the current dashboard" --kind commitment --max-cycles 5 --max-tool-calls 1 --deadline-seconds 600
python -m autonomous_ai agent-run --goal-id weekly --runtime-limit 300
python -m autonomous_ai goal-pause --goal-id weekly
python -m autonomous_ai goal-wake --goal-id weekly --force
python -m autonomous_ai goal-cancel --goal-id weekly
```

Each cycle captures the current foreground UI, retrieves bounded evidence-linked memories, asks the configured model for one strict structured choice (finish, wait, or one registered action), validates it, then records the decision. A proposed action is shown in the terminal and requires a one-time `y` before running. The only registered desktop action is the constrained P5 edit-field operation. Its independent UIA read-back verifier must pass before the cycle is recorded as verified. Unknown tools, invalid arguments, or failed verification stop the goal; tool calls are never automatically retried.

`--wait` keeps `agent-run` alive through scheduled waits and polls the durable goal state so another CLI process can pause, wake, or cancel it. Without `--wait`, the command returns with status `waiting`; use `goal-wake` and run it again. Model failures are retried within the configured limit and cycle budget. Tool uncertainty blocks replay until recovery evidence or a confirmed manual inspection is recorded. SQLite write failures propagate and fail closed; a tool is never started until its prepared event and state have committed.

If recovery reports a manual action review, inspect the current app state first, then record what you found:

```powershell
python -m autonomous_ai agent-action-review --goal-id weekly --action-id <action-id> --outcome not-applied --confirm-inspected
python -m autonomous_ai agent-run --goal-id weekly
```

Pause/cancel takes effect at cycle boundaries and during interrupt-aware UI Automation subprocesses. A synchronous model request may take up to `AUTONOMOUS_AI_MODEL_TIMEOUT` seconds to return before the runtime observes an external stop.

## Layout

```text
autonomous-ai/
  autonomous_ai/       # contracts, SQLite store, runnable demo
  docs/adr/            # architecture decision records
  tests/               # standard-library tests
  README.md
  pyproject.toml
```

## Verify

Run `python -m unittest discover -s tests -v` and `python -m autonomous_ai evaluate --report work/p8-evaluation-latest.json`. The 64 tests cover event/state idempotency, schema adoption, backup restore, goal types/priorities/budgets/transitions, runtime approval/wait/wake/pause/cancel/recovery/failure handling, desktop adapter permissions/timeouts/evidence/privacy, bounded memory retrieval, evidence references, conflict/history handling, model validation, and the P8 replay contract. The replay corpus covers eight persistence, recovery, cancellation, permission, adapter, and retrieval scenarios; thresholds and limits are documented in [`P8_EVALUATION.md`](docs/project/P8_EVALUATION.md). Model cost is unknown until adapters expose usage and pricing. Real Qwen memory retrieval and structured P6 planning plus a controlled Windows UIA write/read-back acceptance were also run.

## Reuse review

The prior project research names Letta, Mem0, Graphiti, Cognee, and LangGraph as references. Current public project documentation confirms useful patterns: Letta models a persistent stateful agent; Mem0 separates memory extraction and retrieval; LangGraph offers SQLite checkpointing. This starter uses none as a dependency: they solve broader problems than the initial event/state acceptance path. Revisit them after the local storage contract and recovery tests are proven. See [ADR 0001](docs/adr/0001-python-sqlite-foundation.md).

## Next steps

1. Complete P1's source and reuse audit; it remains deferred and no third-party framework is a runtime dependency.
2. Keep P7 skill learning deferred until isolated evaluations and rollback controls are designed.
3. Add computer operations only with a separate narrow schema, permission gate, timeout/cancellation path, audit evidence, and independent verifier.
