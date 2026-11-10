# M32 explicit suggestion usefulness feedback — implementation handoff

- Date: 2026-11-04
- Owner/module: 00 controller / proactive inbox and Dashboard
- Status: delivered with regression and live read-only Dashboard evidence; user rating pending

## Goal and scope

Collect explicit user judgments about presented suggestions and expose bounded usefulness counts. This creates measurement evidence for Stage 5 without letting feedback grant authority, mutate source candidates, create goals, train a model or silently change ranking.

## Modified files

- `autonomous_ai/proactive_inbox.py`
- `autonomous_ai/dashboard.py`
- `autonomous_ai/dashboard_static/index.html`
- `autonomous_ai/dashboard_static/app.js`
- `tests/test_proactive_inbox.py`
- `tests/test_suggestion_governance_dashboard.py`
- `tests/test_suggestion_governance_dashboard_ui.cjs`
- `docs/project/INTERFACES.md`
- `docs/project/PRODUCT_STAGES.md`
- `docs/project/STATUS.md`
- `docs/handoffs/m32-suggestion-usefulness-feedback.md`

## Interface changes

- New state key: `proactive:feedback:<candidate_id>`, bound to source candidate version.
- New checked Dashboard action: `suggestion_feedback` with rating `useful|not_useful`.
- Existing suggestion receipt lookup accepts `suggestion_feedback` receipts.
- Queue items add `feedback`; the queue adds safe aggregate `feedback_summary` counts.
- A later feedback request may revise a rating. Old request replay returns its historical receipt but cannot overwrite the current rating.

## Verification performed

```text
python -m py_compile autonomous_ai/proactive_inbox.py autonomous_ai/dashboard.py
node --check autonomous_ai/dashboard_static/app.js
python -m unittest tests.test_proactive_inbox tests.test_suggestion_governance_dashboard -v
node --test tests/test_suggestion_governance_dashboard_ui.cjs
```

Results: syntax passed; 16/16 focused Python checks passed in 0.738 seconds; 3/3 focused UI checks passed in 93.811 milliseconds.

```text
python -m unittest tests.test_dashboard tests.test_proactive_inbox tests.test_suggestion_governance_dashboard -q
$files = Get-ChildItem tests\*ui.cjs | ForEach-Object { $_.FullName }; node --test $files
```

Results: 62/62 related Python checks passed in 34.099 seconds; all 20 current UI contracts passed in 325.047 milliseconds.

The controller verified PID 1544 was exactly the standalone `python -m autonomous_ai dashboard --port 8765` process, stopped only that PID and started the updated Dashboard as PID 3412. Real loopback HTTP returned 200, served the feedback explanation/action and returned a schema-v1 queue with one presented real candidate, an explicit null feedback field and aggregate counts `rated=0`, `useful=0`, `not_useful=0`. Production settings remained version 0. No feedback or governance write was made.

## Known issues and limitations

- No production feedback has been written and no user-rated example exists yet.
- Counts cover current eligible candidate versions in the existing bounded queue scan; they are not long-term analytics.
- Fixed suggestion wording remains generic. Feedback measurement alone does not establish relevant evidence-based proposals.
- Feedback does not automatically rank candidates or update model weights. Any ranking policy needs its own bounded, reviewable contract.

## Cross-module impact

Reflection and supervisor candidate storage is unchanged. Goals, permissions, budgets, model routing, scheduler behavior, source review and tool execution are unchanged. The Dashboard snapshot gains closed feedback fields only.

## Decisions requiring approval

No architecture expansion is requested. Using ratings to change candidate ordering or prompts is deliberately deferred until enough explicit real examples exist and a separate policy is approved.

## Recommended next step

Ask the user to rate the currently presented real suggestion. Reconcile its receipt and verify that only feedback state/counts changed. Accumulate several user-rated examples before proposing M33 evidence-based ranking.
