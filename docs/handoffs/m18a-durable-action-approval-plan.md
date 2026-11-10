# Handoff: M18A durable pending-action approval seam

- Date: 2026-11-02
- Owner/module: 05 — Computer control (with 02 runtime/persistence, 06 scheduler/autonomy, 08 dashboard/safety)
- Status: proposal; implementation deferred pending cross-module approval

## Goal and scope

Define the minimum durable approval and resume protocol for runtime actions awaiting user confirmation. Review was read-only. No source, test, or Dashboard code was changed.

## Modified files

- `docs/handoffs/m18a-durable-action-approval-plan.md`

## Interface changes

None implemented. The proposed protocol adds durable action-approval state and checked Dashboard commands; those are cross-module interfaces and need explicit controller approval before implementation.

## Current behavior and evidence

- `AgentRuntime._run_owned` writes `runtime:<goal>.last_action` with `status=awaiting_confirmation`, an action ID, tool name and arguments hash, then transitions the goal to `AWAITING_CONFIRMATION` when no callback approves. A subsequent run returns `awaiting_confirmation`; it does not resume the proposal.
- `AWAITING_CONFIRMATION` is excluded from `PersistentGoalScheduler._select_runnable`; it is intentionally not resumed implicitly.
- `runtime.review_action` and `WindowsSetValueTool.review_action` cover only prepared/uncertain operations after execution began. They are unsuitable for granting pre-execution permission.
- The runtime checkpoint contains no action arguments. They are transient in the original planner result. Therefore approval after process restart cannot safely resume the same operation without a separately designed, privacy-reviewed pending-action payload or encrypted/otherwise protected argument storage. Hashes alone cannot reconstruct arguments.
- Dashboard currently exposes redacted runtime status and checked goal/lifecycle operations, but no pending action approval endpoint or view.
- SQLiteStore supports atomic `update_states_with_idempotent_event` with expected-state checks and an idempotency receipt, suitable as a basis for compare-and-set approval decisions.

## Proposed architecture/protocol

Keep action approval separate from desktop execution recovery. Introduce a dedicated durable approval record keyed by goal/action, plus an immutable request receipt. No approval decision may update `desktop_action:*`, call `review_action`, or treat an uncertain/prepared action as permission to replay.

1. **Proposal commit (02/runtime):** after allowlist lookup and `tool.validate_arguments`, canonicalize and hash the exact `(tool name, arguments)` tuple. Create a unique `action_id`; atomically checkpoint the proposal identity, argument digest, cycle, goal ID and expected goal version, and transition the goal to `AWAITING_CONFIRMATION`. The current runtime design persists only the hash. To support restart execution without replanning, store exact arguments in an access-restricted, versioned pending-action record only if the 02/05 privacy review accepts that risk; otherwise keep arguments in memory for a live approval only and require a new explicitly confirmed proposal after process loss. Never put argument values in events, dashboard status, logs, or receipts. The latter alternative does not satisfy durable restart resume, so it must not be claimed as such.

2. **Safe proposal view (05/08):** return only request ID, goal ID and version/status, action ID, allowlisted tool name, argument digest, cycle, and a tool-specific safe projection. The projection is produced by an explicit allowlisted projector, not generic serialization. For desktop `set_value`, show window fingerprint, selector identity, and value length/hash or a reviewed non-secret placeholder; never return the value. Unknown tools or arguments with no approved projector are not approvable through the dashboard.

3. **Checked decision request (08/02):** require exact fields: canonical one-shot `request_id`, `goal_id`, `expected_goal_version`, `action_id`, `arguments_sha256`, `expected_lifecycle_run_id`, `expected_lifecycle_lease_owner` (or an equally strong owner token), and `decision=approve|deny`. Bind the request fingerprint to every field. In one SQLite transaction, validate the current pending proposal and goal state/version, current lifecycle run and unexpired lease owner, and current pause/stop state; atomically consume the proposal and create the receipt. Repeated identical request IDs return the stored receipt; reuse with changed fields conflicts. Stale version, proposal, digest, lifecycle owner/run, expired lease, or non-running control fails without authorizing execution.

4. **One-shot resume (02/runtime/06):** a live scheduler owner polls or receives the durable approval receipt. Before any tool call it rechecks the current lifecycle control and parent lease, scheduler lease owner/run/parent link, goal version/status, action ID and arguments digest. It atomically claims the approved proposal as `executing` for the current scheduler/lifecycle owner and consumes the one-shot approval. It must use only the bound arguments already validated against the bound allowlisted tool; it must not invoke observer/planner or replace arguments. Denial transitions the goal to a non-runnable denied/cancelled state (or a dedicated terminal proposal state) and has zero tool calls.

5. **Crash and control rules:** a crash before claim leaves an unconsumed approval that can be claimed only by a valid active owner after all bindings are rechecked. A crash after claim or after execution begins is conservatively `uncertain`; no approval receipt can replay it. Resolve only through existing independent action verification or explicit human inspection/review, without replay. Pause/stop checked before claim wins and leaves no executable authorization; if pause/stop races after claim, the tool's cancellation check must observe it before side effect where possible, and any ambiguous outcome becomes uncertain. Never reactivate a consumed approval after lease takeover.

