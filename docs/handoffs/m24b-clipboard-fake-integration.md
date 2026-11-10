# M24B Phase 2C fake integration acceptance

- Date: 2026-11-04 (Asia/Shanghai)
- Scope: new `tests/test_clipboard_integration.py`, this handoff, and one minimal bridge capability compatibility fix.
- No schema or Dashboard route changes were made in this phase.

## Acceptance path

The focused unittest starts a real `AssistantApplication` with a real `DashboardServerHandle` on a reserved local port. Its autonomy runner opens the SQLiteStore and constructs the `PersistentGoalScheduler` and `ClipboardCoordinator` on the same actor thread, binds the `ClipboardBridge`, and services mailbox messages through the scheduler's cooperative sleep and runner. The Dashboard receives the host capability through its pre-start setter. A local authenticated HTTP client posts proposal, confirmation and status requests to the actual clipboard routes.

The test asserts the proposal response contains the complete sentinel preview; confirmation/status responses contain metadata only; verified status is returned; the goal tool budget increments once; the recording fake adapter is called once despite repeated confirmation and lookup; persisted states/events and the HTTP snapshot exclude the sentinel; and host shutdown revokes the bridge before Dashboard shutdown/drain. The test injects only a recording fake and does not construct or call Windows clipboard code.

## Defect found and fix

The bridge returned a callable capability object, while `DashboardService.valid_clipboard_capability` accepts a `Mapping` with exactly `propose`, `confirm` and `status` callable entries. The real `DashboardServerHandle` rejected bridge installation. `ClipboardCapability` now implements the immutable Mapping interface while retaining its typed methods; the end-to-end test verifies the actual Dashboard handle accepts and uses it.

## Verification

- `python -m unittest tests.test_clipboard_integration -v`: **1 test passed**.
- `py_compile` passed for the focused integration test and bridge.
- No native adapter constructor/reference appears in the integration test.
- No live Windows clipboard operation was performed.
