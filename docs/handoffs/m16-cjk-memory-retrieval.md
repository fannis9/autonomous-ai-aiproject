# Handoff: M16 CJK Memory Retrieval

- Date: 2026-11-02 (Asia/Shanghai)
- Owner/module: 03 — Memory system; supports M16A local conversation
- Status: delivered; focused retrieval and conversation tests pass

## Goal and scope

Make natural Chinese queries match relevant existing memory content without dependencies, schema/persistence changes, or a vector database. Preserve ordinary whitespace-separated English retrieval and strictly bound query processing and SQL search terms.

## Modified files

- `autonomous_ai/memory.py` — adds deterministic Han bigram terms for CJK runs and bounded mixed-script normalization; `MemoryStore.retrieve` uses the normalized terms.
- `tests/test_memory.py` — covers the exact M16A natural Chinese query, existing English whitespace behavior, and oversized query/SQL parameter bounds.
- `docs/handoffs/m16-cjk-memory-retrieval.md` — this handoff.

Other uncommitted repository changes, including pre-existing edits to the memory implementation and tests, were preserved.

## Interface changes

No public interface, schema, or persistence behavior changed. Query matching semantics are extended for CJK text; ordinary ASCII whitespace terms retain their prior case-folded matching behavior.

## Verification performed

- `C:\Users\Cypress\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe -m unittest tests.test_memory -v` — **passed**, 13 tests in 0.531 seconds.
- `C:\Users\Cypress\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe -m unittest tests.test_local_conversation -v` — **passed**, 27 tests in 5.095 seconds.
- `git diff --check` — completed with exit code 0 and no whitespace errors. Git emitted line-ending conversion warnings for pre-existing tracked files.
- The full suite was not run, as requested.

The natural Chinese test uses the exact query `我对主要功能、聚焦测试、全量测试和质量之间有什么偏好？` and retrieves the fixture memory `我偏好聚焦测试、全量测试和关键质量。`.

## Bounds and behavior

- Query input is sliced to 512 characters before term extraction.
- At most 32 unique terms are produced; each term is at most 64 characters.
- Consecutive Han characters produce overlapping bigrams. Single Han characters remain searchable. Mixed-script tokens retain ASCII alphanumeric/underscore runs.
- SQL `LIKE` conditions and scoring consume the same capped term set. No external tokenizer, schema update, or persistence is introduced.

## Known issues and limitations

- Bigram matching is deterministic keyword retrieval, not linguistic segmentation or semantic search. It may produce common-character matches and does not rank using a Chinese dictionary.
- Non-Han CJK scripts are not separately segmented; the implementation specifically handles Han ranges used by Chinese text.
- The tests establish the supplied fixture and bounds, not general Chinese relevance quality.

## Cross-module impact

The existing local-conversation integration automatically benefits because it calls `MemoryStore.retrieve`. No Dashboard route, memory writer, or other module was changed.

## Decisions requiring approval

None. The implementation stays inside the existing retrieval interface and persistence contract.

## Recommended next step

Review the acceptance fixture against a small set of representative Chinese queries and memory phrases. If recall/precision needs improvement, define evaluation examples before considering a tokenizer dependency or broader retrieval redesign.