This requires an explicit lifecycle/scheduler-to-runtime ownership contract. The current runtime creates a per-goal lease owner internally, while the scheduler owns a distinct lease and passes only a stop callback to the runner. Do not approximate active-lifecycle binding by trusting a caller-supplied string; pass and verify a lease context backed by current durable state.

## Exact candidate files and tests

Implementation should be split into a bounded cross-module task after approval:

- `autonomous_ai/runtime.py`: proposal checkpointing, approval-claim validation, direct single-action resume without replanning, terminal denial, and uncertain-after-claim recovery.
- `autonomous_ai/goals.py`: checked goal-version/status transition and transactional approval receipt support, unless this is kept in a new persistence-domain module owned by 02. Avoid a broad public Goal API change without an interface proposal.
- `autonomous_ai/store.py`: only if existing atomic state/event/idempotency primitive cannot encode the needed multi-state compare-and-set; preserve schema migration and event semantics.
- `autonomous_ai/scheduler.py` plus the scheduler runner assembly in `autonomous_ai/__main__.py`: deliver approval only under the active scheduler and lifecycle lease context; no implicit resume of pending approvals.
- `autonomous_ai/dashboard.py`, `autonomous_ai/dashboard_static/*`: safe proposal presentation and exact checked approve/deny request. These are explicitly out of scope for the present task, but required for user approval.
- `tests/test_runtime.py`, `tests/test_goals.py` or new focused approval-store tests, `tests/test_scheduler.py`, `tests/test_dashboard.py`, and focused cross-process recovery tests under `tests/`.
- Update `docs/project/INTERFACES.md`, relevant module registry/plan, and the implementation handoff in the same approved task.

Required focused tests:

- Proposal display is allowlisted and redacted; a secret action value is absent from state/events/status/HTML/HTTP responses, including nested or unexpected arguments.
- Approve and deny require exact fields plus matching request ID, goal version/status, action ID, arguments digest and active lifecycle/scheduler owner/lease. Stale or mismatched fields produce no state authorization and no tool call.
- Duplicate identical approval request is idempotent and yields one durable decision; same request ID with any changed binding is rejected.
- Approval consumes exactly once; resumed action uses the saved bound arguments and tool without another observation/planning cycle. Changed planner output or substituted arguments cannot affect it.
- Denial never calls the tool and cannot be converted to approval by replay or request-ID reuse.
- Goal/lifecycle pause or stop before claim wins and causes zero tool calls; lease expiry/takeover invalidates an unclaimed owner-bound receipt or requires fresh checked claim under the new active owner, per the approved policy.
- Crash before claim, after claim but before the tool, during tool execution, and after side effect but before verification all fail closed. Once execution may have started, state becomes uncertain and neither restart nor repeated approval calls the tool again.
- Existing prepared/uncertain manual review remains a separate path and cannot create an approval receipt or replay permission.

## Known issues and limitations

- The user's requirements imply durable resume of exact arguments, while the existing privacy contract deliberately avoids persisting action values. This is an unresolved policy decision: durable exact resume needs protected persistence of arguments, while refusing to persist them means approval after restart must not resume the old action. A hash is not reversible.
- The precise meaning of “bound to active lifecycle/lease” needs controller approval: proposal-time lifecycle ID alone is insufficient if ownership has expired or changed. Claim-time checks must prove the owner is currently live.
- Atomic coordination of goal state, approval receipt, scheduler lease and lifecycle control may require a new SQLite transactional primitive or a carefully designed two-phase state machine; do not claim one-shot semantics until crash-window tests prove it.
- No tests were run for this read-only design review.

## Cross-module impact

Required: 02 runtime/persistence owns transactional state and checked request semantics; 05 owns the action proposal's safe projection and tool binding; 06 owns scheduler dispatch/lease integration; 08 owns Dashboard presentation, request validation and safety review. This is not implementable safely as a 05-only change.

## Decisions requiring approval

1. Whether exact action arguments may be persisted for restart-resumable approval, and under what at-rest protection/retention contract. If not approved, explicitly narrow the feature to live-process approval and require a fresh proposal after restart.
2. The lifecycle/scheduler lease context and takeover semantics for an approval that has been accepted but not yet claimed.
3. Whether denial is terminal for the goal or permits a newly planned proposal after an explicit user wake; denial must never authorize the denied action.

## Recommended next step

Controller should approve or reject the argument-persistence policy first. Then assign a single cross-module design/implementation task to 02/05/06/08 that defines the transactional state machine and request contract before Dashboard work. Do not start implementation from this module until that public interface and privacy decision are approved.

## Gate conclusion

**Proposal only; no implementation approved by this handoff.** The seam is cross-module and an isolated runtime-only implementation would not meet the required checked Dashboard request, durable owner binding, restart-resume or crash no-replay guarantees.
