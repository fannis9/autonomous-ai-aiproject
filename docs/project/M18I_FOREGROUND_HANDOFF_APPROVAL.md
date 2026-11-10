# M18I controller approval

Approved by Module 00 on 2026-11-02 for the existing desktop_set_value flow only.

The runtime will claim an approved action once, then optionally call WindowsSetValueTool.wait_for_target(arguments, *, timeout_seconds, cancel_check) before reserving a tool call and before begin_execution. The method returns True only when the approved fingerprint is the current foreground; returns False on a bounded timeout; cancellation raises a safe fixed-code error or returns False. Maximum wait is 20 seconds with short bounded polls. The caller continuously checks goal/control/deadline/runtime and the proposal's lifecycle/scheduler binding. It writes a safe waiting_for_target checkpoint/event containing action/goal/tool IDs and hashes only. It retains the exact arguments exclusively in the existing volatile vault.

No helper execution, window activation or write occurs while waiting. Any proven pre-execution failure invalidates the claim as existing unexecutable, without consuming the tool budget, and requires a fresh proposal/approval. Any exception after begin_execution remains uncertain and unreplayed. Final begin_execution and the helper's fingerprint/unique selector checks remain mandatory. No automatic retry of the earlier uncertain action is approved.

Desktop may add closed error codes with a bounded versioned helper envelope; arbitrary stderr/exception text must never reach persistence or status. Success evidence remains action ID, verified flag, value digest/length, and capture timestamp. Legacy success fixtures may be supported, but malformed output fails closed. Failure categories never authorize retry.

Dashboard may expose a bounded safe active-action projection (IDs, tool, fixed status/error code, timestamps and approved fingerprint) to explain waiting and request the user to bring the target window foreground. The inline confirmation remains required. It must present the execution result, including uncertain/manual review, separately from the durable decision receipt.

File ownership: 02 owns runtime.py/action_approval.py and their tests plus INTERFACES.md; 05 owns desktop.py/windows_uia_action.ps1 and desktop tests; 09 owns dashboard.py/dashboard_static and Dashboard/UI tests. Each writes its own handoff. No other module edits these files concurrently.

Acceptance: matching target yields at most one helper call; timeout/stop/lease loss before execution yields none; switch after wait is rejected by final helper check; repeated approvals/claims cannot replay; safe error codes and hashes only; new real WPF run requires fresh explicit confirmation. This is implementation approval, not completion evidence.
