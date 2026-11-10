# M19B Skill Lifecycle Audit

- Date: 2026-11-02
- Owner/module: 07 — Learning and evolution
- Status: read-only audit delivered; no implementation performed

## Goal and scope

Audited the current skill lifecycle and adjacent experience/reflection paths against the assigned areas: candidate creation, evidence binding, isolated evaluation, approval/rejection, activation, versioning, rollback, and the permission boundary. Sources inspected include `AGENTS.md`, `autonomous_ai/skills.py`, `reflection.py`, `experience.py`, `runtime.py`, relevant tests, `docs/project/P7_SKILLS.md`, `docs/project/INTERFACES.md`, and `docs/handoffs/learning-evolution-baseline.md`.

## Lifecycle findings

| Area | Implemented evidence | Gap / limit |
|---|---|---|
| Candidate creation | `SkillStore.propose` accepts explicit bounded declarative procedures from `ALLOWED_PROCEDURE_STEPS`; it limits fields and lengths, requires a failure mode, rejects repeated/unknown steps, serializes a proposal event and inserts the version/evidence rows in one store transaction (`autonomous_ai/skills.py`). | No automatic discovery from a transcript, reflection, or experience projection. Caller supplies candidate content. Current procedure vocabulary is intentionally one narrow UIA value-edit family, not a general skill language. |
| Evidence binding | Requires at least two distinct nonempty event IDs, checks that each exists, and persists links in `skill_evidence`; the proposal event records the evidence IDs. `test_requires_distinct_existing_experience_evidence_and_failure_modes` covers duplicate and nonexistent references. | Existence is checked, but code does not assert that evidence events are successful/verified, independent, relevant to applicability, or sanitized. Event payload semantics remain caller/domain-owned. |
| Isolated evaluation | `evaluate` requires at least two unique task IDs and a threshold in `(0,1]`, hashes the task manifest, invokes each task once with its own fresh temporary directory, stores per-task results and evaluation metadata, and marks review eligibility by score. The suite uses JSON fixture tasks and a declarative DSL evaluator. `test_isolated_heldout_suite_then_manual_approval_and_rollback` checks unique empty scratch directories and scoring. | This is an in-process evaluator callback boundary, not a process/OS sandbox. The implementation passes the candidate, task, and scratch path to injected code; arbitrary evaluator code could access ambient process resources. Synthetic held-out results do not establish real-world effectiveness. Code accepts an arbitrary task list supplied by the caller; no immutable suite registry or holdout provenance is enforced. |
| Approval | `approve` requires candidate status, a stored eligible evaluation, and a nonempty reviewer identity; approval and event are persisted, with scope recorded as procedure guidance only and `safety_policy_changed=false`. Tests show an under-threshold candidate cannot be approved. | Reviewer identity is a caller-provided string, not an authenticated identity or enforced independence from proposer/evaluator. The approved evaluation record is not bound by approval to a specific immutable evaluation ID beyond the version's latest stored `evaluation_json`. |
| Rejection | `reject` requires a pending candidate, reviewer identity, and reason, then records rejection in version state/event. Covered in the lifecycle test after a failed evaluation. | Reviewer identity and reason are not length-bounded or authenticated. Only the latest candidate version is addressed by this API. |
| Activation and planner use | Approval sets `skills.active_version`; `active()` returns only approved active versions. `ModelRuntimePlanner` includes at most three active entries as explicitly untrusted planner guidance. Tests verify a pending candidate is absent and an approved procedure appears. | Activation is coupled to approval rather than a separate staged activation operation. No runtime canary/observation period or post-activation regression monitor is implemented. |
| Version management | Each proposal increments `MAX(version)+1`; one candidate per skill may be pending; records are retained with status/evaluation/reviewer data. | No explicit immutable version digest is recorded for the candidate definition, and no concurrent-writer/version race behavior is tested here. Evaluation task-set hash covers task manifest, not evaluator implementation or candidate definition. |
| Rollback | `rollback` requires an approved target plus reviewer and reason, sets that version active, and writes an event. The lifecycle test approves v1 and v3, then returns active selection to v1. | Rollback is a selector change; it does not record which version was replaced as a first-class before/after pair beyond the target field/event, and no automatic detection or rollback trigger exists. No explicit operation deactivates all versions. |
| Permission non-expansion | Skill procedures are allowlisted declarative labels, never executable candidate code. Planner prompt labels them untrusted and says they cannot grant permissions/add tools/change policy. Runtime tool registry and authorization remain separate. Reflection explicitly refuses skill/tool/permission/principle proposals; `experience.py` is a pure event projection that never reads payload. | Tests cover prompt inclusion and a permission-boundary phrase but do not prove all malformed/malicious skill text remains harmless across model behavior; runtime safety still depends on independent runtime validation/approval. There is no principle-version lifecycle, and principle evolution is not implemented. |

