# M31 proactive suggestion governance — implementation handoff

- Date: 2026-11-04
- Owner/module: 00 controller / proactive inbox and Dashboard
- Status: delivered with focused regression and live read-only Dashboard evidence; user mutation acceptance pending

## Goal and scope

Add user controls for suggestion snooze, per-version rejection and global quiet while preventing accumulated suggestions from appearing as a burst. This increment governs presentation only. It does not review or mutate source candidates, create goals, start workers, call a model or invoke a tool.

## Modified files

- `autonomous_ai/proactive_inbox.py`
- `autonomous_ai/dashboard.py`
- `autonomous_ai/dashboard_static/index.html`
- `autonomous_ai/dashboard_static/app.js`
- `autonomous_ai/dashboard_static/styles.css`
- `tests/test_proactive_inbox.py`
- `tests/test_suggestion_governance_dashboard.py`
- `tests/test_suggestion_governance_dashboard_ui.cjs`
- `docs/project/INTERFACES.md`
- `docs/project/PRODUCT_STAGES.md`
- `docs/project/STATUS.md`
- `docs/project/DASHBOARD_CONTROL_PLAN.md`
- `docs/handoffs/m31-suggestion-governance-dashboard.md`

## Interface changes

- New durable keys: `proactive:settings`, `proactive:decision:<candidate_id>` and `proactive:receipt:<request_id>`.
- New additive snapshot field: `suggestion_queue`, with at most one fixed safe projection in `items`.
- New checked Dashboard actions: `suggestion_snooze`, `suggestion_reject`, `suggestion_quiet`, `suggestion_quiet_clear`, and read-only `suggestion_receipt_lookup`.
- Snooze durations are fixed at 1 hour, 1 day and 7 days; quiet durations are 1, 8 and 24 hours.
- “Reject” applies only to presentation of the exact candidate version. Existing source-candidate review/approval routes remain denied.

## Verification performed

```text
python -m py_compile autonomous_ai/proactive_inbox.py autonomous_ai/dashboard.py
node --check autonomous_ai/dashboard_static/app.js
```

Result: passed.

```text
python -m unittest tests.test_proactive_inbox tests.test_suggestion_governance_dashboard -q
```

Result: 14/14 passed in 0.635 seconds.

```text
node --test tests/test_suggestion_governance_dashboard_ui.cjs
```

Result: 2/2 passed in 102.070 milliseconds.

The controller then ran:

```text
python -m unittest tests.test_dashboard tests.test_proactive_inbox tests.test_suggestion_governance_dashboard -q
```

Result: 60/60 passed in 33.893 seconds.

```text
$files = Get-ChildItem tests\*ui.cjs | ForEach-Object { $_.FullName }; node --test $files
```

Result: all 19 current UI contracts passed. Python/JavaScript syntax checks and the scoped `git diff --check` also passed.

The controller verified PID 18136 was exactly the standalone `python -m autonomous_ai dashboard --port 8765` process, stopped only that PID and started the updated standalone Dashboard as PID 1544. Real loopback HTTP returned 200, served the queue/quiet controls and exposed a valid schema-v1 `suggestion_queue`. The production database had settings version 0, quiet false, zero snoozed and zero rejected candidates. Nine eligible candidates were counted, exactly one was presented and eight were represented only by backlog count, proving the one-item presentation bound against current production data without mutating it.

## Known issues and limitations

- Production suggestion settings and decisions have not been changed.
- The queue evaluates a bounded set of candidate IDs exposed by the existing candidate lists; this is not pagination or a general notification service.
- Suppressing an old source version does not suppress a later changed version.
- No relevance/usefulness feedback or ranking model is included.

## Cross-module impact

Reflection and supervisor candidate records are read but never modified. Goal scheduling, permissions, budgets, source-candidate review, model routing and tool execution are unchanged. The Dashboard ordinary snapshot gains one privacy-safe field and the alert count now follows the governed queue.

## Decisions requiring approval

No architecture expansion is requested. Formal Stage 5 acceptance requires a real user exercise of the controls; it is intentionally not inferred from synthetic tests.

## Recommended next step

Ask the user to exercise one harmless presentation control in the live Dashboard and reconcile its receipt. After the chosen duration/clear, verify the queue again and retain evidence that at most one item returns. Then begin M32 usefulness feedback/ranking from explicit user judgments rather than model self-scoring.
