# M35 native clipboard host wiring — implementation handoff

## Goal and scope

Expose the existing confirmed one-shot Windows clipboard workflow to the production unified host behind an explicit disabled-by-default CLI flag. This slice does not start the unified host and does not read or write the real clipboard.

## Modified files

- `autonomous_ai/__main__.py`
- `tests/test_autonomy_cli_injection.py`
- `tests/test_clipboard.py`
- `tests/test_clipboard_coordinator.py`
- `docs/project/M35_NATIVE_CLIPBOARD_WIRING_APPROVAL.md`
- `docs/project/INTERFACES.md`
- `docs/project/LOCAL_ASSISTANT_RUNBOOK.md`
- `docs/project/PRODUCT_STAGES.md`
- `docs/project/STATUS.md`
- `docs/handoffs/m35-native-clipboard-host-wiring.md`

## Interface change

`assistant-run --enable-native-clipboard` now selects `WindowsClipboardAdapter` and installs the existing `ClipboardBridge`/`ClipboardCoordinator` capability. The default is false. `assistant-run` without the flag, `autonomy-run`, and standalone `dashboard` still expose no clipboard capability. Native selection and injected test dependencies are rejected as an invalid combination.

The production coordinator is constructed on the scheduler actor with the lifecycle run ID and host generation, drained before/after goal dispatch and during scheduler waits, and unbound during scheduler teardown. Startup only selects/constructs the adapter wrapper; the Win32 boundary is constructed inside the adapter worker only after a separately confirmed coordinator claim.

## Verification

`python -m py_compile autonomous_ai/__main__.py` passed.

The first focused run exposed an existing calendar-dependent test defect: `tests/test_clipboard_coordinator.py` fixed its injected `NOW` at midnight on 2026-11-04 while the store's fresh-lease transaction compares against the real system clock. Five formerly valid cases became stale later that day before adapter invocation. The fixture now captures current UTC at module start while retaining injected coordinator time and relative lease durations.

After that correction:

```text
python -m unittest tests.test_autonomy_cli_injection tests.test_assistant_host tests.test_clipboard_bridge tests.test_clipboard_coordinator tests.test_clipboard_integration -q
Ran 33 tests in 3.415s — OK
```

No test selected or invoked the production adapter. Existing fake-adapter tests cover bridge/coordinator one-shot behavior, exact readback, budget use, plaintext exclusion, recovery and no replay.

The low-level focused suite additionally passed 24/24 tests, including a construction sentinel proving that creating the production wrapper does not construct the Win32 native boundary.

## Known limits and cross-module impact

This is production wiring, not live Windows acceptance. The current standalone Dashboard cannot be replaced by `assistant-run` on the same port without a separately approved graceful handoff. A real clipboard acceptance still requires an exact goal/text/digest preview, explicit non-sensitive attestation, user confirmation, one native invocation, independent readback, restart/no-replay inspection and privacy scan. Stage 2's real-application checkbox remains open.

Controller usability audit found one additional entry gap after implementation: the original coordinator accepted only an already `in_progress`, tool-budgeted `user_task` goal while the fake end-to-end test directly seeded that state. M37 subsequently closes this gap with a dedicated paused action goal, preview lease, atomic confirmation/budget transition and terminal goal handling; see [M37 handoff](m37-clipboard-action-goal.md). M35 alone remains only the native wiring slice.

The separate M23 file-summary workflow also remains at its explicit local-model-read gate. The controller restored the loopback Qwen service as PID 24000 and verified its unique model identity, but sent no source body.

## Recommended next step

First complete the already-staged M23 summary after explicit source-read authorization, or perform a controlled standalone-Dashboard-to-`assistant-run --enable-native-clipboard --no-observation` handoff and request a separate exact clipboard write approval for a harmless synthetic string under M37.

