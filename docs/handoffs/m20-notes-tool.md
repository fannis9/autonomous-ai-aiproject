# M20 controlled note tool — 2026-11-02

Assigned slice complete in the original `aiproject`; this does not complete M20 integration or product stage 1. No live user note, desktop action, service or `desktop-assistant` file was touched.

## Scope and interfaces

Owned files: `autonomous_ai/notes.py`, `tests/test_notes.py`, this handoff. Read repository rules, M20 approval and six-stage tracker before implementation.

- `WorkspaceCreateNoteTool(store, notes_root, *, timeout_seconds=8.0)` implements the existing RuntimeTool methods. Name `workspace_create_note`; exact arguments `filename` and `content`; approval projection has exactly the seven approved fields. Construction, validation and projection create no directories/files.
- `NotesRepository(store, notes_root).list_notes(limit=50)` accepts integer 1–50, returns only currently verified file metadata plus `verified: true`, never bodies. Invalid/missing/changed entries are omitted. `read_note(note_id)` returns exactly the approved five fields including content after fresh integrity verification. Canonical UUID only; arbitrary filenames/paths cannot be read through this API.
- `NoteTaskObserver(store, notes_root, desktop_observer)` observes kind/value `note` using fixed workspace availability plus at most five metadata entries. No desktop calls or note bodies enter its returned observation. Other goal kinds delegate `desktop_observer.observe(goal, cancel_check=...)` unchanged.
- `validate_note_filename(value)` returns the validated basename or raises `NoteError`. `NoteError(ValueError)` exposes equal `.code`/`.error_code`; its message contains only the fixed code. Both `NOTE_ERROR_CODES` and `NOTE_FAILURE_CODES` export the same closed frozenset for integration.
- Codes: `notes_invalid_arguments`, `notes_invalid_filename`, `notes_invalid_id`, `notes_cancelled`, `notes_already_attempted`, `notes_exists`, `notes_unsafe_path`, `notes_unavailable`, `notes_write_uncertain`, `notes_missing`, `notes_modified`, `notes_unknown`, `notes_invalid_metadata`.
- Directory identity: SHA256 of UTF-8 `os.path.normcase(os.path.abspath(os.fspath(notes_root)))`. Assembly chooses root; no model/client selector exists.

## Behavior and evidence

Prepared metadata is atomically claimed with expected version 0 before exclusive file creation. All subsequent attempts with the same action ID fail. UTF-8 bytes are flushed/fsynced then independently reopened/compared before verified metadata. Runtime `verify` performs another fresh repository read. Files are never overwritten or deleted. Cancellation before creation leaves no file; interruption after creation conservatively leaves uncertain metadata and the existing file untouched. Recovery returns `verified` only for already verified durable metadata and a fresh matching file. Prepared metadata plus a matching file never establishes ownership/completion.

Windows root ancestors are opened with reparse-point flags and no delete sharing while traversing/creating; target reads open the object itself without following reparse points and validate regular-file identity. Actual Windows directory HANDLE/CRT-descriptor compatibility and temporary root/target junction rejection were exercised. The non-Windows fallback checks ancestors and uses no-follow target opens but does not pin directory ancestors; concurrent hostile directory replacement guarantees outside Windows have not been validated.

New note states/events/results contain only the approved metadata. Intended note files and explicit repository reads contain note bodies. Existing user goal titles remain persistable under their separate contract and can contain requested note text; this module does not imply all original text is absent from SQLite.

## Verification

- `python -m unittest tests.test_notes -v` — 12 passed, on Windows/Python 3.15; real temporary files, reopened SQLite, exact projection/no preview writes, filename/content limits, no overwrite/replay, cancellation before/after open, fsync error, KeyboardInterrupt, prepared matching-file refusal, manual change/missing/unknown ID, note observer isolation and real root/target junctions.
- `python -m py_compile autonomous_ai/notes.py tests/test_notes.py` — passed.
- Scoped whitespace/diff review is recorded by the final delivery message; no full suite run by this module.

## Integration and remaining work

Runtime owner wires NOTE goals, action confirmation, safe projection validation and the composite observer; Dashboard owner wires authenticated catalog/read and the explicit draft affordance. Those changes and controller acceptance are outside these owned files. No additional architecture approval requested: implementation follows M20_NOTES_APPROVAL.md. Recommended next step is controller's real Runtime → authenticated action approval → exclusive note → independent-process reopen/read check, followed by a fresh explicitly approved local-model/Web flow. Historical desktop uncertainty remains untouched.
