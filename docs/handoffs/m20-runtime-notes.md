# M20 runtime and approval handoff — 2026-11-02

## Goal and scope

Deliver the approved explicit NOTE goal runtime/approval assembly in the original aiproject. Preserve generic and desktop behavior and all pre-existing dirty work. No services, live approvals, historical desktop actions or desktop-assistant files were operated on.

## Modified files

- autonomous_ai/goals.py — NOTE kind, priority 80.
- autonomous_ai/runtime.py — NOTE-only tool selection/execution, model-done rejection, independent/durable verification completion, crash completion/recovery before cycle budget checks, desktop-only foreground wait, fixed note error codes, bounded larger note argument envelope.
- autonomous_ai/action_approval.py — closed two-tool projection allowlist and NOTE tool policy; existing exact binding/vault/lease/claim/begin/terminal semantics retained.
- autonomous_ai/action_projections.py — shared exact safe schema validator.
- autonomous_ai/__main__.py — fixed-root note tool and composite observer assembly in all four runtime constructors.
- tests/test_goals.py, tests/test_runtime.py, tests/test_action_approval.py — focused behavior and real temporary note tests.
- tests/test_cli_notes.py — CLI assembly with fake model, explicit test operator approval and real temporary note, with desktop observe forbidden.
- tests/test_notes_integration.py — actual loopback HTTP typed action approval, actual runtime/tool, authenticated read and independent subprocess reopen proof.
- docs/project/INTERFACES.md, this handoff.

## Interface and persistence changes

GoalKind.NOTE='note' defaults to priority 80. NOTE planner generation uses an action-only JSON schema with constant workspace_create_note and exact registered arguments, while generic schema/parser remain unchanged. NOTE cannot execute another registered tool or complete through model done; it suspends with note_verification_required. A real successful write completes after independent verification and durable runtime verification, plus durable terminal approval verification where present. Runtime checkpoint recovery finishes a verified note without a second model call/write; missing/uncertain approval verification remains manual review. The max-cycles=1 failure fixture confirms recovery does not require another planning cycle. Existing files/catalog alone do not complete a task.

validate_action_projection(tool_name,value) returns safe dict or None for only exact desktop/note schemas. It rejects extras, unknown tools, invalid hashes/filename/bool counts. Existing desktop approval fingerprint length semantics are preserved; Dashboard retains its additional 16-hex display restriction. Filename is intentionally allowed metadata, while raw note content/tool args are absent from runtime/approval events/state. Existing user goal title persistence is unchanged.

Note tools skip the desktop-only 20-second foreground wait but retain claim/lease/control/budget/begin-execution checks. Assembly uses NoteTaskObserver(store, notes_root, desktop_observer) and WorkspaceCreateNoteTool(store, notes_root), root Path(settings.database_path).parent/'notes'. Runtime note JSON envelope is 128 KiB to fit the approved content limit with JSON escaping; tool independently enforces 16,000 chars/64,000 UTF-8 bytes. Generic tools retain 16 KiB.

## Actual verification

Final command:

    python -m unittest tests.test_goals tests.test_runtime tests.test_action_approval tests.test_notes_integration tests.test_cli_notes -q

Result: 56 tests passed in 4.552 seconds on Windows. This includes existing focused generic/desktop coverage, note model-done rejection, forbidden-tool rejection, 16,000-char real write/readback, durable checkpoint failure/recovery, approval consume failure staying uncertain, no foreground dependency, verified completion, no repeat claim/write and no body in durable runtime/approval metadata. HTTP integration proves note root absent at proposal and after HTTP approval, fresh runtime creates the note once, explicit read succeeds, then a fresh Python process reopens DB/catalog/note and sees completed status and matching body.

    python -m compileall -q autonomous_ai/goals.py autonomous_ai/runtime.py autonomous_ai/action_approval.py autonomous_ai/action_projections.py autonomous_ai/__main__.py tests/test_goals.py tests/test_runtime.py tests/test_action_approval.py tests/test_notes_integration.py tests/test_cli_notes.py

Result: exit 0.

    git diff --check -- autonomous_ai/goals.py autonomous_ai/runtime.py autonomous_ai/action_approval.py autonomous_ai/action_projections.py autonomous_ai/__main__.py tests/test_goals.py tests/test_runtime.py tests/test_action_approval.py tests/test_notes_integration.py tests/test_cli_notes.py docs/project/INTERFACES.md

Result: exit 0; existing LF-to-CRLF warning for goals.py only. Full project diff check also exited 0 earlier (line-ending warnings only). Reviewed touched runtime/approval/assembly/projection sections. Pre-existing repository dirty changes were preserved; no reset/commit was performed. Untracked files require ordinary review separately from tracked git diff.

## Harmless real local-model schema probe

Controller's first Web-created NOTE failed with ModelOutputError and zero tool calls. A harmless synthetic direct ModelRuntimePlanner request reproduced Qwen returning done=false, wait_seconds=0, action=null under the generic oneOf schema. Parser correctly rejected it. With controller-approved NOTE-specific action-only schema, the same local Qwen3-8B-Q4_K_M.gguf at http://127.0.0.1:8080 returned workspace_create_note, filename synthetic-fixture.md, content exactly synthetic planner fixture, done=false and wait_seconds=null; parsing succeeded and the temporary note root remained absent. No production goal was retried, no tool executed, no parser relaxation or models.py change. Only synthetic request/output was viewed transiently. A focused schema test confirms exact arguments, no creation side effect and no mutation of generic schema.

## Cross-module impact and open items

notes tool agent owns tool/repository/observer implementation; Dashboard agent imports shared validator and supports note kind, metadata and authenticated reads. Integration test uses those actual modules and passes. No approvals or new decisions needed beyond docs/project/M20_NOTES_APPROVAL.md. Controller still needs the explicit fresh local-model/Web product acceptance and final cross-module review; no live-product completion claim is made here. Notes delivery does not complete reminders or the other product stages. M18I real desktop gate remains separate and historical uncertain action must not replay.

## Recommended next step

Controller reviews this bounded slice and runs the requested local-model/Web flow with fresh explicit action consent. Record evidence in stage tracker, then select the next small first-stage feature (for example reminder delivery) under a separate contract. Do not treat synthetic/model-stub checks as local-model or live Windows desktop acceptance.