## Adjacent experience and reflection

`experience.py` is a deterministic, bounded, privacy-minimized timeline projection over an allowlist of lifecycle events. It does not consolidate experience or create skill candidates. `reflection.py` consumes bounded event metadata and active memories, requires evidence IDs from its batch, and creates memory/goal candidates only. Memory candidates require manual review; auto-admitted goals are tightly bounded and zero-tool. Its schema and prompt explicitly exclude procedural skills, tools, permissions, and principle changes. Related coverage is in `tests/test_experience.py` and `tests/test_reflection.py`.

## Overall assessment

The existing path provides a controlled, reviewer-gated prototype for explicit declarative skill suggestions. Evidence links, deterministic fixture evaluation, version history, and rollback selection are implemented. Automatic skill discovery, a hardened evaluator sandbox, authenticated/independent reviewer identity, immutable candidate/evaluator binding, post-activation monitoring, and principle evolution are not implemented. Existing test and historical acceptance statements are cited as repository evidence only; no tests were run for this audit.

## Proposed next single implementation task

**Add immutable skill-definition and evaluator binding to evaluation records and approval.** Keep the current public workflow and scope: compute and persist a canonical SHA-256 over the full candidate definition at proposal time; record a stable evaluator identifier/version alongside the task-set hash; and make approval verify that the stored evaluation hashes still match the exact candidate and evaluator binding. Do not add automatic discovery, change the skill vocabulary, introduce principle evolution, or alter runtime permissions.

### Acceptance conditions

1. Candidate definition digest deterministically covers skill ID/version, name, description, applicability, evidence IDs, failure modes, and procedure.
2. Evaluation persists the candidate digest and an explicit evaluator ID/version with the existing task-set hash and outcomes. The evaluator identity must be supplied through a bounded, explicit API value, not inferred from Python object representation.
3. Approval fails closed if the current candidate definition differs from the evaluated digest or the referenced evaluation binding is missing/inconsistent; rejected or ineligible evaluations remain unapprovable.
4. Add focused tests for stable digesting, candidate mutation after evaluation, evaluator/task binding persistence, and successful normal approve/reject/rollback flow.
5. Preserve declarative allowlisting and add no route for learned content to create tools, permissions, or principle changes. If this requires a durable-schema or public-interface change, submit that change for controller approval before implementation and coordinate Module 02/08 as applicable.

## Handoff

- **Modified files:** `docs/handoffs/m19b-skill-lifecycle-audit.md` only.
- **Interface changes:** none.
- **Verification performed:** read-only inspection only; no tests or services run, as instructed. `git diff --check -- docs/handoffs/m19b-skill-lifecycle-audit.md` completed with no reported whitespace errors; final status confirmed this is the only path created by this task.
- **Known issues:** evaluator callback is not a hardened process sandbox; reviewer identity is caller asserted; evidence quality/relevance is not verified; no automatic skill discovery or principle evolution.
- **Cross-module impact:** none from this audit. The proposed implementation would be internal to Module 07 unless durable schema or public contract changes prove necessary; those require prior controller approval and coordination with Module 02/08.
- **Decisions needing approval:** controller decision on whether to authorize the proposed evaluator/candidate binding task; any required schema/interface change must be approved before implementation.
- **Recommended next step:** controller assigns or revises the single bounded implementation task above.
