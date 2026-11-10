# Handoff: Module 10 Experience, Self, and Relationship Continuity Audit

- Date: 2026-10-30 (Asia/Shanghai)
- Owner/module: 10 — Experience, self, and relationship continuity
- Status: Audit and first-stage design proposal delivered; implementation not authorized

## Goal and scope

Audit the current repository for reusable event, memory, self-state, goal, reflection, time, and user-relationship capabilities. Propose an engineering definition and deterministic first stage for experience continuity. No production code, tests, schema, or existing interface was changed. The only task-created file is this handoff.

## Evidence reviewed

Read the repository `AGENTS.md`; project charter, status, module registry, interface baseline, and continuous-cognition design; plus `autonomous_ai/contracts.py`, `store.py`, `memory.py`, `goals.py`, `reflection.py`, `supervisor.py`, `autonomy.py`, and focused memory/goal/reflection/supervisor tests. Also reviewed memory and goal baseline handoffs and handoff requirements. Git status was inspected first; extensive pre-existing staged/unstaged/untracked work was preserved.

## Current capability inventory

| Area | Reusable capability found | Gap / limit relevant to Module 10 |
|---|---|---|
| Event journal | `Event(event_id,event_type,occurred_at,payload,correlation_id)`; SQLite append log with sequence cursors, idempotent events, atomic state/event writes and versioned snapshots. Reflection can resume from a persisted sequence cursor. | Payload privacy is caller-enforced; there is no universal safe-event taxonomy, event-time provenance/quality field, temporal index contract, or episode projection. Event `occurred_at` is store insertion time, not necessarily source observation time. |
| Observation evidence | Supervisor detects changed foreground observations, persists observation/event IDs, hashes and bounded metadata/checkpoints, and does not persist raw observed text. On restart it abandons stale pending observation and samples fresh state. Tests assert secret text is absent from supervisor persistence. | Supervisor model interpretation generates episodic-memory content; this is not a deterministic raw-evidence timeline and must not be conflated with one. Hashes are equality hints, not evidence content or user identity. |
| Memory | Six categories including `episodic` and `self_state`; source-event FK, confidence, claim keys, validity interval, conflict groups, history, bounded keyword retrieval and reference tracking. Identical claims deduplicate; conflict resolution can retain/supersede claims. | Free-text claims and confidence are not verified facts. `self_state` is not immutable or protected by category. General `MemoryStore.add/update` has no mandatory review gate. Existing provenance may point to a reflection event instead of preserving all originating evidence IDs. |
| Goals | Durable goal title/kind/status/version, priority, cycle/tool budgets, wake/deadline, transitions and audit events. `GoalKind.COMMITMENT` exists; checked user/dashboard transitions support version preconditions and durable receipts. | Commitment is only a goal kind; no counterparty, agreement source, scope, due semantics distinct from goal deadline, fulfillment evidence, or bilateral confirmation. Goal title is untrusted/free text; not a relationship fact. |
| Reflection | Durable bounded event cursor, payload-key allowlist, limits, leases, event-linked candidate queue, seven-day expiry/review for memory candidates. Self-state category may be proposed for human review; reflection cannot propose principle changes or skills. Some zero-tool internal goals may be auto-admitted under strict budget. | Model-generated summaries/candidates are interpretations, not facts. Reflection must not author personality, identity, user preferences, relationship status, or principles. Existing candidate workflow is not suitable for automatic episode generation. |
| Time / rhythm | Events, state, memories, goals, leases and lifecycle records use UTC timestamps; goal wake/deadline and daily counters exist. | No product timezone preference contract, user-approved quiet hours, daily rhythm model, attention budget, presence state, or continuity policy. Heartbeats/leases are operational time, not lived experience or attention. |
| User relationship | Goal content and memory may refer to the user; dashboard can create/cancel/pause goals with checked audit; reflection candidates can be reviewed. | No first-class user identity/relationship record, communication history contract, user preference source/expiry, relationship continuity, or explicit mutual commitments. Do not infer these from incidental screen data. |
| Recovery | SQLite WAL, committed event/state transactions, sequence cursor, leases and checkpoints support restart; narrow crash/lease tests and acceptance exist. | No episode projection/cursor or projection-version contract. Do not replay side effects; rebuild only from retained eligible event metadata. |

