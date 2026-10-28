# P7 Skill Learning and Controlled Improvement

Reviewed and exercised: 2026-10-28.

## Implemented contract

- Candidate skills are bounded declarative procedures, never executable code.
- Each proposal records applicability, known failure modes, and at least two existing evidence-event IDs.
- The current first skill family is intentionally narrow: safe edits to one foreground UIA `Edit` control. Its allowed steps cannot add tools or change permissions.
- Each held-out task runs once in a fresh temporary directory and receives only a JSON fixture and the candidate definition. It receives no desktop, project database, runtime tool registry, or candidate-code execution.
- Evaluation outcome, task-set hash, evidence references, versions, reviewer decision, and rollback are persisted in SQLite.
- Only an approved active version is included in the planner prompt. Prompted skills are explicitly untrusted procedural guidance and cannot grant permission, add tools, or change policy.
- Approval is a separate reviewer operation and is not performed by model output. Rejection and rollback require a reviewer and reason.

Implementation: `autonomous_ai/skills.py`, SQLite schema v3 in `autonomous_ai/store.py`, CLI `skill-propose`, `skill-evaluate`, `skill-approve`, `skill-reject`, `skill-rollback`, `skill-list`, and `ModelRuntimePlanner` integration. Tests verify evidence gates, isolation, held-out scoring, activation only after approval, and rollback.

## Real evidence-backed candidate run

The CLI demonstration used two sanitized event references from earlier verified P5/P6 UIA runs. Only verification status, tool/phase labels, and a `value_content_retained=false` marker were copied into the isolated demonstration database; no entered value or source application content was copied. Candidate ID: `safe_value_edit`, version 1.

Held-out suite `eval/skill_tasks.json` passed 7/7 (score 1.0): valid unique target, changed window, duplicate selector, password field, disabled control, read-back mismatch, and uncertain write. The suite's task-set SHA-256 is `529db23586ba093a4d60dd141ae29b083b2ffe72663ee5bbd3b8ea7a61c943d9`. The isolated demonstration database is `work/p7-skill-e2e.sqlite3` (ignored by Git).

The evaluated version remains `candidate` and `active=false` in that demonstration. It does not influence the planner until a reviewer deliberately runs `skill-approve`. This is by design: evaluation eligibility is evidence for review, not approval.

## Relationship to Principle-Evolution v0.2

The adjacent research project at `E:\\dsh\\principle-evolution` is a standard-library experimental simulator with `PolicySpec`, evidence-gated within-episode principle proposals, blind paired evaluation, and an explicit no-cross-episode-learning boundary. Its README reports 114/114 checks; rerunning `python tests.py` on this date also passed 114/114. Its formal run is explicitly described as feasibility-only, not confirmatory evidence. It has no runtime integration API for this assistant, does not operate real tools, and studies principle-weight evolution in a deterministic casebook rather than procedural memory. Therefore no code or database dependency is reused. Borrow the staged proposal/verify/review/apply separation and blind evaluation discipline; keep it separate from this assistant's protected safety rules.

## Limits

The current flow does not automatically discover candidates from a transcript. A candidate must be explicitly proposed from known evidence. The evaluator is a deterministic synthetic fixture, not proof of real-world success rates, a process-level sandbox, or a review of an arbitrary executable skill. Skills influence planner wording only; the runtime's tool allowlist, confirmation, and UIA checks remain authoritative. Broader skills require their own fixture, evidence, failure modes, and reviewer decision.
