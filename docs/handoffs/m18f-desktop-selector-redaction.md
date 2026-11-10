# Handoff: M18F desktop selector redaction

- Date: 2026-11-02
- Owner/module: 05 — Computer control
- Status: delivered

## Goal and scope

Remove raw UIA `automation_id` from durable desktop prepared-action state and events. Verify that synthetic selector, accessible-name and action-value sentinels do not appear in action state or related event payloads. Preserve execution and recovery behavior.

## Modified files

- `autonomous_ai/desktop.py`
- `tests/test_desktop.py`
- `docs/handoffs/m18f-desktop-selector-redaction.md`

## Interface changes

No execution interface changes. `desktop_action:*` state and `desktop.action_prepared` payload now store `automation_id_sha256` instead of raw `automation_id`; both retain the approved window fingerprint, `name_sha256`, value length/hash, action identity, status and operation metadata. Raw name and value remain absent.

## Verification performed

- `python -m unittest tests.test_desktop -v` using the configured bundled Python — **PASS**, 17 tests.
- `python -m py_compile autonomous_ai/desktop.py tests/test_desktop.py` — **PASS**.
- `git diff --check` — **PASS**, exit code 0. Git reported LF-to-CRLF normalization warnings for existing working-tree files; no whitespace errors.
- No service was started and no desktop action was performed.

Tests scan prepared, verified, uncertain and manually reviewed action state/event data for synthetic automation ID, accessible name and value sentinels. They also assert the new selector hash field and absence of the raw selector key. A legacy prepared record containing the old raw selector field is treated as unknown by `recover_action`; the recovery method does not reconstruct arguments or invoke the adapter.

## Known issues and limitations

- Existing databases may retain raw automation IDs in historical `desktop_action:*` state and `desktop.action_prepared` events. This fix prevents new writes; it does not migrate or erase prior records.
- A legacy prepared/uncertain operation cannot be resumed from the hash. It remains fail-closed and requires existing manual inspection/review behavior; the hash cannot recreate the selector.
- Verification is focused unit-test evidence. No real UIA operation was run.

## Cross-module impact

The desktop execution request and UIA selector matching are unchanged. Recovery still relies on the independent `desktop_action:*` result state, not persisted selector data. The safe approval projection remains unchanged.

## Decisions requiring approval

None for this storage redaction fix. Historical-data migration, if desired, requires a separate retention/migration decision.

## Recommended next step

Have Module 08 review the exact state/event privacy assertions and confirm downstream status surfaces continue to avoid exposing historical raw selector fields. Consider a separately approved migration only if existing retained records must be scrubbed.