Evidence pointers: `contracts.py:Event`; `store.py:SQLiteStore` and schema migrations; `memory.py:MemoryStore`; `goals.py:GoalManager`; `reflection.py:PersistentReflectionEngine` and `LocalReflectionPlanner`; `supervisor.py:ObservationSnapshot` and `PersistentSupervisor`; `tests/test_memory.py`, `test_goals.py`, `test_reflection.py`, `test_supervisor.py`; `docs/project/CONTINUOUS_COGNITION_DESIGN.md`; `docs/handoffs/memory-baseline.md`; `docs/handoffs/goals-autonomy-baseline.md`. These are code/test observations, not evidence of consciousness or subjective experience.

## Engineering definitions and epistemic labels

- **Experience episode:** a deterministic, source-linked grouping/projection of eligible persisted event metadata over a bounded UTC interval. It records what event IDs/types/times were observed and safe categorical/count metadata, not what the system “felt”, intended, learned, or understood. It is a software timeline record, not a claim of subjective experience.
- **Self state:** a versioned snapshot of operationally verifiable system facts (runtime/service state, current approved goals and budgets, active configuration/version identifiers, last processed event cursor, resource/attention budget). Every field has a named authority/source, observation time, version and expiry or freshness rule. It excludes generated identity/personality claims.
- **Relationship / commitment:** a user-authored or explicitly reviewed record of a specific interaction, preference, boundary, or promise, carrying its source, exact scope, owner, counterparty, status, confirmation and expiry/review rule. Commitments are not complete because a model says so; completion needs linked evidence and, where relevant, user confirmation.
- **Rhythm / attention:** measured scheduling facts (local clock context if explicitly configured, activity/idle durations, queued-work counts, budget, pause/quiet-hours policy) and deterministic derived availability. They are not mood, desire, fatigue, or human-like circadian claims. No inference about a person’s routine from screen activity in phase 1.

Every proposed value must be labeled:

1. **Fact:** directly represented in a durable, authoritative event/state record with source ID and time; distinguish asserted fact (user said X) from verified system fact (runtime reports X).
2. **Inference:** interpretation derived from evidence, with method/model, evidence IDs, confidence and validity window. It never silently becomes fact.
3. **Candidate:** untrusted proposal awaiting explicit review; it does not affect authoritative state, permissions, scheduling, or relationship behavior.
4. **Prohibited auto-change:** identity/personality, core principles, user preferences/boundaries, relationship labels, consent, promises, privacy settings, permissions/tools, and historical event meaning. No model or heuristic may silently edit these.

## First-stage proposal: deterministic metadata timeline only

No model call and no free-text generation. Consume only an explicit allowlist of existing durable event types and already safe metadata. Initial eligible inputs should be synthetic/runtime lifecycle and goal lifecycle events whose payload fields are enumerated (IDs, fixed status/kind, bounded integer budgets, UTC timestamps, source labels); skip arbitrary event payloads by default. Observation events are excluded until the producer offers a reviewed safe-metadata contract; hashes alone may be optionally represented as opaque change IDs and must never be exposed as content.

Generate deterministic episode records with a fixed schema and stable identity derived from a canonical tuple such as `(projection_version, source_event_id)`; optionally group adjacent events only under a deterministic, documented UTC gap and same approved correlation/session key. Preserve event sequence as the tie-breaker. No natural-language summaries, inferred causes, user-personal claims, affect terms or goal recommendations. Record source event IDs, event-time (UTC), ingestion-time, projection version, safe event category and bounded scalar facts. Projection rebuild must be idempotent.

Scope is an offline/read-only projection proposal over existing records. It adds no computer, cloud, tool, or communication permissions and does not change any current behavior or interface in this task.

