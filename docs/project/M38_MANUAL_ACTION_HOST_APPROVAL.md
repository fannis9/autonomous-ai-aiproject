# M38 — manual-action-only unified host approval

Date: 2026-11-04. Status: approved, implemented and tested without a production launch or native clipboard access.

## Product goal

Permit the unified Dashboard host to service narrowly exposed, explicitly confirmed manual capabilities without also constructing the generic goal runtime or automatically advancing any durable goal. This is the deployment profile needed for the first controlled native-clipboard acceptance.

## Closed interface

`assistant-run --manual-actions-only` selects scheduler scope `manual_actions_only`. The scheduler still owns its normal lease, lifecycle identity, run/control state and cooperative sleep hook, but `_select_runnable` returns no goal. Pending, in-progress, waiting, due, failed, paused and confirmation-gated goals are not dispatched, woken, reproposed or otherwise mutated by this host.

The host does not construct its scheduled-goal runner, `AgentRuntime`, runtime planner/observer/tools, note workflow runner, memory/skill retrieval path or idle reflection engine. It retains the lifecycle, Dashboard, model-health guardian, reminder worker and any separately enabled manual capability bridge. `--no-observation` remains an independent flag and should be combined with this profile when foreground observation is not wanted.

## Safety and acceptance boundary

This flag grants no capability. Native clipboard remains separately gated by `--enable-native-clipboard`, full preview, non-sensitive attestation, one-shot confirmation, budget/lease binding, exact readback and no-replay rules. Ordinary `assistant-run`, `autonomy-run` and `scheduler-run` behavior remains unchanged.

Automated verification may use fake collaborators only. M38 does not authorize stopping the existing Dashboard, launching the production host or accessing the native clipboard; those require a separate, exact live-acceptance handoff.
