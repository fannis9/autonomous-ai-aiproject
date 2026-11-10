# M40 — Cua Driver read-only observer approval

Date: 2026-11-04. Status: pinned upstream binary preflight and optional observer integration implemented; live window-content acceptance remains open.

## Approved scope

Reuse the MIT-licensed base Cua Driver 0.38.0 for native Windows accessibility observation instead of adding another bespoke UIA traversal. The first integration is observation-only: the project performs its existing minimal Win32 foreground identity read and observation-scope decision, then supplies only the approved PID/HWND to `get_window_state` with `include_screenshot:false`, `tree_format:both`, at most 500 elements and an 8-second UIA budget.

`AUTONOMOUS_AI_CUA_DRIVER_EXECUTABLE` enables this backend only for `monitor` and the supervisor child of `assistant-run`. `AUTONOMOUS_AI_CUA_DRIVER_SOCKET` may select a dedicated daemon pipe. Absence preserves the existing PowerShell UIA observer. Explicit `observe-foreground`, scheduler runtime observation and `desktop_set_value` remain on their existing implementation.

The dedicated upstream daemon must load `config/cua-driver-observe-only-policy.yaml`. That policy is deny-by-default and admits only a no-screenshot `get_window_state` call with the fixed bounds above. Cua telemetry must remain disabled. Do not install Cua Spaces, Bench, Computer History, recording, browser attachment or the optional perception extension.

The policy shape has been source-checked against the exact 0.38.0 release commit as well as the upstream permissions guide. This proves the declared typed constraints match the emitted request; it does not replace the still-open live-daemon policy-load and denial check.

## Excluded scope

M40 does not authorize starting a production daemon, reading a real window, taking a screenshot, calling a Cua action tool, changing foreground focus, or replacing the current durable confirmation/budget/receipt/no-replay boundaries. It does not parse Cua's Markdown into the legacy `automation_id+name` action selector. The adapter deliberately emits no legacy action controls.

## Next action contract

A later M41 native-action slice should use Cua's own fresh `snapshot_id/element_token` target, background delivery and `verify_state` postcondition rather than pretending the old selector contract is equivalent. It must still pass this project's explicit action proposal, exact user confirmation, durable prepared receipt, tool budget, uncertainty handling and no-replay gate. One harmless, independently readable action should be accepted before any broader action catalogue.
