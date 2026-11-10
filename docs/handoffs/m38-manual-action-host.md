# M38 manual-action-only host — implementation handoff

## Goal and result

Add a truthful unified-host profile that can service explicitly confirmed manual capabilities while automatic goal advancement and all generic scheduled-runtime construction are disabled.

## Modified files

- `autonomous_ai/scheduler.py`
- `autonomous_ai/__main__.py`
- `autonomous_ai/advancement.py`
- `autonomous_ai/dashboard.py`
- `autonomous_ai/dashboard_static/app.js`
- `tests/test_scheduler.py`
- `tests/test_advancement.py`
- `tests/test_autonomy_cli_injection.py`
- `tests/test_goal_advancement_dashboard_ui.cjs`
- `docs/project/M38_MANUAL_ACTION_HOST_APPROVAL.md`
- `docs/project/INTERFACES.md`
- `docs/project/LOCAL_ASSISTANT_RUNBOOK.md`
- `docs/project/PRODUCT_STAGES.md`
- `docs/project/STATUS.md`
- `docs/handoffs/m38-manual-action-host.md`

## Interface and behavior

`assistant-run --manual-actions-only` passes `manual_actions_only=True` to `PersistentGoalScheduler`. The new scope is mutually exclusive with `zero_tool_only` and with an idle hook. It publishes `dispatch_scope=manual_actions_only`, retains lease/control/cooperative sleep behavior, and returns no automatically runnable goal. The unified host takes this branch before injected or production runner construction, so the generic runtime, local planner, desktop/note tools, note workflow and reflection are absent.

Dashboard safe projections accept the new closed scope. Long-term advancement reports `automatic_dispatch_disabled`, zero dispatchable goals and the visible label “仅人工确认操作”; it does not misrepresent stored pending goals as ready for automatic execution. Raw active/blocked counts remain inspectable.

## Verification

```text
python -m py_compile autonomous_ai/scheduler.py autonomous_ai/__main__.py autonomous_ai/advancement.py autonomous_ai/dashboard.py

python -m unittest tests.test_scheduler tests.test_advancement tests.test_autonomy_cli_injection -v
Ran 31 tests in 2.364s — OK

node --test tests/test_goal_advancement_dashboard_ui.cjs
1/1 passed
```

The new integration fixture starts the real lifecycle/Dashboard host composition with injected no-I/O health collaborators, leaves an existing pending goal at the exact same version, publishes the manual scope, never calls the scheduled-runner factory, creates no scheduler checkpoint and shuts down through durable lifecycle control. The printed `dashboard_drain_timeout` belongs to an existing negative-path test and that test passed.

## Known limits and next step

No production host was launched and no native clipboard call occurred. The current standalone Dashboard still owns port 8765 and does not expose the clipboard capability. The next bounded task is an operator-approved graceful port handoff followed by `assistant-run --manual-actions-only --no-observation --enable-native-clipboard`, one harmless exact text chosen by the user, Web preview/attestation/confirmation, independent native readback, graceful restart and no-replay verification.

M23 source authorization remains a separate open decision.
