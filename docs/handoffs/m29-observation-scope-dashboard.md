# M29 pre-capture observation scope — implementation handoff

- Date: 2026-11-04
- Scope: application/window allow-deny policy, pre-capture enforcement, visible effective scope and durable Dashboard reconciliation
- Status: implemented with focused synthetic evidence; production rule-set acceptance pending

## Delivered

`ObservationScopeStore` persists a versioned schema-v1 policy with a default `allow|deny` action and at most 40 explicit rules. Application rules match one executable basename exactly without case; window rules match a case-insensitive title substring. A matching deny wins, a matching allow overrides the default, and unresolved application identity fails closed whenever application rules exist. Updates are exact-version checked, idempotent by canonical request UUID and atomically coupled to their audit and fixed receipt.

`WindowsUIAObserver.inspect_foreground` reads only PID, HWND, title and executable basename. `ForegroundUIASource` evaluates policy before calling the text collector. Allowed capture passes expected PID/HWND/title SHA-256 into the PowerShell helper for a pre-traversal check, then postchecks the returned identity in Python. Denied windows do not launch the helper. Scope activity persists only decision/reason/rule IDs and hashes; discovered application names, titles and UIA text remain absent.

The Dashboard displays the effective default, explicit user-authored rules, policy version and privacy-safe last decision. Users can add/remove application or window rules, save with an explicit confirmation, and reconcile uncertain updates by request ID. The policy can be configured while the observer is offline. It cannot start/stop the observer or alter model/secret configuration.

## Files changed

- `autonomous_ai/observation_scope.py`
- `autonomous_ai/desktop.py`
- `autonomous_ai/windows_uia.ps1`
- `autonomous_ai/supervisor.py`
- `autonomous_ai/__main__.py`
- `autonomous_ai/__init__.py`
- `autonomous_ai/dashboard.py`
- `autonomous_ai/dashboard_static/index.html`
- `autonomous_ai/dashboard_static/styles.css`
- `autonomous_ai/dashboard_static/app.js`
- `tests/test_observation_scope.py`
- `tests/test_observation_scope_dashboard_ui.cjs`
- `docs/project/INTERFACES.md`
- `docs/project/DASHBOARD_CONTROL_PLAN.md`
- `docs/project/STATUS.md`
- `docs/project/PRODUCT_STAGES.md`
- `docs/handoffs/m29-observation-scope-dashboard.md`

## Interface changes

- New durable state: `supervisor:observation-scope`, `supervisor:observation-scope-activity`, and `supervisor:observation-scope-receipt:<request_id>`.
- New Dashboard actions: `observation_scope_update` and `observation_scope_receipt_lookup`.
- Additive snapshot field: `lifecycle.supervisor.observation_scope`.
- `WindowsUIAObserver.observe_foreground` accepts optional `expected_identity`; existing callers remain compatible.
- Production `monitor` and `assistant-run` use the scope store; injected test observation sources remain unchanged.

## Verification

```text
python -m unittest tests.test_desktop tests.test_supervisor tests.test_supervisor_control tests.test_observation_scope tests.test_dashboard.DashboardTests.test_checked_supervisor_pause_resume_and_fixed_receipt_lookup -v
```

Result: 52/52 passed. The blocked-source case inspected minimal identity once and invoked UIA capture zero times. The allowed case passed the exact preflight identity into capture. The helper command includes expected PID/HWND/title digest and a changed result is rejected as `foreground_mismatch`.

```text
node --test tests/test_supervisor_controls_dashboard_ui.cjs tests/test_observation_scope_dashboard_ui.cjs
```

Result: 4/4 passed. `node --check autonomous_ai/dashboard_static/app.js`, Python compilation and scoped `git diff --check` also passed; only existing line-ending conversion warnings were reported.

The controller then ran the complete Dashboard module after the additive snapshot/action changes:

```text
python -m unittest tests.test_dashboard -q
```

Result: 46/46 passed in 33.757 seconds.

No process was listening on `127.0.0.1:8765`, so the controller started the standalone Dashboard only (PID 24968), without starting the model, autonomy lifecycle or UIA observer. A real loopback HTTP read confirmed the new scope editor is served, `lifecycle.supervisor.observation_scope` is present, and `observation_scope_receipt_lookup` is recognized. Production remained at the implicit historical policy `version=0`, `default_action=allow`, zero rules; the random receipt lookup returned not found and performed no scope mutation or screen capture.

## Known limits and cross-module impact

- No production scope policy was changed and no real foreground content was captured.
- Window-title matching necessarily reads the current title transiently before the UIA tree, but never persists that title. Application matching may fail closed for protected/elevated processes whose executable basename is unavailable.
- Rule matching is exact application basename or title substring only; regex, full paths, publisher identity and per-time schedules are intentionally absent.
- Existing historical policy is version 0/default allow until a user explicitly saves a policy. This preserves current behavior but is not a user-approved real acceptance.
- The Stage 4 continuity/scope item remains open until an active production observer runs under a user-selected policy, a denied real window produces no text capture, silence/resume is exercised, restart restores the policy, and a useful assistance task benefits from an allowed window.

## Recommended next step

Perform one bounded production acceptance using a harmless test window and a user-chosen deny rule, then restart `assistant-run` and verify the policy persists. After that, use one explicitly allowed window to improve a real read-only assistance task without enabling new desktop actions.
