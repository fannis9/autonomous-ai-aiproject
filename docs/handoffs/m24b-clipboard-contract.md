# M24B Clipboard Set — minimal fixed contract

Date: 2026-11-03 (Asia/Shanghai)
Status: Contract design and Windows feasibility/security preflight approved; code implementation and live clipboard access/write are not approved. This handoff defines the proposed fixed contract for controller review; it does not authorize shared-interface changes.

## Scope

One user-requested, one-shot write of one explicitly supplied short, non-sensitive plain-text string to the current Windows clipboard, followed by an independent readback and exact comparison. This is a global clipboard mutation that replaces the prior contents and makes the new text available to other local applications. No existing clipboard read, backup/restore, monitoring/history, paste, keystroke, application targeting, file/image/HTML/rich formats, model-selected content, retry or automatic replay is included.

## Input, normalization and preview

The request contains exactly `request_id` (canonical lowercase UUID), fixed `operation="clipboard_set_text"`, and `text` (string). Accept 1–2,000 Unicode scalar values after canonical line-ending conversion; reject empty, NUL, malformed/unpaired surrogates, and Unicode control characters (General Category `Cc`) other than CR, LF and TAB. Reject HTML/rich content and every non-string or extra field. No Unicode NFC/NFKC normalization, whitespace trimming, BOM insertion, locale conversion or silent truncation occurs.

Canonical line endings are defined before preview/confirmation: replace each CRLF pair with one LF, then replace any remaining CR with LF, then encode that logical text as strict UTF-8 without BOM. The clipboard protocol representation converts each LF to CRLF; all other Unicode scalar values and TAB are unchanged. The complete preview displays the exact logical text the user supplied after only this line-ending canonicalization, and explicitly labels the clipboard line-ending representation as CRLF. Character count is Unicode scalar count of canonical logical text; byte count and SHA-256 are over canonical UTF-8 bytes without BOM. The confirmation binds this canonical body and the resulting UTF-16 clipboard representation. If Windows feasibility preflight finds this conversion/readback model cannot be guaranteed on target APIs, stop and return to controller rather than silently choose another normalization.

The confirmation screen must show the entire canonical text, exact character/UTF-8 byte counts and SHA-256, the operation, and a prominent warning: this will replace the current clipboard value globally, other local applications may observe the new text, and the previous value will not be saved or restored. Require a separate user attestation that the text is non-sensitive; the UI must not infer sensitivity from a model. This contract rejects passwords, API keys, authentication codes, and financial/medical/legal identifiers by user attestation policy; if the user cannot attest, do not offer the action.

## Confirmation binding and volatility

Each fresh proposal binds `request_id`, action/goal IDs, fixed operation, canonical text SHA-256 and scalar/byte lengths, CRLF protocol encoding, lifecycle/scheduler run-owner-parent snapshots, confirmation expiry, and the non-sensitive attestation. The user confirms the complete preview once. Any text edit, new request, target/runtime binding change, expiry, or restart invalidates the confirmation. A consumed/claimed confirmation cannot be reused; duplicate requests with changed content conflict.

Plaintext exists only in the active process's volatile memory and the live clipboard. Do not put it in SQLite/state/events/receipts/logs/dashboard snapshots, command lines, environment variables, temporary files, crash diagnostics, exception text, helper stdout or helper stderr. The helper receives only the bounded request body over a private IPC channel (proposed stdin; **05 must verify the concrete mechanism**) and returns a fixed result envelope without raw content. The active authenticated response may show the confirmed text/result for this request only with no-store semantics. If exact body parameters are lost on restart, they are not recovered from hashes or reconstructed.

Durable evidence contains only request/action/goal IDs, fixed operation/status/error codes, content SHA-256 and scalar/byte counts, attempt count, confirmation/prepare/write/readback timestamps, and fixed verification outcome. Never read or persist the prior clipboard content.

## Write and independent verification

After confirmation, revalidate the live lifecycle/scheduler binding and atomically consume the one-shot approval/claim. Immediately before the external clipboard call, persist a safe `prepared`/execution-start record coupled with the approval's non-replayable `executing` transition. Then perform exactly one fixed helper/API write of the canonical CRLF text as Windows `CF_UNICODETEXT` (or the exact fixed API proven by 05). Independently reopen/read the clipboard once within the same action and compare the logical text exactly.

For the proposed UTF-16 clipboard representation: encode canonical CRLF text as UTF-16LE, append exactly one UTF-16 NUL terminator as required by `CF_UNICODETEXT`; the terminator is protocol framing, not logical content or digest input. On readback, require valid UTF-16LE, exactly one final terminator, no embedded NUL, strip only that final terminator, and compare the remaining UTF-16 code units exactly with the bytes sent. No line-ending normalization or lossy decode occurs on readback. This framing rule and exact API behavior remain subject to 05's Windows preflight.

