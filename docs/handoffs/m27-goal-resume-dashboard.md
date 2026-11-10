# M27 checked goal resume — Dashboard integration

- Date: 2026-11-04
- Scope: expose the existing checked paused/failed-goal resume seam through the local authenticated Dashboard
- Status: implemented; production long-term-goal acceptance remains open

## Delivered

The existing `POST /api/action` fixed allowlist now accepts `goal_resume` with a canonical request UUID, exact goal ID/version/status preconditions and exact typed confirmation `RESUME goal <goal_id>`. The service calls `GoalManager.resume_checked(..., human_confirmed=True)` only after that confirmation matches. The domain seam atomically rechecks the durable goal, runtime checkpoint, runtime lease and any bound action approval, preserves completed steps and consumed budgets, writes `goal.resumed`, and supports fixed-namespace receipt lookup.

The Web goal list exposes **恢复** only for `paused` and `failed` records. Other states remain ineligible. The continuity event allowlist now recognizes `goal.resumed` without exposing event payloads.

## Files changed

- `autonomous_ai/dashboard.py`
- `autonomous_ai/dashboard_static/app.js`
- `autonomous_ai/continuity.py`
- `tests/test_dashboard.py`
- `tests/test_goal_resume_dashboard_ui.cjs`
- `docs/project/INTERFACES.md`
- `docs/handoffs/m27-goal-resume-dashboard.md`

## Interface and cross-module impact

This is an additive fixed Dashboard action. It does not alter scheduler eligibility, automatically resume anything, resolve uncertain actions, or grant new tools. A resumed goal becomes `in_progress`; the existing scheduler remains responsible for later dispatch under its normal lifecycle and budget rules.

## Verification and known limits

The controller ran:

```text
python -m unittest tests.test_goal_resume tests.test_dashboard.DashboardTests.test_checked_goal_resume_requires_typed_confirmation_and_preserves_progress tests.test_continuity -v
```

Result: 12/12 passed.

```text
node --test tests/test_goal_resume_dashboard_ui.cjs
```

Result: 2/2 passed. `python -m py_compile autonomous_ai/dashboard.py autonomous_ai/continuity.py` and `node --check autonomous_ai/dashboard_static/app.js` also completed successfully.

These focused checks cover the resume domain seam, the Dashboard API confirmation/precondition/receipt path, the continuity allowlist and the static UI binding. No production goal is resumed and no external action is performed by these checks. Stage 3 real-user acceptance still needs a deliberately selected harmless long-term goal to be paused, restarted, resumed and completed without repeating its already completed step.

## Recommended next step

Run that bounded real acceptance through the Web console with a non-destructive internal goal; do not use the historical uncertain desktop-action goal.
