# Autonomous AI foundation

[![License: MITNC-1.0](https://img.shields.io/badge/License-MITNC--1.0-red.svg)](LICENSE)

An intentionally small Python + SQLite foundation for a persistent, auditable autonomous AI system. The current local MVP includes evidence-linked memory, a bounded read-only cognition loop, and a narrowly permissioned Windows UI Automation adapter.

## Scope and milestones

**Current working-tree status (2026-10-30):** v0.1.0 remains frozen at P9; the separate v0.2 working tree has a reviewed baseline of 178 standard-library tests passing, Dashboard focused tests 18/18, and deterministic P8 8/8. These current results do not change the historical v0.1 freeze evidence. The local-only Dashboard is read-only for monitoring and exposes only checked goal create/pause/cancel/due-wake and checked lifecycle pause/resume/stop controls, with explicit confirmations and bounded receipt lookup.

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
python -m autonomous_ai scheduler-status
python -m autonomous_ai autonomy-status
python -m autonomous_ai dashboard
```

### Continuous event monitor (v0.2 prototype)

The monitor polls the foreground window's UI Automation text every 5 seconds and calls the local model only after the observed window/text state changes and remains stable. It records hashes and decision metadata in SQLite; raw window text is sent to the configured local model for that one inference but is not written to the database. High-confidence summaries classified as ordinary sensitivity are redacted and stored as evidence-linked episodic memories for later local reasoning; sensitive or uncertain observations are not retained as memories. It does not take screenshots, inspect background windows, or perform actions. Cloud routing is off by default.

Configure the local OpenAI-compatible endpoint, then start the foreground monitor:

```powershell
$env:AUTONOMOUS_AI_MODEL_URL = "http://127.0.0.1:8080/v1"
$env:AUTONOMOUS_AI_MODEL_NAME = "E:\dsh\local-llm\models\Qwen3-8B-Q4_K_M.gguf"
$env:AUTONOMOUS_AI_CHAT_TEMPLATE_KWARGS = '{"enable_thinking":false}'
python -m autonomous_ai monitor --interval 5
```

From another terminal, inspect or control it with `python -m autonomous_ai monitor-status`, `monitor-pause`, `monitor-resume`, and `monitor-stop`. Start it as a foreground process first; Windows service or logon-task installation is not included yet. High-confidence candidates classified as ordinary sensitivity are saved locally for seven days after screening for credential-like text, email, and phone numbers. Review them with `monitor-goals`, then `monitor-goal-review --candidate-id <id> --decision approve|reject`. Approval creates a low-priority, cycle-limited exploration goal; it does not start that goal or bypass the existing action confirmation. Cloud escalation requires separate `AUTONOMOUS_AI_CLOUD_MODEL_URL`, `AUTONOMOUS_AI_CLOUD_MODEL_NAME`, optional API key, and explicit `AUTONOMOUS_AI_CLOUD_ENABLED=true`; daily estimated token and request budgets default to 20,000 and 20. Only a minimized local summary can be sent, and sensitive or uncertain observations stay local.

### Persistent priority scheduler (v0.2 prototype)

The scheduler connects durable goals to the bounded runtime. It chooses the highest-priority eligible goal, runs at most one observe/reason/plan cycle, checkpoints the result, then chooses again. Due waiting goals are woken automatically; paused, failed, cancelled, completed, exhausted, and `awaiting_confirmation` goals are not silently resumed. The scheduler never approves a tool action, so a model-proposed edit stops at the existing approval boundary.

```powershell
python -m autonomous_ai scheduler-run
python -m autonomous_ai scheduler-status
python -m autonomous_ai scheduler-pause
python -m autonomous_ai scheduler-resume
python -m autonomous_ai scheduler-stop
```

Use `scheduler-run --max-dispatches 1 --exit-when-idle` for one bounded dispatch during testing. The command uses a renewable SQLite lease to prevent two schedulers from running concurrently. It is still a foreground prototype; Windows logon/service installation and unattended real-desktop acceptance are not included.

For desktop-free cognitive work, explicitly add `--cognitive-only`. This mode dispatches only goals whose tool-call budget is exactly zero, observes durable goal metadata instead of the foreground window, constructs no runtime tools and disables idle reflection:

```powershell
python -m autonomous_ai scheduler-run --cognitive-only --max-dispatches 1 --exit-when-idle
```

It still sends the explicit goal title, bounded goal metadata and configured retrieved memories to the configured local model. It does not make a tool-capable goal safe by ignoring its tools; such goals are excluded from selection entirely. Review the target database/model and goals before starting it.

### Idle reflection and internal initiative

When the scheduler has no runnable goal, it periodically checks a durable event cursor. After 12 meaningful events by default, the local model receives bounded event metadata and active memories, then may propose evidence-linked memory or goal candidates. Reflection never reads raw screen text from the event archive and cannot create tools, permissions, procedural skills, or principle changes.

High-confidence exploration/system-maintenance goals are admitted automatically as read-only work: zero tool calls, two cycles, priority at most 50, and no more than three per UTC day. Existing goal titles are suppressed. Memory candidates and lower-confidence goal candidates stay in the review queue:

```powershell
python -m autonomous_ai reflection-status
python -m autonomous_ai reflection-candidates
python -m autonomous_ai reflection-review --candidate-id <id> --decision approve
python -m autonomous_ai reflection-run
```

Configuration: `AUTONOMOUS_AI_REFLECTION_ENABLED=true`, `AUTONOMOUS_AI_REFLECTION_MIN_EVENTS=12`, `AUTONOMOUS_AI_AUTONOMOUS_READONLY_GOALS=true`, and `AUTONOMOUS_AI_AUTONOMOUS_GOALS_DAILY_LIMIT=3`. A real local Qwen smoke test completed one reflection pass with 386 total tokens; it correctly returned no new work when the only suggestions duplicated existing goals.

### Unified foreground lifecycle

`autonomy-run` starts the foreground event supervisor, persistent goal scheduler, and local-model health guardian together; idle reflection remains the scheduler's bounded idle hook. A top-level renewable lease prevents a duplicate lifecycle. Child leases record their parent lifecycle ID, so a new top-level owner can reclaim an orphaned supervisor/scheduler lease after the old parent expires without weakening standalone-service exclusion. The workers keep their own state/checkpoints, and every call to the shared local model is serialized through a separate SQLite lease. If a worker exits unexpectedly, the lifecycle records only the exception type, stops its peers, releases the lease, and reports a fault. Pause, resume, and stop are durable cross-process commands:

```powershell
python -m autonomous_ai autonomy-run
python -m autonomous_ai autonomy-status
python -m autonomous_ai autonomy-pause
python -m autonomous_ai autonomy-resume
python -m autonomous_ai autonomy-stop
```

Run it in a visible terminal for now. Health probing is enabled whenever this command runs. Automatic model restart is disabled by default; enabling it requires a fixed, existing `.ps1` path selected by the operator, three consecutive failed checks by default, a five-minute cooldown, and a daily limit of three attempts:

```powershell
$env:AUTONOMOUS_AI_MODEL_AUTORESTART = "true"
$env:AUTONOMOUS_AI_MODEL_RESTART_SCRIPT = "E:\dsh\local-llm\scripts\start-llama.ps1"
python -m autonomous_ai autonomy-run
```

Related bounds are `AUTONOMOUS_AI_MODEL_HEALTH_INTERVAL` (10 seconds), `AUTONOMOUS_AI_MODEL_HEALTH_TIMEOUT` (3 seconds), `AUTONOMOUS_AI_MODEL_RESTART_FAILURE_THRESHOLD` (3), `AUTONOMOUS_AI_MODEL_RESTART_COOLDOWN` (300 seconds), and `AUTONOMOUS_AI_MODEL_RESTART_DAILY_LIMIT` (3). The guardian executes only the configured PowerShell file with `-Wait`; model output cannot supply a path or arguments. The lifecycle still does not grant automatic desktop-action approval, install itself at Windows logon, or prove long-term stability.

A controlled live drill stopped the real local llama.cpp process, detected the outage, invoked the fixed launcher once, and independently verified the recovered `/health` response. See [`M13_LIFECYCLE_ACCEPTANCE.md`](docs/project/M13_LIFECYCLE_ACCEPTANCE.md). This is recovery-path evidence, not a long-duration soak result.

A separate short run of the complete `autonomy-run` path also passed: the real supervisor processed one read-only foreground change with local Qwen, the empty scheduler stayed idle, the health worker remained healthy, and a second CLI process stopped all three cleanly. Raw UIA text and model summary bodies were not persisted, and no memory, goal, or action was created.

### Local control dashboard

Start the operator dashboard with `python -m autonomous_ai dashboard --port 8765`, then open `http://127.0.0.1:8765`. It provides read-only monitoring of project/model health, lifecycle and worker state, privacy-safe counters, goals, candidates, and recent event types. Snapshots contain no event payloads, raw UIA text, or database filesystem path.

The server binds only to `127.0.0.1`. Every state-changing browser request must have the page's random in-memory control token, a matching local origin, and JSON content type. Enabled controls are limited to checked goal create/pause/cancel/due-wake operations and checked lifecycle pause/resume/stop operations. Goal creation requires a server-signed 60-second confirmation. Lifecycle stop requires the exact text `STOP <run_id>`; an accepted stop request is not itself proof that workers have stopped. Goal and lifecycle receipts can be looked up only through their fixed namespaces: `goal:dashboard-control-receipt:<request_id>` and `autonomy:dashboard-control-receipt:<request_id>`. Dashboard does not expose autonomy start, model start, scheduler, supervisor, candidate review/approval, tool, arbitrary shell/path, or B1/B2 actions.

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

The database enables foreign keys, WAL journaling, and a busy timeout. SQLite serializes writers; scoped renewable leases coordinate the lifecycle, monitor, scheduler, goal runtime, reflection pass, and local-model calls across local processes. This is not a distributed lock service. Versioned schema migration through schema v2 and SQLite online backup/restore are implemented and tested. Automated backup scheduling, restore drills for arbitrary external databases, and schema downgrade/rollback are not provided.

## Architecture

```mermaid
flowchart LR
    Lifecycle[Unified lifecycle lease / control] --> Monitor
    Lifecycle --> Scheduler
    User[User input] --> Loop[Bounded runtime]
    Monitor[Event-driven supervisor] --> Goals[Persistent goal queue]
    Monitor --> ModelPort
    User --> Goals
    Goals --> Scheduler[Single-owner priority scheduler]
    Events --> Reflection[Bounded idle reflection]
    Snapshot --> Reflection
    Reflection --> Goals
    Reflection --> ModelPort
    Reflection --> Review[Memory / low-confidence goal review]
    Scheduler --> Loop
    Loop --> ModelPort[Model interface]
    ModelPort --> ModelLease[Serialized local-model lease]
    ModelLease --> Local[Local model adapter]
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

The scheduler adds a fail-closed external stop callback and a per-dispatch cycle limit. Between cycles it rechecks priority, so a new commitment can take precedence over exploration. Restart restores `pending`, `in_progress`, and due `waiting` work from SQLite; suspension and action approval remain explicit user decisions.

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

Run `python -m unittest discover -s tests -v` and `python -m autonomous_ai evaluate --report work/p8-evaluation-latest.json`. The current working-tree baseline is 178 passing tests, including 18 Dashboard tests; the deterministic P8 evaluation passes 8/8 tasks. The Dashboard controls listed above remain within their checked server-side boundaries. The 0.1.0 release remains frozen at its separately recorded historical evidence; current working-tree counts must not be read back into that release snapshot.

For a no-desktop, no-model lifecycle soak, run `python scripts/soak_autonomy_control.py --seconds 3600 --toggle-seconds 30`. It writes a machine-readable report under `work/` and refuses to overwrite an existing soak database. Short 6-second and 60-second harness runs have passed; they do not replace the pending hour-scale real-component soak.

## Reuse review

The upstream audit covers Letta, agentmemory, Mem0, Graphiti, Cognee, Cua Driver, Browser Use, UI-TARS Desktop, LangGraph, OpenHands, AutoGen, agent-windows, and ai-desktop. No runtime dependency was adopted. The scheduler borrows proven checkpoint-before-interrupt, external-stop, serialized-GUI, and fresh-observation patterns while keeping the existing standard-library core. See [`P1_COMPONENT_AUDIT.md`](docs/research/P1_COMPONENT_AUDIT.md), [ADR 0001](docs/adr/0001-python-sqlite-foundation.md), and [ADR 0005](docs/adr/0005-persistent-priority-goal-scheduler.md).

## Next steps

1. Run lease/reflection and resource-bound hour-scale soak tests before installing the lifecycle as a Windows logon task.
2. Exercise the unified foreground lifecycle with a controlled desktop fixture, including main-process termination and database reopen recovery.
3. Expand UIA only for target apps that expose unambiguous accessible controls, preserving independent post-action observation and a global emergency stop.

## License

This project is licensed under [MITNC-1.0](LICENSE) (Copyright © 2026 fannis9).
MITNC-1.0 is a source-available license based on MIT-style terms that excludes Anthropic, PBC and its affiliates; see [LICENSE](LICENSE) for the full terms.
Third-party projects referenced in the docs remain under their own licenses.