## Data contract draft (proposal; not an approved interface)

```json
{
  "projection_version": 1,
  "episode_id": "deterministic-id",
  "source_event_ids": ["event-id"],
  "first_occurred_at_utc": "RFC3339 UTC",
  "last_occurred_at_utc": "RFC3339 UTC",
  "first_recorded_at_utc": "RFC3339 UTC",
  "last_recorded_at_utc": "RFC3339 UTC",
  "event_kinds": ["goal.status_changed"],
  "facts": [{"key":"status","value":"completed","source_event_id":"event-id"}],
  "epistemic_status": "fact_metadata",
  "generator": "deterministic-v1"
}
```

Contract constraints: strict key allowlist per event type; no arbitrary strings except validated opaque IDs and fixed enums; no prompts, model text, screen text, paths, secrets, action values, or full payload copies. Unknown event types/fields are omitted and counted in a bounded audit result. Keep separate clocks for event occurrence and database recording; never imply source-time when only insertion-time exists.

For later stages, propose separate logical records (not part of phase 1): self-state entries with `field`, typed `value`, `authority`, `source_event_ids`, `observed_at`, `version`, `expires_at`; relationship/commitment entries with `subject_id`, `type`, `assertion_source`, `scope`, `status`, `evidence_ids`, `confirmed_by`, `created_at`, `expires_at/review_at`; rhythm/attention observations with `measure`, `window_start/end`, `timezone_source`, `value`, `policy_source`, `expiry`. These are sketches requiring module 01/02/03/06/08 review before any schema or API is adopted.

## Lifecycle, privacy, recovery, conflict, and audit proposal

- Episode transitions: eligible event committed → projection pending by sequence cursor → deterministic record upserted → cursor advanced atomically; duplicate source event is a no-op; malformed/unknown record is skipped with bounded reason code and cursor advances only if skip decision is durably auditable. Rebuild uses the same retained journal and projection version, producing byte-equivalent logical output.
- No “fact → inference” mutation. Later interpretations live as separate candidates with evidence links and validity; acceptance requires an authorized review action. Conflicting claims remain contested; neither recency nor model confidence silently chooses truth. User corrections are new source-linked events, preserving prior assertion history.
- Persist no raw observations, prompts/responses, secrets, paths, action arguments or inferred sensitive profiles. Keep phase 1 local-only. Do not forward episodes to cloud. User-facing export/listing should be bounded and redact opaque hashes unless useful and explicitly reviewed.
- Proposed retention: follow source-event retention for derived episodes; episode rows are disposable/rebuildable projections. Deleting an eligible source event must cascade/mark dependent episodes unavailable, with an auditable deletion tombstone that does not copy content. User-requested deletion should remove source and derived personal data consistently, including references/caches; exact SQLite/WAL/backup erasure guarantees require a separate approved retention contract. No indefinite retention by default.
- Restart: resume from durable sequence cursor; recalculate pending projection work from event log. Never resume a model generation or replay desktop/network actions. Schema/projection version mismatch fails closed for reads/writes until an explicit rebuild/migration plan is approved.
- Audit: record projection version, cursor range, counts accepted/skipped, stable IDs, reason codes and transaction outcome; do not log excluded content. Use deterministic IDs and atomic transaction semantics. Detect gap/cursor regression, duplicate IDs, source FK loss, invalid timestamps, timezone-naive values, and payload schema drift. Treat event insertion time as the only trusted clock unless producer contract supplies event time.

## Phased route and verifiable acceptance

