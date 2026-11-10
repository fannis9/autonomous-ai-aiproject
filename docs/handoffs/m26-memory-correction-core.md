# M26 Checked Memory Inspect and Correction Core

- Date: 2026-11-04 (Asia/Shanghai)
- Scope: Stage 3 checked memory inspect/correct/archive core
- Status: implemented; focused tests, syntax check, and whitespace check pass

## Goal and scope

Added bounded read-only memory inspection and checked human correction/archive methods on the existing MemoryStore. Mutations re-read the target under one SQLite `BEGIN IMMEDIATE` transaction and atomically commit the memory row, fixed event, history snapshot, and durable idempotency receipt. The original source_event_id and claim_key remain unchanged. Corrections are marked `human_authored` in history and the inspect DTO. Archive preserves content/history and terminal archived/superseded records cannot be changed.

No production memory database was opened or changed. No schema or Dashboard changes were made.

## Modified files

- `autonomous_ai/memory.py` — `MemoryInspection`, `MemoryCorrectionReceipt`, fixed-code `MemoryCorrectionError`, and checked `inspect_get`, `inspect_list`, `correct_checked`, and `archive_checked` APIs.
- `tests/test_memory_correction.py` — disposable SQLite tests for read-only inspection, correction, stale guards, replay/conflict, archive, history/provenance, fixed errors, and content non-disclosure.
- `docs/handoffs/m26-memory-correction-core.md` — this handoff.

Pre-existing worktree edits in other files and the earlier query-term changes in `memory.py` were preserved.

## Interface

~~~python
MemoryStore.inspect_get(memory_id) -> MemoryInspection
MemoryStore.inspect_list(*, limit=50, status=None) -> tuple[MemoryInspection, ...]
MemoryStore.correct_checked(*, request_id, memory_id, expected_version,
    expected_updated_at, original_content_sha256, new_content, human_confirmed)
MemoryStore.archive_checked(*, request_id, memory_id, expected_version,
    expected_updated_at, original_content_sha256, human_confirmed)
~~~

`MemoryInspection` exposes memory ID, category, content, source event ID, claim key, confidence, status, created/updated timestamps, history-count version, and whether the latest history snapshot marks the content human-authored. Listing is capped at 100 records. Mutation APIs require a canonical lowercase UUID request ID, exact inspected version/timestamp/content hash, and `human_confirmed is True`. New correction text is bounded to 64,000 Unicode characters/256,000 UTF-8 bytes.

Successful changes return a frozen `MemoryCorrectionReceipt` without copying memory text. The request ID maps to one fixed event ID and one receipt key shared by both operations. A same-payload replay returns `status="replayed"`; changed bindings, stale snapshots, malformed records, and operational errors return only a fixed error code. Event payloads contain hashes and provenance IDs, not memory content. History snapshots retain old and corrected content, with the corrected snapshot marked `human_authored=True` and `reviewed_by_human=True`.

## Verification performed

- `& 'C:\Users\Cypress\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe' -m py_compile autonomous_ai/memory.py tests/test_memory_correction.py` — passed.
- `& 'C:\Users\Cypress\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe' -m unittest tests.test_memory_correction -v` — **6 tests passed**.
- `& 'C:\Users\Cypress\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe' -m unittest tests.test_memory tests.test_memory_correction -v` — **19 tests passed** (13 existing memory tests plus 6 correction tests).
- `git diff --check --no-index NUL tests/test_memory_correction.py` and the same command for this handoff — passed without whitespace errors. `git diff --check -- autonomous_ai/memory.py` also passed; Git emitted the existing LF-to-CRLF notice.
- No full repository suite was run, per task scope.

All functional tests use a new SQLite file under `TemporaryDirectory`; the test asserts the opened store points to that disposable path. Tests also assert inspect operations do not change SQLite `total_changes`, stale/replay/conflict paths do not append another event, and event payloads/errors do not expose corrected or original text.

## Known limits and decisions

- `human_confirmed=True` is a core precondition, not a cryptographic signature. The existing Dashboard confirmation-token pattern was reviewed but no Dashboard route was changed; any future external caller must validate its own authenticated/signed confirmation before calling this seam.
- The persistence schema has no author column or per-memory revision column. Human authorship is therefore recorded in each new history snapshot; the optimistic version is the count of that memory's durable history rows, paired with updated_at and the original content hash.
- Correction preserves the original source_event_id as provenance/lineage, but the corrected text is explicitly marked human-authored so it is not silently presented as a model claim supported by that original event.
- Focused fixture behavior does not establish UI/caller behavior or Stage 3 acceptance.

## Cross-module impact

No caller, Dashboard, public route, schema, or existing MemoryStore mutation API changed. Existing retrieval interfaces remain unchanged. New callers may use only the inspect DTO and checked methods; they must provide a trustworthy confirmation boundary and handle fixed error codes.

## Recommended next step

Have the controller review the DTO, history authorship marker, and expected hash/version binding. If accepted, assign a separate authenticated inspect/correct UI integration task that binds signed human confirmation to these checked methods.
