# M39B document workflow — implementation handoff

## Goal and result

Extend the existing M23 local file-summary workflow to PDF and Office documents by reusing Microsoft MarkItDown 0.1.9. The Web flow now accepts `.pdf/.docx/.pptx/.xlsx`, preserves the exact original bytes and exact converted Markdown separately, previews the full bounded conversion and requires an exact signed model-read authorization. It does not introduce new format parsers, a second workflow engine, automatic model access or automatic note saving.

## Modified files

- `autonomous_ai/config.py`
- `autonomous_ai/document_conversion.py`
- `autonomous_ai/note_workflows.py`
- `autonomous_ai/note_workflow_runner.py`
- `autonomous_ai/dashboard.py`
- `autonomous_ai/dashboard_static/index.html`
- `autonomous_ai/dashboard_static/app.js`
- `autonomous_ai/synthetic_acceptance.py`
- `tests/test_document_conversion.py`
- `tests/test_note_workflows.py`
- `tests/test_note_workflows_dashboard.py`
- `tests/test_note_workflows_ui.cjs`
- the M39 research, interface, approval, product-stage and status documents

## Interface changes

`Settings.document_converter_python` is loaded from `AUTONOMOUS_AI_DOCUMENT_CONVERTER_PYTHON`; absence keeps document conversion unavailable. A document import becomes `source_kind=converted_document`. Durable metadata binds the original hash/size/format and `markitdown` version 0.1.9 to the existing converted-text hash/size/character descriptor. Private files use `<source_id>.original.<format>` and `<source_id>.source`; content is absent from state, events and ordinary snapshots. `source-preview` returns the complete bounded Markdown, and `authorize` must echo all original/conversion fields plus the signed preview token.

## Verification

```text
python -m unittest tests.test_note_workflows_dashboard.NoteWorkflowDashboardTests.test_converted_document_import_previews_and_authorizes_exact_conversion tests.test_note_workflows.NoteWorkflowTests.test_converted_document_preserves_original_and_authorizes_exact_markdown tests.test_document_conversion
Ran 6 tests — OK

node --test tests/test_note_workflows_ui.cjs
1 test — passed

python -m py_compile autonomous_ai/config.py autonomous_ai/document_conversion.py autonomous_ai/note_workflows.py autonomous_ai/note_workflow_runner.py autonomous_ai/dashboard.py
exit 0
```

The disposable real Dashboard smoke used `work/markitdown-0.1.9/Scripts/python.exe` and `work/markitdown-probe/probe.xlsx`. It preserved the 4,870-byte original digest and produced 73 bytes/characters of Markdown containing `Integrate MarkItDown` and `Ready`. No model was called and no formal note was written. This smoke exposed and fixed the original private filename initially losing the format suffix required by the upstream converter.

## Known limits and cross-module impact

The installed tool environment is host-local evidence rather than a packaged dependency, and subprocess isolation is not an OS sandbox. Product imports intentionally support only four document suffixes even though the lower-level adapter can convert more. Converted Markdown must fit the existing 16,000-character/64,000-byte M23 bound and is never truncated. The production Dashboard was not restarted, no production database was accessed and no real user document was read.

The runner reuses the existing uploaded-file capacity preflight and authorization/save gates. No desktop, goal authority, cloud route or generic filesystem capability changes. No further architecture decision is required for this bounded integration.

## Recommended next step

Configure the production host with the pinned converter executable, restart only the Dashboard/host under an explicit deployment task, then let the user choose one non-sensitive real document. Complete preview, explicit local-model read authorization, candidate review, separate save approval, independent readback and restart/no-replay verification. After that acceptance, begin the already selected Cua Driver read-only desktop preflight rather than building another Windows automation backend.
