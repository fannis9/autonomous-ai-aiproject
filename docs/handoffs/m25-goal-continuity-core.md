# M25 Goal Continuity Core Handoff

- Date: 2026-11-04 (Asia/Shanghai)
- Scope: Stage 3 read-only goal continuity projection core
- Status: implemented; focused tests, syntax check, and whitespace check pass

## Goal and scope

Add a deterministic service that projects one goal's current persisted state into a privacy-minimized DTO. The service reads the goal state, runtime checkpoint, relevant note-workflow state, one directly bound action-approval state, and a bounded allowlist of related event records. It does not call a model, write state/events, or expose event payloads, tool arguments, note content, titles, step IDs, or free-form error text. Missing/corrupt/conflicting sources and event-scan overflow are called out through fixed unknown labels/reasons.

No Dashboard, existing implementation, persistence schema, or event producer was changed.

## Modified files

- autonomous_ai/continuity.py — frozen DTOs, bounded read-only service, fixed status mapping and event allowlist.
- tests/test_continuity.py — focused SQLite tests for status mapping, no-write behavior, privacy, bounded evidence, missing/conflicting records, and process reopen stability.
- docs/handoffs/m25-goal-continuity-core.md — this handoff.

## Interface

~~~python
GoalContinuityService(store, *, max_event_scan=10_000, max_evidence=12).project(goal_id)
project_goal_continuity(store, goal_id)
~~~

Both return a frozen GoalContinuity record with these fields:

~~~text
projection_version, goal_id, status, last_completed, pending, blocker,
next_required_action, updated_at, evidence, unknown
~~~

EvidenceReference contains only a fixed source category, opaque record/event ID, and for allowlisted events the fixed event type and normalized UTC event timestamp. No source payload or correlation ID is included. Status, last_completed, pending, blocker, and next_required_action are fixed labels; unsupported or contradictory conditions are unknown and/or a fixed reason in unknown.

The event reader scans at most 10,000 rows. If there are more rows or the event reader fails, it returns no partial event list, sets event_evidence_scan_limit, and reports updated_at=unknown unless a durable state record carries an explicit update timestamp. At most 12 evidence references are returned. Status labels are projected from persisted values only; they are not model-generated explanations.

## Verification

- `& 'C:\Users\Cypress\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe' -m py_compile autonomous_ai/continuity.py tests/test_continuity.py` — passed.
- `& 'C:\Users\Cypress\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe' -m unittest tests.test_continuity -v` — 7 tests passed.
- `git diff --check --no-index NUL autonomous_ai/continuity.py` and the same command for tests/test_continuity.py and this handoff — passed without whitespace errors.
- No full repository suite was run, per task scope.

Tests use a disposable SQLite database and verify that reopening the same database yields an identical DTO; projection leaves state/event counts and values unchanged; private title, completed step ID, action/tool details, event payload and argument secrets are absent; missing/conflicting state is explicit; action confirmation and waiting/terminal states map to fixed next actions; and evidence/event scanning stays within configured caps.

## Known limits

- This is an on-demand core with no Dashboard or caller wired to it.
- The fixed event allowlist is intentionally local to the projection and is not the broader Experience timeline allowlist. New event types require a separately reviewed code change.
- The projection summarizes completed steps as goal_step_recorded; it intentionally omits arbitrary step IDs.
- Above the event scan bound, persisted current status can still be projected, but full event evidence and event-derived update time are unavailable and are reported as unknown.
- Focused fixtures prove the behavior documented above; they do not establish Stage 3 acceptance or caller/UI behavior.

## Cross-module impact and decisions

No existing module interface, storage behavior, or caller was changed. Future callers should consume only this DTO and must keep the same no-payload/no-model boundary. Dashboard integration, projection wording changes, broader event provenance, and Stage 3 acceptance remain separate controller review items.

## Recommended next step

Have the project controller review the DTO labels, bounded event scan, and privacy boundary. If accepted, assign a separate integration slice for an explicit read-only caller and user correction flow; keep this core unconnected until that contract is approved.
