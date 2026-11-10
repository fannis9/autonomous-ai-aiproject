# M17B suggestion-to-goal-draft handoff

## Goal and scope

Add a bounded Dashboard convenience action after a successful M17A suggestion lookup. The action creates only a local draft in the existing goal-create form. It does not accept or review the candidate, persist data, call another route, or bypass the existing goal preview, explicit confirmation, and receipt flow.

## Delivered behavior

- Added a closed, frozen JavaScript map for the four approved M17A `suggestion_code` values.
- Each code maps only to a fixed Chinese goal title, fixed goal kind, priority, cycle budget, and `max_tool_calls=0`.
- The client goal ID is `suggestion-<candidate_id>` after strict source-ID validation. No candidate body, evidence, observation, or `display_text` contributes to the ID or goal fields.
- A successful supported suggestion displays `生成目标草案`.
- Clicking the button performs no network request and no persistence. It clears any stale create preview/request ID, fills the existing form, scrolls to it, focuses the title, and states `仅填入草案，仍需预览并确认`.
- Unknown suggestion codes and code/type mismatches fail closed before the draft action is displayed. A later local validation failure disables the action.
- The existing preview/confirmation/create/receipt path remains the only goal persistence path.

## Modified files

- `autonomous_ai/dashboard_static/app.js`
- `autonomous_ai/dashboard_static/index.html`
- `tests/test_dashboard.py`
- `docs/handoffs/m17b-suggestion-goal-draft.md`

No CSS, backend route, candidate state/review, proactive inbox, persistence, goal-domain, or interface-contract file was changed.

## Interface changes

None. This is client-only form population using the already approved M17A response fields and the existing goal-create form. It adds no API route, request field, stored state, audit event, or authority.

## Verification performed

- `node --check autonomous_ai/dashboard_static/app.js` — passed.
- `python -m unittest tests.test_dashboard -v` — passed, 28/28 tests.
- Focused static assertions verify the closed code map, fixed titles and budgets, candidate-ID-only goal ID, local form population, focus/scroll/note behavior, unsupported-code rejection, and absence of `fetch`, API paths, `display_text`, `innerHTML`, and browser storage in the draft generator.
- `git diff --check` — passed (Git emitted only pre-existing LF/CRLF conversion warnings for unrelated tracked files).

## Known limitations and unfinished work

- The mapping is intentionally fixed and not configurable in this slice.
- The generated draft is not a candidate decision and does not link candidate lifecycle state to a created goal.
- Browser interaction was not added to this focused test scope; the assertions are static/DOM-friendly and the existing Dashboard test suite covers the surrounding flow.

## Cross-module impact

None. M17A remains a read-only projection. Goal persistence continues through the existing Dashboard preview and confirmed create action. Candidate state remains unchanged.

## Decisions requiring controller approval

None for this bounded UI slice. Any future candidate accept/reject action, candidate-to-goal persistence relationship, dynamic mapping, or backend shortcut requires a separate contract and approval.

## Recommended next task

Run a manual Dashboard smoke check: open a supported suggestion, click `生成目标草案`, verify the fixed fields and zero tool budget, then confirm that no goal exists until the normal preview and explicit confirmation flow is completed.

