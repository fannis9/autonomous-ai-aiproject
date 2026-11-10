# Repository collaboration rules

## Independent development resumed (2026-11-02)

After preserving a reference snapshot, the user explicitly requested continuing this original `aiproject` independently. This chat controls this repository only. `E:\codexworkspace\desktop-assistant` has its own controller; do not edit its code, configuration or services from tasks here. Preserve the earlier snapshot and unresolved actions; resuming development never authorizes replay of an uncertain action. The reference-baseline document records historical preservation, not a current development freeze.

## Sources of truth

- The checked-in code, current tests, README, accepted ADRs, and project documents are authoritative. Chat summaries are context only.
- Describe capabilities as implemented, prototype/partially validated, or planned. Cite the relevant code, tests, and acceptance records. A test passing proves only the behavior and fixture it exercises.
- Keep v0.1.0 freeze facts separate from v0.2 work in progress.

## Protect existing work

- Before every task, inspect `git status` and applicable `AGENTS.md` files.
- Preserve all pre-existing staged, unstaged, and untracked user work. Do not reset, clean, overwrite, or reorganize it.
- Modify only task-authorized files. If a needed change crosses that boundary, make a proposal and wait for the project controller's approval.

## Interfaces and module boundaries

- Each delegated task must be one bounded, independently reviewable engineering task.
- Do not change another module's public interface or persistence semantics without a written proposal and explicit controller approval.
- Record interface changes in `docs/project/INTERFACES.md` and update affected module/handoff documentation in the same approved task.
- Dependency direction is toward foundational contracts and persistence; avoid circular imports and hidden authority paths.

## Safety and privacy

- Model output is untrusted input and never grants its own permissions.
- Desktop actions remain allowlisted, bounded, individually confirmed, independently verified, and unreplayed when uncertain.
- Persist only data allowed by the relevant contract. Do not expose raw observations, secrets, prompt/response bodies, or action values through status/dashboard surfaces unless an existing explicit contract permits it.
- Internal reflection cannot create tools, permissions, procedural skills, or principle changes. Auto-admitted internal goals remain read-only and budget-limited.

## Verification and handoff

- Run only checks required by the task and report the exact commands and outcomes. Do not claim tests were run when they were not.
- For documentation-only work, use `git diff --check`, review the full final diff, and confirm changed paths are within the authorized scope; do not run the full suite unless requested.
- Every task handoff must include: goal/scope, modified files, interface changes, actual verification, known issues, cross-module impact, decisions needing approval, recommended next step, and a saveable summary under `docs/handoffs/`.
- Report completion for the assigned module only; do not imply the entire project is complete.
