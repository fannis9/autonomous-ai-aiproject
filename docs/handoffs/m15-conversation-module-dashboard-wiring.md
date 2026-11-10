# M15-1b conversation module Dashboard wiring handoff

## Goal and scope

Wired the existing `LocalConversationService` through the fixed `ModuleHost` and its built-in `ConversationModule`. The Dashboard retains the direct conversation route service only after construct, start, and health all succeed. Any raised exception or unsuccessful transition fails closed, shuts down the host if it exists, closes the service if it exists, clears references, and leaves other Dashboard snapshot functions available. No route, authentication, request, transport, session, or snapshot field semantics changed.

## Modified files

- `autonomous_ai/dashboard.py`
- `tests/test_dashboard.py`
- `docs/handoffs/m15-conversation-module-dashboard-wiring.md`

## Interface changes

No public interface/schema changes. The existing catalog's `enabled` value now reflects successful host wiring; readiness still uses only the already-read lifecycle status. Dashboard close atomically takes and clears references, invokes `ModuleHost.shutdown()` first to revoke bindings, then closes the conversation service. Repeated close calls are no-ops.

## Verification

- `python -m py_compile autonomous_ai/dashboard.py tests/test_dashboard.py autonomous_ai/module_host.py autonomous_ai/builtin_modules/conversation.py` — passed.
- `python -m unittest tests.test_dashboard tests.test_module_host` — 45 tests passed.
- `git diff --check` — passed; Git printed line-ending conversion warnings for pre-existing workspace files, with no whitespace errors.

No full suite was run.

## Known issues

The visible `available` readiness remains a lifecycle-status projection and is not an authorization result. Existing conversation routes continue their own checks. Failed initialization intentionally does not expose host error codes or exception bodies through the Dashboard.

## Cross-module impact

Uses the existing fixed `ModuleHost`/`ConversationModule` contract and revocable service binding. No changes to ModuleHost, ConversationModule, persistence, or other service lifecycle behavior.

## Decisions needing approval

None for the authorized Dashboard wiring task.

## Recommended next step

Review the focused diff and run future M15 integration work against this fixed composition seam.

## Saveable summary

Dashboard conversation is now enabled only after the existing local service passes fixed ModuleHost construction, start, and health. Startup failures clean up host/service, preserve unrelated status reporting, and reveal no exception text. Close revokes the module binding before closing the service and is idempotent.
