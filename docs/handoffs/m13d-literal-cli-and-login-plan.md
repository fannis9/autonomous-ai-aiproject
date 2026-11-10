# Handoff: M13d literal CLI and Windows logon plan

- Date: 2026-10-29
- Owner/module: 02 runtime/persistence coordination; cross-module plan
- Status: proposed plan written; no implementation authorized or performed

## Goal and scope

Separate the remaining M13d work into (A) literal `python -m autonomous_ai autonomy-run` two-process recovery and (B) Windows logon startup, stop, rollback, and deployment validation. The plan records current evidence, the injection-seam blocker, acceptance boundaries, and controller decisions needed before either implementation track.

## Modified files

- `docs/project/M13D_LITERAL_CLI_AND_LOGIN_PLAN.md`
- `docs/handoffs/m13d-literal-cli-and-login-plan.md`

No implementation, tests, shared interface record, status, or acceptance document was modified.

## Interface changes

None. A possible fixed synthetic module-entrypoint selector is only a proposal; it changes the CLI surface and requires controller approval and affected owner review before implementation. Windows deployment interfaces likewise need a separate approved proposal.

## Evidence and verification

Read the repository `AGENTS.md`, current `git status`, `STATUS.md`, `PROJECT_PLAN.md`, `M13_LIFECYCLE_ACCEPTANCE.md`, `INTERFACES.md`, and the CLI recovery implementation and integration-review handoffs. Existing records report 143/143 full-suite tests and P8 8/8; the CLI recovery test passed 1/1 in 60.917 seconds and related tests 37/37. These are recorded evidence, not runs performed for this documentation task.

Planned task verification: `git diff --check`, full review of both changed files, and changed-path scope confirmation. No tests, evaluator, or deployment command is run.

## Known issues and non-claims

The current independent-process CLI test launches `python -m tests.fixtures.autonomy_cli_recovery_host` and invokes the production `main([...])` function with an injected bundle. It is not the literal `python -m autonomous_ai autonomy-run` entrypoint. Current module invocation constructs real-capable UIA/model/runtime-tool/HTTP-probe collaborators; no safe literal-invocation injection selector is approved. Windows logon startup/deployment is also unverified. This handoff is planning only and does not close M13d.

## Cross-module impact

Track A potentially changes the CLI and safety boundary, involving owners 02, 04, 05, 06, and 08. Track B potentially affects deployment, configuration, lifecycle and operator controls. Both require separate implementation tasks after approval; neither edits those interfaces in this task.

## Decisions needing controller approval

1. For Track A, choose between approving a fixed, in-package, no-I/O test mode on the module CLI (with explicit safety constraints) or relaxing the literal-entrypoint acceptance target. If the exact bare command is mandatory, require a concrete reviewed mechanism before work starts.
2. Approve Track A implementation only after reviewing the seam proposal and owner feedback.
3. Approve a separate Windows startup/deployment design and isolated acceptance environment before Track B implementation or system configuration changes.

## Recommended next step

Controller decision on Track A seam and acceptance target. Once decided, assign one bounded implementation task to owner 02 with the approved file list and affected-owner review. Keep Windows logon/deployment as a later independent task.