| Phase | Scope | Acceptance conditions |
|---|---|---|
| 0 — contract review | Agree event allowlist, safe fields, retention and cursor/transaction semantics with modules 01/02/03/08; no writes to shared contracts yet. | Reviewed proposal records owners, exact event-type/schema allowlist, privacy/retention decisions and migration choice. |
| 1 — deterministic timeline projection | Pure deterministic transformer plus SQLite read-only/export or separately approved projection persistence; no model calls, no schema/interface change until approved. | Unit fixtures prove exact output for each allowlisted event; stable IDs/order; same input yields byte-equivalent output; duplicates are idempotent; unknown types/fields and malformed timestamps never leak payload; source links resolve; cursor restart yields no missing/duplicate records; property/boundary tests cover empty, tied timestamps, out-of-order source times, truncation, corrupt record and version mismatch. Assert model call count zero and permissions unchanged. |
| 2 — operational self-state | Typed snapshot from existing authoritative runtime/goal records, each field source and freshness bounded. | Reopen DB reproduces same state; stale fields explicitly marked; conflicting sources fail closed; no personality fields accepted; golden schema tests. |
| 3 — explicit relationship and commitments | User-authored/confirmed records with exact evidence, owner, status and expiry; no inferred preferences. | Unconfirmed/model-only input remains candidate; accept/reject and correction auditable; completion requires evidence; deletion removes dependent records. |
| 4 — rhythm and attention | Deterministic local-time scheduling facts and explicit quiet-hours/attention policy only after user configuration contract. | Fixed-clock tests across DST/timezone boundaries; no inference from screen content; pause/quiet hours prevent scheduling; no new external action or communication path. |
| 5 — reviewed interpretation (optional, later) | Model may propose bounded interpretations separately. | Candidate-only, source linked, confidence/uncertainty visible; no silent promotion or changes to principles/preferences/permissions; adversarial output tests. |

## Known limitations and open decisions

1. Which concrete event types and payload fields are safe enough for initial inclusion? Recommend start with goal lifecycle and autonomy lifecycle metadata only; exclude supervisor observation and reflection content.
2. Should phase 1 projection be computed on demand (no schema migration, easiest rollback) or persisted in a new derived table after controller/module 02 approval? Recommend on-demand first for deterministic proof; if persistently indexed timeline is required, seek explicit schema approval and make it rebuildable.
3. What user-facing deletion and backup/WAL retention guarantees can the product actually provide? Existing append-only events and SQLite backups have no general deletion contract.
4. Is there an explicitly configured user timezone, or should all phase 1 ordering remain UTC? Recommend UTC only.
5. Existing `occurred_at` means store insertion time; producer-specific source time must not be fabricated. Any source-time field requires producer/interface owner review.
6. Who is the authoritative reviewer for user preferences, identity/relationship facts, and commitments: user only, or a separately specified policy? Recommend user confirmation for relationship assertions and commitments.
7. Module 10 ownership and dependency placement are not yet registered in the module table and require controller/module 01 approval.

## Modified files

- `docs/handoffs/experience-self-relationship-audit.md` (new; only task-created file)

## Interface changes

None. This document is a proposal only; no shared contract, schema, public API, persistence meaning, or permission boundary changed.

## Verification performed

- Inspected `git status --short` before work; pre-existing dirty and untracked paths were preserved.
- Read the required project documents and relevant memory, goal, reflection, supervisor, event/persistence code and tests listed above.
- `git diff --check` — completed successfully with no whitespace errors (Git emitted line-ending notices for pre-existing tracked files).
- No production tests run or added; no production code changed.

## Cross-module impact

Potential future collaboration: 01 (contract/approval), 02 (event cursor, persistence, migration, deletion), 03 (episode projection/provenance and retrieval separation), 04 (strict prohibition on free-form self authorship), 06 (commitment/goal distinction), and 08 (deterministic acceptance/privacy tests). No current code impact.

## Decisions requiring approval

The event allowlist, persistence versus on-demand projection, retention/deletion semantics, event-time semantics, and module registry ownership need controller and affected owner review before implementation. Formal project charter/interface/module/roadmap changes must remain a proposal until approved by controller and 01.

## Recommended next step

Assign the first implementable task as a tests-first, pure-function prototype for a deterministic `eligible_event_metadata -> episode record` transformer over a tiny allowlist of goal and lifecycle events, with synthetic fixtures only, no database writes, no models, and no public interface/schema changes. Before that task, have modules 00/01/02/03/08 select and approve the exact allowlisted event fields and retention assumption.
