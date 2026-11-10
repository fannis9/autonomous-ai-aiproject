# Handoff: Memory System Baseline Verification

- Date: 2026-10-29 (Asia/Shanghai)
- Owner/module: 03 — Memory system
- Status: Baseline verification complete; unit-test baseline passes within the exercised scope

## Goal and scope

Review the current memory persistence and cognition-context path, then run the requested focused memory tests. No implementation, interface, or test changes were made. The repository already contained extensive uncommitted and untracked work; it was preserved.

## Modified files

- Added this handoff: `docs/handoffs/memory-baseline.md`.
- No pre-existing files were changed by this task.

## Evidence reviewed

- `AGENTS.md`, `docs/project/PROJECT_CHARTER.md`, `docs/project/INTERFACES.md`, `docs/project/MODULES.md`, and `docs/project/STATUS.md` establish local-first SQLite, source-linked memory, model non-authority, module boundaries, and evidence-based status claims. Module 03 is described as implemented/tested, with keyword rather than vector retrieval.
- `autonomous_ai/memory.py` defines all six categories: working, episodic, semantic, procedural, prospective, and self-state. `add` requires an existing source event, checks non-empty content, confidence in [0,1], and ordered validity bounds. Claims sharing a `claim_key` are marked contested when content differs; resolution activates the kept record and supersedes the others while recording history events/snapshots. Superseded and archived records are terminal under `update`.
- `autonomous_ai/store.py` persists category, content, source-event FK, claim key, confidence, validity interval, status, and conflict group. Separate history and session/turn/rank reference tables preserve revisions and prompt-reference provenance. Schema checks constrain categories, confidence, and statuses.
- `autonomous_ai/cognition.py` retrieves memories using goal plus observation text, with configurable count and character limits, includes IDs/category/confidence/source event in prompt context, and records the exact selected memory IDs per session turn. Its loop is read-only; memory context is not an authorization path. The project charter and interface baseline state that memory changes do not grant skills or permissions, and model output remains untrusted.
- `tests/test_memory.py` has five focused tests. They cover source-linked retrieval and a character ceiling, claim conflict and resolution history, idempotent identical claims, expired/archive exclusion from default retrieval, and ordered/idempotent reference recording.

## Interface changes

None. No public interfaces, schema, or persistence semantics were changed.

## Verification performed

- Ran exactly: `C:\Users\Cypress\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe -m unittest tests.test_memory -v`
- Result: **passed**, exit code 0; 5 tests ran in 0.214 seconds.
- `git diff --check`: completed with no whitespace errors. Git emitted line-ending conversion warnings for pre-existing tracked files.

## Baseline conclusion

**Pass for the focused unit-test baseline, with partial capability coverage.** Six categories and confidence limits are enforced in the implementation/schema, and source-event linkage, conflicts/history, validity, default status filtering, bounded retrieval, and reference recording have code and/or focused test evidence. The five tests do not separately exercise each category, confidence rejection boundaries, valid-from behavior, explicit status filters, count-limit truncation with many candidates, or the cognition prompt integration. “Memory does not grant permissions” is supported by the read-only cognition path and documented architecture boundary; `tests.test_memory` does not directly test permission behavior.

Manual review in the bounded reflection flow is a candidate-admission gate: reflection memory candidates require explicit review before `MemoryStore.add`. The general `MemoryStore.add` API itself does not impose review, so callers with direct write access can add any category if they supply a valid source event. This is distinct from a model candidate becoming a long-term fact automatically.

The unit tests do not establish durable long-term consolidation quality or robust semantic retrieval. Search is case-folded substring/keyword matching with a confidence component, not semantic/vector search. No vector database is present or proposed. No long-duration consolidation or relevance evaluation was run.

## Known issues and limitations

- Source-event existence is enforced, but this review does not establish that source-event payloads always contain direct evidence for the memory claim; evidence quality remains a caller/review responsibility.
- Reflection candidate records retain their cited evidence event IDs, while approved memory currently uses the reflection event as its `source_event_id`; preserving the candidate's original evidence IDs on the durable memory is not demonstrated by this baseline.
- The focused tests do not directly assert category completeness, confidence rejection, count-limit behavior, cognition-to-prompt wiring, or denial of permissions from memory content.
- No broader test suite, long-running consolidation, or semantic retrieval evaluation was run.

## Cross-module impact

No code changes or cross-module interface impact. Cognition consumes bounded memory context; reflection creates reviewable memory candidates; SQLite persistence owns the durable records. Any change to source provenance semantics or shared persistence contracts needs controller approval before implementation.

## Decisions requiring approval

None requested in this baseline task. A change to durable provenance semantics would cross memory, reflection, and persistence boundaries and should be proposed to the controller first.

## Recommended next step

Assign one narrow tests-only task for focused coverage of `MemoryStore`: verify all six category values round-trip, confidence lower/upper rejection, valid-from and explicit status filtering, and independent result-count truncation. Keep cognition integration and provenance semantics as separate tasks so their acceptance boundaries remain clear.
