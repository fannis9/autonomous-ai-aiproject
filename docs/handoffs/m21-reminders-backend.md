# M21 reminder/todo backend — 2026-11-03

Assigned backend slice implemented in the original `aiproject`. This is not Stage 1 acceptance: controller integration and real user-facing delivery remain separate. No live services, production database, UI or `desktop-assistant` files were changed.

## Owned files and interfaces

Only `autonomous_ai/reminders.py`, `tests/test_reminders.py`, and this handoff. Implementation follows M21_REMINDERS_APPROVAL.md; schemas were published to controller, lifecycle and Dashboard owners before integration.

- `validate_reminder_creation(reminder_id, title, due_at, *, now=None)` is pure and returns exactly `{reminder_id,title,due_at}`. UUIDs must be canonical. Titles are preserved verbatim, nonblank, 1–300 characters, valid UTF-8 without NUL. Due accepts an aware ISO string/datetime or null, normalizes to UTC, and must be in the next 365 days at initial creation. No due means an undated todo. No guessed dates/model calls.
- `ReminderRepository(store, clock=None)` exposes approved create/list/cancel/acknowledge/fire methods. `create_checked(..., confirmed=True)` requires literal true. Cancel and acknowledge require canonical request UUID and expected positive integer version/status.
- Each public reminder view has exactly `{schema_version,reminder_id,title,due_at,status,created_at,fired_at,acknowledged_at,cancelled_at,version}`. Timestamps are UTC ISO strings; unpopulated timestamps are null. Record state omits the derived version field. List accepts integer 1–50 and returns fired inbox entries first, then scheduled, then terminal history.
- Mutation results are exactly `{operation,request_id,reminder}`; operation is `create`, `cancel`, or `acknowledge`. Exact retry returns the immutable original receipt/view, including its original version/status even after later transitions. Reusing a request ID with changed canonical payload fails. Create retries remain valid after the due time passes.
- `fire_due(*, parent_run_id, now=None)` returns exactly `{state,checked_at,fired_count,pending_due_count}`; state is running/paused/stopped/offline. A tick fires at most 50 scheduled due records, oldest first, leaving other overdue rows for later ticks. Undated todos never fire.
- `ReminderError(ValueError).code` and its message contain only fixed codes. `REMINDER_ERROR_CODES` is the closed frozenset: reminder_invalid_request, reminder_confirmation_required, reminder_invalid_due, reminder_not_found, reminder_version_conflict, reminder_invalid_transition, reminder_request_conflict, reminder_invalid_record.

## Persistence and lifecycle

No migration/dependencies. Explicit titles live in reminder records and immutable mutation receipts; they never enter event payloads, worker status or logs. Events bind exact canonical input using SHA256 instead of raw titles. Mutation state plus `reminder-control:receipt:<request_id>` commit atomically using the existing multi-state idempotency primitive.

Firing commits scheduled→fired and deterministic `reminder-fired:<reminder_id>` event atomically. The reminder record itself is the durable inbox delivery receipt; there is no external delivery side effect to replay. Snapshot checks bind the reminder and current autonomy run/control/lease, including matching parent owner/run and finite live expiry; the store additionally checks fresh lease expiry inside the transaction. Pause/stop/control/CAS races cannot fire under a stale precheck. Cancel accepts scheduled/fired; acknowledge accepts fired or undated scheduled. Terminal records do not resurrect.

`ReminderWorker(store, parent_run_id, poll_interval=1.0).run(stop_event)` ticks immediately and then waits cooperatively, independently of model/scheduler/browser throughput. Its caller supplies and owns the SQLite connection. Worker state is exactly `{schema_version,parent_run_id,state,last_checked_at,fired_count,last_fired_count}` under `reminders:worker`; counts refer to that worker instance. The start barrier waits through a matching fresh parent with status starting without firing or returning; its temporary view is offline. Running/paused progress normally; stale/replaced/stopped parents exit. A retired worker cannot overwrite a replacement parent's status. A stopped/offline service delays reminder delivery until running again; no OS notification or user-view claim is made.

## Actual verification

- `python -m unittest tests.test_reminders -v` — 13 passed on Windows/Python 3.15. Real temporary SQLite, two independent subprocess restarts (one catch-up firing), durable acknowledgement, explicit preview/confirmation/time validation, immutable receipts/conflicts, cancellation/no resurrection, undated completion, pause/stop/stale/replaced-parent gates, pause racing the atomic fire commit, lease expiring at commit, immediate worker tick/stop and deterministic parent-start barrier/stale-start exit.
- `python -m py_compile autonomous_ai/reminders.py tests/test_reminders.py` — passed before final handoff; final compilation and scoped diff whitespace checks are recorded in delivery.
- No full-suite run or live-service start by this module.

## Remaining integration

Lifecycle owner assembles optional worker with its own connection and existing parent control/lease handling. Dashboard owner signs explicit previews, performs strict authenticated mutations and renders titles literally. Controller should accept a real short due reminder without browser/model triggering it, pause/resume and restart catch-up once, cancellation, acknowledgement and undated completion. No new architecture approval requested beyond M21; title persistence and authenticated display are intentional parts of its contract.
