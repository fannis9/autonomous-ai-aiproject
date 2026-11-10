# M41 Cua Driver set_value — implementation handoff

## Result

The existing approved `desktop_set_value` contract can now use Cua Driver's snapshot-bound native element token instead of the bespoke PowerShell action helper. It is disabled by default and requires a dedicated action daemon socket so continuous observation cannot invalidate a pending action's token.

The pre-existing explicit CLI entry points are also wired to the same backend. `observe-foreground --confirm-readonly` returns the action daemon's fresh eligible token, and `desktop-set-value --confirm-action` consumes that exact token through the Cua adapter. This gives the controlled fixture a model-free acceptance path and does not require replacing or stopping the standalone Dashboard.

## Modified files

- `autonomous_ai/cua_driver.py`
- `autonomous_ai/config.py`
- `autonomous_ai/__main__.py`
- `autonomous_ai/synthetic_acceptance.py`
- `config/cua-driver-set-value-policy.yaml`
- `tests/test_cua_driver.py`
- `tests/test_config.py`
- M41 approval, interface, runbook, status, stage and upstream-reuse documents

## Contract

Action-mode observations expose only complete native enabled `Edit` rows with `set_value` and a fresh `element_token`; normal M40 observation still exposes no legacy action targets. `CuaDriverSetValueTool` reuses the existing action name, validation, safe projection, durable prepare/result/uncertain records and recovery behavior. Its adapter checks the foreground fingerprint, sends one background `set_value`, then calls `verify_state` with the exact PID/HWND and an `Edit` value predicate. Only stable `satisfied` evidence is accepted. Unknown, multi-match, stale-token, interruption, protocol or readback failure never becomes success and is not automatically retried.

The action socket is separate because upstream `SnapshotStore` replaces the current accessibility snapshot per PID/window across sessions. Rebinding a stale token was intentionally not implemented.

## Verification and limits

The focused gate covers default-off/distinct-socket configuration, strict native target projection, exact action/verification payloads, satisfied readback, unknown/multi-match refusal, existing observer failures and construction-time runtime backend selection. It uses fake process results; no Cua daemon or real window was touched.

The release CLI output assumption was checked against Cua Driver 0.38.0 source at commit `85e2b1318bd77ccf3cfa88ccdf875a4bb7eaed19`. Its daemon-backed `call` path extracts `result.structuredContent` and prints that object directly as pretty JSON; it does not print an outer MCP result envelope. The adapter's direct reads of `tree_markdown`, `elements` and verification fields therefore match the pinned binary's source contract. This was a source review only, not a live content call.

Cua 0.38.0 does not expose Windows `IsPassword` in `WindowElement`, so general application action use is not approved. The first live acceptance must use a controlled non-sensitive test window. The YAML policy constrains tool names and top-level arguments; `verify_state.expect` remains a read-only nested predicate supplied by the fixed adapter and is not deeply expressible in the upstream YAML constraint format.

## Next step

Start a dedicated action daemon only after explicit approval, select the controlled test window, create one bounded goal and complete a single action through the existing confirmation UI. Record verified readback and restart/no-replay evidence before widening target scope.
