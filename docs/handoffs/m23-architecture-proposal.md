# M23 architecture proposal handoff

Date: 2026-11-03
Status: Proposal delivered for controller review; no implementation or shared interface is approved by this handoff.

## Goal and scope

Propose a single bounded expansion of M22 so a user can select one real local `.txt`/`.md` file in the Web UI, review the full content, authorize the exact source for the configured local model, review/edit a summary candidate, and save one new note through the existing independent per-action approval and verification path. This targets the still-open Stage 2 supported-file workflow. It does not authorize code changes, routes, schema changes, or interface modification.

## Actual repository checks

Read root `AGENTS.md`, current `git status`, `docs/project/PRODUCT_STAGES.md`, `docs/project/M22_NOTE_SUMMARY_APPROVAL.md`, `docs/project/INTERFACES.md`, `autonomous_ai/notes.py`, `note_workflows.py`, `note_workflow_runner.py`, `action_approval.py`, `dashboard.py`, and the relevant Web workflow UI. The working tree is already broadly dirty and contains M22 source/UI implementation, approval changes and unrelated work. No pre-existing changes were modified or cleaned. M22 is documented as Stage 2 bounded acceptance on 2026-11-03; its 17-character summary was identical to source, so broader file handling and summary quality remain open.

Existing notes accept at most 16,000 characters / 64,000 UTF-8 bytes, validate a filename basename, use guarded no-follow/reparse checks for server-side note reads, create outputs exclusively and independently read them back. M22 workflow source currently must be a verified `note_id`; workflow/candidate state and events are metadata-only while candidate body lives in a private sibling directory. Dashboard workflow requests use authenticated JSON POST; candidate-edit body cap is 131,072 bytes. Runtime uses a fixed local loopback model call and an existing per-action `workspace_create_note` approval.

## Proposed files and interfaces

- Added proposal: `docs/project/M23_FILE_SUMMARY_PROPOSAL.md`.
- No code, `INTERFACES.md`, tests, service or shared interface was changed.
- Proposal recommends browser-native one-file selection and bounded byte upload to a fixed route. It does not accept or open arbitrary server paths. It defines UTF-8 and size rules, private source staging, restart revalidation, split authorization gates, CAS/reconciliation, module ownership and one end-to-end acceptance case.
- All new shared interfaces and persistence semantics are explicitly pending controller approval.

## Key boundary and decisions for controller

The proposed browser file picker sends bytes through a fixed authenticated local route; there is no server directory scan or arbitrary path. Since browsers do not reliably reveal a real path, the server cannot attest a selected file was not reached through an OS symlink. Decide whether that user-mediated selection is acceptable or whether the scope should expand to a native picker/helper. Confirm size/encoding caps, terminal source retention and Windows ACL acceptance. Approve the discriminated source descriptor and durable staged-file reconciliation before any implementation starts.

## Known issues and cross-module impact

M23 changes the M22 source data contract from verified note ID to a discriminated source kind/revision/hash. It spans notes/data, runtime/model, Web, security review and final controller integration. Filesystem staging cannot be transactionally atomic with SQLite; proposal uses a durable stage intent, exclusive create, hash/readback and explicit recovery. Existing action approval must bind workflow snapshot in the same decision transaction as the durable decision, as specified by the M22 security review. No source or draft retention policy is implemented or assumed.

## Verification

Documentation-only review. No tests were run, no service was started, and no files beyond the two authorized proposal documents were written. Required doc check: `git diff --check`; changed paths must remain exactly these two new documents.

## Recommended next step

Controller resolves the four decisions in the proposal. If approved, delegate the source repository/data interface first; runtime and Web wait for its exact signatures and controller-approved contract.
