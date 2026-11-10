# M18B action approval implementation handoff

Date: 2026-11-02

## Delivered scope

Implemented the bounded core action approval domain seam in `autonomous_ai/action_approval.py` and wired it to production scheduler-created runtimes. A proposal atomically binds the goal ID/version/status, action ID, tool name, canonical argument SHA-256, and proposal-time lifecycle/scheduler run-owner-parent identity. The only admitted tool is `desktop_set_value`, and its `approval_safe_projection()` supplies the bounded durable summary. Raw tool arguments and the original tool instance remain only in the live scheduler process memory.

Approve and deny require a canonical lowercase UUID and exact binding. The transaction rechecks the goal, lifecycle and scheduler controls, and both unexpired leases while writing proposal decision, goal transition, receipt, and event. Duplicate identical requests replay; changed payloads conflict. Approval makes the goal runnable, but the next run enters a dedicated continuation that does not observe or plan. It claims the action once and checks the binding and live leases again at the final execution gate before invoking the retained tool with the retained arguments.

Denial cancels without execution. Missing in-memory parameters invalidate the approval and require a later fresh proposal. A claimed/executing action lost across interruption becomes uncertain and is never automatically replayed or re-proposed. This work adds no Dashboard/API surface and no database schema migration. `INTERFACES.md` records the domain and persistence contract.

After successful tool verification, `mark_execution_verified(action_id, result_sha256)` atomically changes the proposal from `executing` to terminal `verified`; only after that write succeeds does it release the in-memory tool/argument entry. The durable event carries the result digest but no result body or arguments. If the consume write fails after the tool may have acted, runtime takes the conservative uncertain/manual-review path and never makes the action eligible for a fresh proposal.

## Focused verification

Focused command: `python -m unittest tests.test_action_approval tests.test_runtime tests.test_scheduler tests.test_store -v` (repository Python interpreter). Result: 48/48 tests passed in 2.865s. `py_compile` also passed for the changed Python modules and focused test files. The full suite was not run.

## Remaining boundary

The durable projection is only the reviewed `desktop_set_value` safe projection. Other tools fail closed until they expose an explicitly reviewed safe projection and are separately admitted. `prepared`/`uncertain` recovery and manual review remain the existing separate recovery path.
