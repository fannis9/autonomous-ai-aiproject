# M37 clipboard action-goal entry — implementation handoff

## Goal and result

Close the ordinary-user entry gap in M35. The Web form can now create a dedicated safe goal before opening the existing clipboard preview; callers no longer need to pre-seed an `in_progress` task.

## Modified files

- `autonomous_ai/clipboard_coordinator.py`
- `autonomous_ai/clipboard_bridge.py`
- `autonomous_ai/dashboard.py`
- `autonomous_ai/dashboard_static/index.html`
- `autonomous_ai/dashboard_static/app.js`
- `tests/test_clipboard_coordinator.py`
- `tests/test_clipboard_integration.py`
- `tests/test_clipboard_dashboard_ui.cjs`
- `docs/project/M37_CLIPBOARD_ACTION_GOAL_APPROVAL.md`
- `docs/project/INTERFACES.md`
- `docs/project/LOCAL_ASSISTANT_RUNBOOK.md`
- `docs/project/PRODUCT_STAGES.md`
- `docs/project/STATUS.md`
- `docs/handoffs/m37-clipboard-action-goal.md`

## Interfaces and behavior

New typed records are `ClipboardGoalIn` and `ClipboardGoalStatus`; the bridge capability adds `prepare_goal`; Dashboard adds authenticated `POST /api/clipboard/goal`. Blank Web goal input generates `clipboard-action-<uuid>`, verifies the returned paused/one-tool state, then requests the existing full preview.

The goal is never generically runnable before preview. Preview activation and its private lease commit atomically on the scheduler actor. Confirmation checks that same binding and swaps the lease while consuming budget. The terminal receipt transaction also updates the dedicated goal and releases the lease. Existing manually supplied running goals remain compatible.

## Verification

```text
python -m unittest tests.test_clipboard_coordinator tests.test_clipboard_bridge tests.test_clipboard_integration tests.test_dashboard.DashboardTests.test_clipboard_routes_are_opt_in_post_only_and_body_is_transient tests.test_dashboard.DashboardTests.test_clipboard_routes_default_unavailable -q
Ran 18 tests in 2.537s — OK

node --test tests/test_clipboard_dashboard_ui.cjs
3/3 passed
```

The updated real-loopback fake integration begins without a goal, creates it through HTTP, observes paused, previews, confirms, invokes the recording adapter once, reaches verified/completed, consumes one budget, releases the runtime lease, rejects replay and finds no sentinel plaintext in SQLite events/state or the public snapshot. Python compilation also passed for coordinator, bridge and Dashboard.

The final combined M35–M37 gate added CLI/host/core coverage and passed 60 Python tests in 4.576 seconds plus all three UI contracts. Its printed `dashboard_drain_timeout` line is the expected output of an existing negative-path host test; the test and suite passed.

## Known limits and next step

No production `assistant-run` instance was started and the native Windows clipboard remains untouched. Current standalone Dashboard PID 21996 does not expose the capability because it is intentionally unavailable outside the unified host. A live acceptance requires a graceful port handoff, `assistant-run --enable-native-clipboard --no-observation`, an exact harmless text chosen by the user, its preview/digest, non-sensitive attestation, explicit confirmation, independent clipboard readback and restart/no-replay evidence. M23 source authorization remains a separate pending user decision.

