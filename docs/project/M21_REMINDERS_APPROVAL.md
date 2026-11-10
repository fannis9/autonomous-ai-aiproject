# M21 — explicit reminders and todos, controller approval

The user authorized incremental delivery of all six product stages. This is the remaining Stage 1 slice in the original aiproject. Develop it independently while M20 live-model integration is being repaired; do not restart or alter live services until controller integration.

## Product and data contract

- Users explicitly enter a title (1–300 characters) and either an aware due instant or no due instant (an undated todo). No model inference of dates, automatic creation from chat, cloud sending, OS notification, new dependency, or external effect.
- A reminder title is intentionally persisted and displayed in the authenticated local UI. It is user-authored content, not an instruction to the model/tool layer. Do not put raw titles in event payloads, worker status or logs. Records live in the existing SQLite state namespace; no migration or separate database.
- `reminder:<canonical UUID>` records have schema_version, reminder_id, title, due_at (UTC ISO string or null), status (`scheduled`, `fired`, `acknowledged`, `cancelled`), created_at and relevant terminal/fired timestamps. Public views include the store version. List at most 50; exact-field validation, no arbitrary namespace/path selector.
- Create must have an explicit confirmed preview and request UUID. Due times are within the next 365 days at creation; an already-created reminder may become overdue while offline. Show both local time/offset and normalized UTC before confirmation. Preview never mutates storage.
- Mutations use CAS/idempotent durable receipts under `reminder-control:receipt:<request_id>`, bind request IDs to canonical exact payloads, and reject reuse with changed payload. Cancel scheduled/fired records; acknowledge fired records or complete undated scheduled todos. Bind cancel/ack to expected_version/status, preserve original terminal results on exact retry, and never resurrect records.
- Firing is one atomic scheduled→fired state/event commit with a deterministic event ID per reminder. Startup catches overdue scheduled reminders once. `fired` means delivered to the persistent local inbox, not a claim the user saw it. User acknowledgement is separate; browser reloads/restarts cannot duplicate firing.

## Interfaces and integration

- New `reminders.py`: `ReminderRepository(store, clock=None)` exposes `create_checked(reminder_id, title, due_at, *, request_id, confirmed)`, `list_reminders(limit=50)`, `cancel_checked(reminder_id, *, request_id, expected_version, expected_status)`, `acknowledge_checked(...)`, and `fire_due(*, parent_run_id, now=None)`. Return fixed JSON-safe results, raise a closed `ReminderError.code` set. Publish exact result schemas to peers before they wire callers.
- `fire_due` must atomically bind each transition to the current matching running parent lifecycle, run control and unexpired lease using existing store snapshot/fresh-lease mechanisms. No transition while paused/stopped/stale; interruption can leave pending rows to the next tick.
- `ReminderWorker(store, parent_run_id, poll_interval=1.0).run(stop_event)` performs startup/every-second ticks without a model call or desktop read. Store a bounded `reminders:worker` status (parent run, state, last check, counts only). Stop cooperatively. It is independent of model/scheduler throughput.
- Add an optional reminder worker to `PersistentAutonomyService` following its optional guardian pattern. Production assembly supplies it with its own SQLite connection. Existing injected recovery fixtures may omit it; absence must not be presented as a running reminder service. No changes to goal/scheduler semantics.
- Dashboard adds explicit reminder/todo form, preview/confirmation, bounded list, cancel/ack controls and durable receipt feedback. Reuse strict Host/Origin/control-token, exact JSON, size/deadline and response rules. Routes: POST `/api/reminders/preview`, `/create`, `/cancel`, `/acknowledge`; read via snapshot. Create is bound to a short-lived server-signed preview token and request ID. Cancel/ack bind current version/status; no arbitrary action endpoint. Render titles with textContent, no localStorage/HTML injection.
- Dashboard only reads due/inbox state. Page polling must not trigger firing. Show that a stopped/paused/offline worker delays reminders until resumed; closing the browser alone does not stop a running worker. No notification burst or repeated modal per refresh; pending rows remain in the inbox.

Controller-approved API details: public records include all nullable fired_at/acknowledged_at/cancelled_at fields and version. Mutation results are `{operation: create|cancel|acknowledge, request_id, reminder: <view>}`; exact retry returns the original immutable result. `validate_reminder_creation(..., now=None)` is pure and returns normalized `{reminder_id,title,due_at}`. `fire_due` returns state/checked_at/fired_count/pending_due_count, with no title. ReminderError uses the backend's published closed reminder_* codes. Existing public snapshot fields stay compatible, but HTTP must omit the new reminder list unless strict Host/control-token (and same-origin Origin when present) checks pass; the Web refresh sends its control token. Worker counts/status may remain public metadata. No reminder title may leak through public metrics/events/error paths.

## Ownership and acceptance

1. Reminder backend owner: reminders.py, tests/test_reminders.py, own handoff; controller approves published API details.
2. Lifecycle owner (after M20 repair): autonomy.py, __main__.py, focused lifecycle tests, INTERFACES.md and own handoff.
3. Dashboard owner: dashboard.py/static, focused Python/JS tests, own handoff. Do not change note/desktop semantics.
4. Controller: review, live integration, stage tracker and acceptance evidence. Preserve all dirty work and the separate desktop-assistant project.

Focused acceptance: create/inspect/cancel, undated todo completion, due firing without any browser/model calls, pause gate, independent-process overdue catch-up exactly once, durable acknowledgement, exact retry/conflicting request, and literal UI rendering. Controller checks a short real reminder after integration. This milestone does not complete later stages.
