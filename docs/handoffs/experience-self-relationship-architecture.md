# Handoff: Experience, self and relationship continuity architecture

- Date: 2026-10-30
- Owner/module: 10 — Experience, self and relationship continuity
- Status: **architecture proposal delivered; awaiting controller acceptance**

## Goal and scope

Translate the long-term product direction into reviewable charter, ownership, privacy/evidence, and future interface boundaries. This is documentation-only. It does not change production code, persistence semantics, tests, or authorize implementation.

## Modified files

- `docs/project/PROJECT_CHARTER.md`
- `docs/project/MODULES.md`
- `docs/project/INTERFACES.md` — proposal-state concepts only
- `docs/project/EXPERIENCE_SELF_RELATIONSHIP_PLAN.md` — new architecture and governance plan
- `docs/handoffs/experience-self-relationship-architecture.md` — this handoff

## Review performed and independent gap analysis

Reviewed `PROJECT_CHARTER.md`, `STATUS.md`, `MODULES.md`, `INTERFACES.md`, `CONTINUOUS_COGNITION_DESIGN.md`, `memory.py`, `goals.py`, `reflection.py`, `autonomy.py`, the memory, goals/autonomy, and learning/evolution baseline handoffs, and [the module 10 audit handoff](experience-self-relationship-audit.md).

The independent gap analysis was compared against the completed audit. The audit confirmed that memory categories and provenance do not provide a deterministic episode/timeline contract; `occurred_at` is journal/store insertion time rather than assured source observation time; the event journal lacks a universal safe payload taxonomy; `GoalKind.COMMITMENT` does not represent an agreement; and operational lifecycle continuity is not personal/subjective continuity. The proposal now narrows Phase 1 to approved runtime/goal lifecycle metadata, excludes observation/reflection content by default, uses UTC and sequence ordering, interprets existing `occurred_at` only as journal time, and proposes on-demand non-persisted projection. Persistent derived data and deletion/backup guarantees remain gated on future explicit approval.

## Architectural decisions proposed

- Product direction: a local digital life inhabiting the user's computer environment; environment includes computer, time, goals, experiences and user relationship; chat is a channel; no claim of consciousness.
- First phase: deterministic, read-only episode/timeline projection over already allowed persisted events; no model-generated facts or new observation permissions.
- Facts, inferences, candidates, accepted versions, conflicts and rejected/superseded versions are distinct and provenance-bearing.
- Internal motivation may propose candidates only; it cannot authorize itself or mutate permissions, budgets, goals, profile, relationships or principles.
- Any future write API/schema must receive separate controller and affected-module approval. The interface entries are explicitly proposals only.

## Interface changes

No production interface or SQLite schema changed. `INTERFACES.md` adds only proposal-state concepts (`ExperienceEpisodeView`, `ContinuityCandidate`, `ContinuityDecision`). Future design affects modules 02, 03, 06, 07 and 08; this handoff grants none of them implementation authority and adds no runtime dependency.

## Cross-module impact

Potential future collaboration: 01 (contract/approval), 02 (event cursor, persistence, migration, deletion), 03 (episode projection/provenance and retrieval separation), 04 (no free-form model authorship), 06 (commitment/goal distinction), 07 (review lifecycle), and 08 (deterministic acceptance/privacy tests). No current code impact.

## Verification actually performed

- `git diff --check` — passed, no whitespace errors.
- No tests were run, as requested.
- Reviewed the complete contents of the task's changed documents and confirmed the changed paths are within the authorized documentation scope.

## Known issues and limitations

The exact event-type/field allowlist, user review authority, schema/version concurrency, evidence eligibility, source-event deletion and backup/WAL propagation, and any later persistent projection semantics need controller/affected-owner review before interface approval. Module 10 ownership/dependency placement is proposed but awaits controller/module 01 confirmation. Await controller acceptance. No code task is authorized by this handoff.

## Decisions requiring approval

Controller and affected modules 01/02/03/06/07/08 must approve the module registry placement, exact first-stage event/field allowlist, and any future storage, retention, deletion, or write interface before implementation. This proposal itself does not authorize a code task.

## Recommended next step

Controller reviews this proposal and decides the module 10 ownership/dependency placement and Phase 0 contract review. Only after that decision should a separately scoped implementation task be assigned.

## Saveable summary

A new module 10 architecture proposal defines the local digital-life product direction without claiming consciousness, establishes deterministic event-based episodes/timelines as phase one, distinguishes facts/inferences/candidates, prohibits self-authorization and automatic changes to user/agent identity or authority, and records conceptual future interfaces as unapproved proposals. No production code was changed.
