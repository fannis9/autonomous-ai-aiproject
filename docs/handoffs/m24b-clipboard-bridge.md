# M24B Phase 2B runtime/host bridge handoff

- Date: 2026-11-04 (Asia/Shanghai)
- Scope: `clipboard_bridge.py`, `assistant_host.py`, `__main__.py`, focused bridge/host/CLI tests and this handoff.
- Persistence/schema, `dashboard.py` and static assets, and `clipboard.py` were not changed.

## Implementation

`ClipboardBridge` provides an immutable `ClipboardCapability` with `propose`, `confirm` and `status` methods that accept/return the frozen DTOs from `clipboard_coordinator.py`. Calls enter a single bounded mailbox slot; a second queued or active request gets a fixed `clipboard_busy`. Calls use a fixed maximum wait and return a fixed timeout code. Message representations hide arguments/results, and caught exception messages are never forwarded.

The scheduler worker creates the coordinator and injected adapter on its SQLite-owning thread, binds the bridge there, and services it during scheduler cooperative sleep and around goal dispatch. The coordinator and bridge share the private host generation gate so revocation is serialized with proposal/status persistence and the coordinator's prepared transaction. The gate is released before adapter execution. An optional `clipboard_fake_adapter_factory` on programmatic test dependencies is the sole activation switch; it is used only for `assistant-run`. Normal `assistant-run`, `autonomy-run`, and standalone commands do not construct a clipboard bridge or adapter.

`AssistantApplication` accepts an optional bridge and installs its capability only through a Dashboard handle's optional `set_clipboard_capability` hook. Shutdown revokes the bridge first, then closes Dashboard admission and drains handlers, then signals/joins autonomy. Existing Dashboard handles do not implement this hook and `dashboard.py` was intentionally left unchanged, so this phase supplies the host bridge seam without adding HTTP routes or UI behavior.

## Verification

- `python -m unittest tests.test_clipboard_bridge tests.test_assistant_host tests.test_autonomy_cli_injection -v`: **21 tests passed**.
- `py_compile` passed for bridge, coordinator, host, CLI and focused tests.
- Static scan found no `WindowsClipboardAdapter` construction or `_WindowsClipboardNative` reference in bridge/host/CLI files.
- Static plaintext scan found no sentinel/body logging or exception formatting in bridge code.
- A blocking fake-adapter test confirms host revocation can acquire the generation gate while adapter work is running, proving that the gate is released before the adapter call.
- `git diff --check` passed for the authorized paths.
- The earlier Phase 2A focused tests were not rerun in this Phase 2B slice.

## Boundaries

The test adapter factory is programmatic injection only. It is not selected by CLI arguments or environment variables. No default/native clipboard adapter is constructed, and no live clipboard read/write was performed. Dashboard HTTP integration remains disabled until a separately authorized Dashboard change consumes the capability hook.