Only exact independent readback yields `verified`. Any mismatch, open/lock failure, malformed response, timeout, cancellation after the write may have begun, or ambiguous helper outcome is `uncertain`: clipboard may already have changed. Do not retry, restore old content, or replay after process restart. A fresh user request and confirmation is required for any new attempt, including when the write outcome is uncertain. If cancellation/stop/lease loss is proven before the external write call begins, mark pre-execution `unexecutable` and perform zero clipboard calls.

## Lifecycle, budget and permissions

This is an external write effect and consumes exactly one goal tool-call budget immediately before beginning the clipboard write, after fresh confirmation and lifecycle/scheduler checks. The independent readback is part of the same one-shot effect and consumes no second call. No budget is reserved while the user reviews the preview. If budget is exhausted before write, invalidate the claim and do not invoke the helper. No M24B action may call `desktop_set_value`, reuse its ValuePattern write helper, launch apps, send input, paste into a target, or change goal/tool permissions. The clipboard capability is limited to this one fixed write/readback operation and is not a general desktop write grant.

Pause/stop, cancellation, deadline or lease loss before the clipboard write means no external call. Once write may have started, stop/timeout leaves the action uncertain; lifecycle shutdown must not cause automatic replay. The helper must be bounded, same-user local, fixed-path/protocol and free of command-shell interpolation; no network, proxy, model, retry or alternate-format fallback.

## Fixed state and error vocabulary

- `pending_confirmation`: preview prepared; no clipboard API called.
- `unexecutable`: expiry, denial, budget/lifecycle/lease/confirmation mismatch proven before write; zero clipboard call.
- `prepared`: durable one-shot write intent immediately before helper invocation; after restart it is treated as uncertain unless a verified completion receipt exists.
- `verified`: helper write and independent exact readback both succeeded once.
- `uncertain`: write may have occurred but exact verified readback was not durably recorded; terminal for automatic execution and no replay.
- `denied` / `expired`: no write occurred; no content persisted.

Expose only closed error codes such as `clipboard_busy`, `clipboard_unavailable`, `clipboard_write_failed`, `clipboard_readback_failed`, `clipboard_readback_mismatch`, `clipboard_timeout`, `clipboard_cancelled_before_write`, `clipboard_invalid_response`, `clipboard_budget_exhausted`, and `clipboard_binding_stale`. 05/08 may propose additions during preflight, but arbitrary OS/helper text never crosses into durable/public state.

## Windows preflight fields still to measure

05 must establish before implementation contract freeze: (1) supported Windows API and required STA/thread affinity; (2) exact `CF_UNICODETEXT` CRLF/NUL and strict readback behavior on supported Windows builds; (3) clipboard contention/open retry behavior and a hard monotonic deadline without retrying a possibly completed write; (4) helper IPC framing and maximum request/response bytes (request bound from 2,000 scalars but UTF-8 can require 8,000 bytes, plus envelope; set a measured cap); (5) cancellation/shutdown behavior at each point before and after `OpenClipboard`/`SetClipboardData`; (6) whether Windows clipboard virtualization/delayed rendering or external clipboard managers can make readback ambiguous; (7) fixed error mapping for access denied, busy, timeout and malformed readback. Preflight uses disposable adapters/documented API analysis only and must not access the live clipboard.

## Ownership and approval boundary

01 owns this contract text. 05 owns the no-live-data Windows helper/API feasibility preflight. 08 owns privacy/security and minimum focused test-matrix review. 02 owns any later runtime/action-budget/approval integration after the exact helper seam is stable. Controller must separately approve implementation after reviewing the three handoffs named in `M24B_CLIPBOARD_SET_APPROVAL.md`; live clipboard read/write requires a later explicit acceptance authorization. No code, route, projection allowlist, persistence schema or live clipboard operation is approved here.

## Handoff summary

Goal: define the fixed request, confirmation, privacy, line-ending/UTF-8, write/readback, lifecycle/budget and uncertain/no-replay semantics for one clipboard text action. Modified file: `docs/handoffs/m24b-clipboard-contract.md` only. Interface changes: none; implementation and live clipboard access remain unapproved. Verification: read-only review of `AGENTS.md`, M24B approval, and current approval/projection/runtime/Dashboard contracts; no tests, service, helper, or clipboard access. Known limits: exact Windows API/STA/contention/IPC/framing semantics await 05 preflight. Cross-module impact if implemented: 01/02/05/08. Decision needed: review 05 preflight and 08 security review, then separately approve implementation. Recommended next step: 05 performs the bounded no-live-clipboard feasibility preflight.
