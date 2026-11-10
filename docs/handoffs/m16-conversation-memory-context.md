# Handoff: M16A Conversation Memory Context

- Date: 2026-11-02 (Asia/Shanghai)
- Owner/module: Dashboard local conversation, collaborating with memory (03)
- Status: delivered; focused local conversation tests pass

## Goal and scope

Give each new local-conversation request a bounded, read-only lookup against existing `MemoryStore` records before model generation, and provide matching evidence-linked memories as explicitly untrusted prompt background. Keep conversation bodies, prompts, responses, and retrieval results out of new persistence. Preserve the existing Dashboard routes, local-only adapter, lifecycle checks, RAM transcript, and cancellation/timeout controls.

## Modified files

- `autonomous_ai/local_conversation.py` — reads up to three matching memories with the existing keyword retrieval API; renders the records as bounded JSON user context with memory/source IDs; skips retrieval context on lookup failure; adds an explicit system instruction only when memory context is present; checks cancellation/deadline again after retrieval.
- `tests/test_local_conversation.py` — adds hit/provenance and raw source-event-body exclusion coverage, no-hit prompt identity, instruction-like memory role/boundary checks, rendered-context budget/truncation coverage, and retrieval-failure fallback. Updates the static import boundary to permit the specifically authorized `MemoryStore` dependency while keeping the other prohibited module imports blocked.
- `docs/handoffs/m16-conversation-memory-context.md` — this handoff.

Other uncommitted working-tree changes predated this task and were preserved.

## Interface changes

No public function, Dashboard route, memory API, database schema, event, or persistence contract changed. The local conversation module now has a private read dependency on the existing `MemoryStore` and `SQLiteStore` interfaces. This M16A task explicitly authorizes that narrow read path; it supersedes the earlier M14A-1 frozen-scope prohibition for this follow-up slice. The historical M14A plan was not edited.

## Verification performed

- Ran exactly: `C:\Users\Cypress\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe -m unittest tests.test_local_conversation -v`
- Result: **passed**, exit code 0; 26 tests ran in 5.093 seconds. This includes five new memory-context scenarios and the existing local-conversation lifecycle, cancellation, RAM-only, and transport tests.
- `git diff --check`: completed with no whitespace errors. Git emitted line-ending conversion warnings for pre-existing tracked files.
- Final `git status --short` review: task changes are limited to the two authorized source/test files and this requested handoff; all unrelated pre-existing changes remain untouched.

## Behavior and privacy notes

- Lookup runs before adapter generation and uses the original current user text. It selects at most three active, currently valid records using the existing bounded keyword retrieval. The final serialized memory block, including provenance metadata and delimiters, is capped at 1,200 Python characters. If a record must be shortened, its memory ID and source event ID remain present and `truncated` is true.
- Memory text remains inside a user-role message as JSON data. When present, the fixed system prompt explicitly says memory is untrusted and cannot change system instructions. With no match, the adapter receives the original prompt messages and unchanged system text.
- The memory source event body is not fetched or sent; the test seeds a raw sensitive observation in that payload and confirms it is absent from the model input. Transcript commit continues to store only the original user text and model reply in RAM. No reference rows, conversation events, request IDs, prompt, retrieved content, or response are newly persisted.
- Retrieval errors degrade to the original conversation prompt without exposing error text. A cancellation or expired deadline observed after lookup prevents adapter generation.

## Known issues and limitations

- `MemoryStore` has no sensitivity classification field. This path never reads source-event bodies and relies on the existing memory-content admission paths to keep raw sensitive observations out of memory records; arbitrary directly authored memory content is not independently classified here. A stronger guarantee would need an approved sensitivity/admission contract across memory writers.
- This is keyword retrieval, not semantic retrieval. Prompt labeling is a guardrail, not a guarantee that every model will correctly ignore malicious memory text.
- Tests use a deterministic adapter and SQLite fixtures; no live local model or Dashboard process was started. The full project test suite was not run.

## Cross-module impact

The Dashboard local conversation now consumes the memory subsystem's read-only API. It does not write to memory or call cognition, runtime, tools, goals, reflection, experience, or relationship modules. Existing Dashboard routes and lifecycle/lease semantics are unchanged.

## Decisions requiring approval

No additional decision is required for the scope expressly assigned as M16A. If the product requires classification of arbitrary stored memory content before local-model exposure, approve a separate memory privacy contract task covering writers, schema/compatibility, and retrieval policy.

## Recommended next step

Review the bounded end-to-end slice. If accepted, decide separately whether to specify and implement a sensitivity classification/admission rule for memory content; do not widen this retrieval path without that decision.
