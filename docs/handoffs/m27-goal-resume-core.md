# M27 checked long-term goal resume core

- Date: 2026-11-04
- Scope: checked paused/failed goal resume and restart-focused tests
- Status: implemented by the controller; Dashboard integration completed in `m27-goal-resume-dashboard.md`

`GoalManager.resume_checked` adds a replayable, version-bound, explicitly human-confirmed transition from only `paused` or `failed` to `in_progress`. It preserves completed steps, cycle/tool usage, budgets and runtime checkpoint data. The atomic transaction snapshots the goal, runtime checkpoint, runtime lease and any bound action approval. A live runtime lease or pending/accepted/executing/uncertain action blocks resume; awaiting-confirmation, waiting, terminal and budget-exhausted goals are not resumable through this seam.

The focused restart test closes and reopens SQLite after step A, resumes the persisted goal, and verifies only step B executes. It also covers durable idempotent replay, stale/unconfirmed requests, uncertain action blocking, active runtime lease blocking and invalid source states. No production goal or external action is used.

Dashboard now adds an authenticated, exact target-bound typed confirmation before calling this method. This core implementation and its Dashboard path do not by themselves complete Stage 3 real-user acceptance; a harmless production goal still needs bounded restart/resume evidence.
