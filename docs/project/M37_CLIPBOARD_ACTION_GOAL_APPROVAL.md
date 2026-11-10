# M37 — dedicated clipboard action-goal entry approval

Date: 2026-11-04. Status: approved and implemented with fake adapter only; no real clipboard mutation is authorized.

## User-visible goal

When the clipboard form's goal field is empty, the Dashboard creates a unique `clipboard-action-<uuid>` goal and then opens the existing full-text preview. The user no longer needs to race the generic scheduler or manually prepare an `in_progress` goal.

## Lifecycle contract

1. `/api/clipboard/goal` accepts exact `{request_id, goal_id}` through the existing authenticated loopback route and scheduler bridge. IDs must be canonical UUIDs and the goal ID must be `clipboard-action-<uuid>`.
2. The scheduler actor creates a fixed-title, one-cycle, one-tool `user_task` goal in `paused`. The generic scheduler cannot dispatch it in this state.
3. A proposal may activate only a marked dedicated goal or preserve the reviewed advanced path for an already-running ordinary goal. Dedicated activation atomically changes `paused` to `in_progress`, records `goal.in_progress`, and installs a 60-second `clipboard-preview:<action_id>` runtime lease under fresh lifecycle/scheduler leases.
4. Confirmation must match the same content/goal/action binding. Its prepared transaction replaces the preview lease with `clipboard:<action_id>`, consumes the only tool budget once and records the immutable prepared receipt before one adapter call.
5. Exact readback completes the dedicated goal. An uncertain effect moves it to `awaiting_confirmation`; a terminal pre-effect failure moves it to failed/cancelled as appropriate. Preview/action leases are released in the same terminal transaction.
6. Restart expires an unconfirmed durable preview, releases its lease and prevents replay. Existing metadata-only persistence and plaintext exclusion remain unchanged.

## Boundaries

The fixed goal title contains no clipboard body. Full text remains volatile and appears only in the authenticated no-store preview and adapter working memory. Goal creation, preview and confirmation do not authorize any other tool. M35's native adapter remains opt-in, and this approval does not permit a live Windows clipboard write.

