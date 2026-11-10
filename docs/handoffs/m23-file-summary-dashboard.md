# M23 file-summary Dashboard handoff

Date: 2026-11-03 (Asia/Shanghai)
Owner: 08 Dashboard/Web
Status: bounded Web integration implemented; not production-ready pending 03 ACL completion and 01 clearance.

## Goal and scope

Connect the approved browser-selected one-file M23 source flow to 03's frozen `NoteWorkflowRepository` APIs. The browser uploads one selected `.txt`/`.md` file as strict JSON/base64 to an authenticated fixed loopback route. Import stages only a private snapshot. It does not authorize model access. The user sees the complete decoded snapshot and metadata before a separate signed source authorization; M22 candidate review/edit and independent save approval remain unchanged.

No production service was restarted, no production file was selected/uploaded, and no production `data` content or ACL was touched. Runtime/model/approval/data modules were not edited.

## Modified files

- `autonomous_ai/dashboard.py`
- `autonomous_ai/dashboard_static/index.html`
- `autonomous_ai/dashboard_static/app.js`
- `autonomous_ai/dashboard_static/style.css`
- `tests/test_note_workflows_dashboard.py`
- `tests/test_note_workflows_ui.cjs`
- `docs/handoffs/m23-file-summary-dashboard.md`

## Route and API integration

- Added only `POST /api/note-workflows/source/import`, with the exact JSON keys `workflow_id`, `request_id`, `filename`, `content_base64`. It accepts no path, URL, folder, model, destination or additional field.
- Route request limit is 96 KiB before JSON parsing; existing strict JSON, unique `Content-Length`, no `Transfer-Encoding`, exact Host/Origin/control token and bounded request deadline remain in force. Base64 is standard, padded, strict and canonical: the decoded bytes must re-encode exactly. Decoded nonempty bytes are capped at 64,000 before calling `stage_uploaded_source_checked`; invalid text/extension errors return 400.
- Import passes raw bytes to the data API and returns its metadata-only stage receipt. Full bytes are never added to generic snapshots or events by Dashboard. All HTTP responses use the existing `Cache-Control: no-store` bounded response path.
- Uploaded-file `source-preview` calls `read_staged_source`, returns the full decoded body only in that authenticated response, and signs the preview summary with workflow/version, source kind/opaque ID/revision, basename, raw byte count, character count, BOM flag, raw-byte SHA-256 and local model. Authorization re-reads the staged descriptor server-side to reconstruct the same complete signed summary, then forwards the API's exact binding fields (`source_kind`, `source_id`, `source_revision`, `source_filename`, `source_utf8_bytes`, `source_bom`, hash/model/version and confirmation). The data API performs the authoritative comparison and atomic authorization/goal transition.
- Existing note-source preview/authorization retains its original request fields, digest and UI path. M23 does not create an alternate save flow; candidate preview/edit/save continues through M22's existing separate gates.

## UI behavior

- Added a native single-file input restricted to `.txt`/`.md` and a single explicit “import as private snapshot” action. The browser submits only `File.name` and bytes; it does not send or inspect a client path.
- After import the UI requests a fresh full staged-source preview. It displays basename, raw bytes, decoded characters, raw-byte hash, detected UTF-8 BOM, local model, source revision, and the retention notice that this is a local private snapshot retained on close/cancel and not changed when the original file changes.
- The source body is rendered as literal `textContent` in a bounded `<pre>`. Upload/preview leave the authorization checkbox unchecked. A separate user confirmation submits the signed token and exact uploaded source descriptor. On successful authorization the preview body is cleared from the page.
- The source preview has an explicit close action that clears the rendered source body and confirmation state without deleting the retained local snapshot.
- The legacy verified-note dropdown and source preview remain available. Both source types continue into the same M22 candidate/save UI.
- Added fixed UI messages for source validation/stage errors and 02's approved context-preflight error codes. A context preflight failure does not claim the body was never sent to the local preflight endpoint; it says summary generation did not start or the request was not truncated/rerouted.

## Verification actually performed

- `node tests/test_note_workflows_ui.cjs` — passed after file-picker, upload/preview, explicit authorization, BOM/retention display, exact descriptor request and old note workflow assertions were added.
- `node --check autonomous_ai/dashboard_static/app.js` — passed.
- Bundled Python 3.12 `-m py_compile autonomous_ai/dashboard.py tests/test_note_workflows_dashboard.py` — passed.
- After 03 completed its ACL update, `tests.test_note_workflows_dashboard` — **6 tests passed**. This includes source upload and full source preview over the ephemeral test HTTP server, `no-store`, descriptor-bound authorization, exact replay/conflict, strict auth/headers, request cap, canonical base64, path/extra-field/NUL rejection, bad-request mapping, public snapshot privacy, and unchanged M22 note workflow routes.
- `tests.test_note_workflow_runner` — **18 tests passed**, covering the existing M22 note source path plus M23 uploaded-source source-kind binding, post-model-lease revalidation, context preflight, save approval and no-replay behavior.
- Earlier, while 03's ACL changes were in progress, one Dashboard suite run failed in disposable fixtures with `PermissionError: private workflow ACL could not be verified`. No data-layer code was changed here. The suite passed after 03 reported ACL completion; the earlier transient failure is retained in this record for an accurate audit trail.
- No production service, model, or real file upload was used.

## Cross-module impact and known gates

- This consumes the exact API in `docs/handoffs/m23-file-source-data.md`; no public method or persistence meaning was changed. `source_chars` is included in the signed preview summary and reconstructed from the verified stage on authorization; the data API intentionally binds its exact frozen argument set, while raw hash and byte size identify the original snapshot.
- 02 owns source-kind dispatch and model-lease revalidation/preflight. This Dashboard code does not initiate model inference. 03's data/ACL implementation and the focused integration fixtures now pass; 01's explicit ACL gate clearance is still required before production staging/live Web acceptance.
- Live browser preview, production service-account effective-access evidence, model preflight against the real local server, local summary quality, final action approval, independent output readback and restart behavior remain unverified. This handoff does not claim M23 is safe for production or accepted end to end.

## Decisions and next step

- No new approval decision is needed within the authorized Web scope. The approved 96 KiB request limit, 64,000-byte raw limit, 16,000-scalar limit, initial-BOM handling and retained-private-snapshot notice are followed.
- Next: have 01 review and clear the ACL gate and exact integrated diffs. Only then may the controller perform the separately authorized real Web acceptance. Do not start a production service or stage a real source before that clearance.
