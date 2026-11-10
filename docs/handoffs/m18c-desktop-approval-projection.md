# Handoff: M18C-05 transient desktop approval projection

- Date: 2026-11-02
- Owner/module: 05 — Computer control
- Status: delivered

## Goal and scope

Expose a narrowly bounded set of currently actionable foreground Edit selectors to the existing planner observation, without persisting observation content, and provide an explicit redacted projection for pending desktop action approval. No runtime, scheduler, Dashboard, UIA helper script, or public planner protocol was changed.

## Modified files

- `autonomous_ai/desktop.py`
- `tests/test_desktop.py`
- `docs/handoffs/m18c-desktop-approval-projection.md`

## Interface changes

- `WindowsRuntimeObserver.observe(...)` still returns `(source, observation_text)`. `source` already carries `windows_uia:<window_fingerprint>`. The transient observation text now appends a JSON section with `schema_version=1`, the same `window_fingerprint`, and `eligible_edit_controls` containing only unique, enabled, non-password controls whose UIA type is exactly `ControlType.Edit` and whose selector fields fit the 256-character limit. Selector text is single-line normalized; Unicode control/format characters are replaced with spaces. At most 12 selectors and at most 2048 characters of JSON metadata are exposed. Duplicate exact normalized selectors are omitted. The model still receives observation text only for its current inference.
- `WindowsSetValueTool.approval_safe_projection(arguments)` is the minimal compatible method name for 02/09 to call after producing a pending tool proposal. It first invokes the existing strict `validate_arguments` path, then returns exactly `schema_version`, `operation`, `window_fingerprint`, `automation_id_sha256`, `name_sha256`, `value_chars`, and `value_sha256`. It never returns the value, selector text, or unknown fields. The method only formats a safe proposal; it does not authorize or execute an action.
- Persistence remains unchanged: `record_observation` stores observation length/hash and metadata only, never observation text or the transient selector block.

## Verification performed

- `& 'C:\Users\Cypress\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe' -m unittest tests.test_desktop -v` — **PASS**, 16 tests.
- `& 'C:\Users\Cypress\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe' -m py_compile autonomous_ai/desktop.py tests/test_desktop.py` — **PASS**.
- `git diff --check` — **PASS**, exit code 0. Git printed LF-to-CRLF normalization warnings for existing working-tree files; no whitespace errors.

New tests confirm filtering, duplicate rejection, control-character normalization, metadata length bounds, no persistence of body/selector content, exact projection keys, redacted value, and strict rejection of unknown arguments.

## Known issues and limitations

- This work supplies proposal data only. It does not implement durable approval receipts, request/version/lease checks, one-shot resume, denial handling, or crash recovery. Those remain cross-module work requiring the approved 02/08 boundary.
- The 2048-character ceiling applies to the appended metadata JSON, not the observation body already handled by the existing observer bounds.
- A UIA provider may report control type or selectors differently; these are strict filters and incompatible elements are omitted. This does not establish arbitrary application compatibility.
- Control metadata and window fingerprint are transient model context, not persisted evidence; a future Dashboard must use the tool's safe projection and must not serialize planner arguments directly.

## Cross-module impact

No other module files changed. 02/09 can call `WindowsSetValueTool.approval_safe_projection(arguments)` for the allowlisted desktop tool. The runtime/planner observer signature remains compatible; the observation text is enriched with bounded metadata. The method must not be mistaken for an authorization check.

## Decisions requiring approval

None for this bounded module-local adapter. Any persistence of exact action arguments or new approval/resume semantics still requires the separate cross-module decision recorded in the M18A handoff.

## Recommended next step

02/09 should integrate only `approval_safe_projection` into its explicitly allowlisted pending-action view, test that no generic argument serialization path exists, and separately implement checked durable approval/one-shot claim only after the M18A persistence and lease policy is approved.
