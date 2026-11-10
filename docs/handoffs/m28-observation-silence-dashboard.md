# M28 observation-only silence/resume — Dashboard integration

- Date: 2026-11-04
- Scope: independently pause/resume foreground UIA observation without stopping other assistant services
- Status: implemented with focused synthetic live-thread evidence; production Web acceptance pending

## Delivered

`request_supervisor_control_checked` accepts only `pause` and `resume`, a canonical request UUID, and an exact active supervisor run ID/status. It requires a fresh matching supervisor lease, rejects stale snapshots and pending stop commands, and atomically commits the control intent, audit event and `supervisor:dashboard-control-receipt:<request_id>`. Exact replay returns the durable outcome; changed-payload reuse conflicts.

The Dashboard exposes **静默观察** only while the supervisor is `monitoring` and **恢复观察** only while it is `paused`, with matching active-lease gating and a fixed-namespace receipt lookup. Static copy explicitly states that this affects new foreground UIA sampling and its model analysis only. It does not pause the scheduler, reminders, local conversation or parent lifecycle, and it does not reconstruct observations from the silent interval. Supervisor start/stop and scheduler component controls remain unavailable.

The supervisor loop now records `supervisor.resumed` and immediately returns its durable run state to `monitoring`, avoiding the previous long-lived transient `resumed` status.

## Files changed

- `autonomous_ai/supervisor.py`
- `autonomous_ai/dashboard.py`
- `autonomous_ai/dashboard_static/index.html`
- `autonomous_ai/dashboard_static/app.js`
- `tests/test_supervisor_control.py`
- `tests/test_dashboard.py`
- `tests/test_supervisor_controls_dashboard_ui.cjs`
- `docs/project/INTERFACES.md`
- `docs/project/DASHBOARD_CONTROL_PLAN.md`
- `docs/project/STATUS.md`
- `docs/project/PRODUCT_STAGES.md`
- `docs/handoffs/m28-observation-silence-dashboard.md`

## Verification

```text
python -m unittest tests.test_supervisor_control tests.test_dashboard.DashboardTests.test_checked_supervisor_pause_resume_and_fixed_receipt_lookup -v
```

Result: 5/5 passed. This includes one real `PersistentSupervisor` thread with a counting observation source: the count stayed fixed during pause, increased after resume, and the durable run state returned to `monitoring`.

```text
node --test tests/test_supervisor_controls_dashboard_ui.cjs
```

Result: 2/2 passed. `node --check autonomous_ai/dashboard_static/app.js` and `python -m py_compile autonomous_ai/supervisor.py autonomous_ai/dashboard.py` also passed.

After documentation integration, the controller additionally ran the existing supervisor module together with the new control/backend checks:

```text
python -m unittest tests.test_supervisor tests.test_supervisor_control tests.test_dashboard.DashboardTests.test_checked_supervisor_pause_resume_and_fixed_receipt_lookup -v
```

Result: 20/20 passed. This is a targeted supervisor regression, not the full project suite.

The controller then found no listener on `127.0.0.1:8765` and only expired production lifecycle/supervisor leases, so it started the standalone Dashboard only (not `assistant-run`, autonomy, model, scheduler or UIA observation). A real loopback HTTP check confirmed that the served page contains `observation-controls`, the snapshot reports the stale supervisor record with `lease_active=false`, and `supervisor_receipt_lookup` is recognized by the newly loaded backend and returns a matching not-found receipt response. No pause/resume request was submitted and the UI correctly keeps its controls disabled without a live matching lease.

The first attempted live-thread test hit a test-fixture-only SQLite `PRAGMA journal_mode` race while repeatedly opening new connections. The fixture was corrected to retain one controller connection alongside the worker connection, matching the actual process layout; the control implementation was unchanged.

## Known limits and next step

No production observer was paused or resumed, no real screen content was used, and no claim is made about daily-use continuity. The next functional slice should add explicit application/window observation scope rules (allow/deny plus visible effective scope) before broad real-screen acceptance.
