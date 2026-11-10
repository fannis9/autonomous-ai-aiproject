# M39A MarkItDown adapter — implementation handoff

## Goal and result

Stop building file-format parsing locally and introduce a bounded adapter around Microsoft MarkItDown 0.1.9. The adapter works from the Python 3.15 main process by spawning a pinned Python 3.12 isolated runtime.

## Modified files

- `autonomous_ai/document_conversion.py`
- `tests/test_document_conversion.py`
- `docs/research/UPSTREAM_REUSE_REFRESH_2026-11-04.md`
- `docs/project/M39_DOCUMENT_CONVERSION_APPROVAL.md`
- `docs/project/INTERFACES.md`
- `docs/project/PRODUCT_STAGES.md`
- `docs/project/STATUS.md`
- `docs/handoffs/m39-markitdown-adapter.md`

## Interface

`MarkItDownConverter(python_executable, allowed_root, scratch_root, ...)` accepts one private regular path and returns `DocumentConversionResult` containing the closed format/engine/version fields, exact original/output hashes and sizes, character count and converted Markdown. `DocumentConversionError.code` is fixed and never includes parser output.

The child process uses `python -I`, imports MarkItDown only after checking the installed distribution equals `0.1.9`, constructs `MarkItDown(enable_plugins=False)`, converts an exact private byte snapshot and writes UTF-8 Markdown to a private output file. The parent enforces root/reparse/file identity, 16 MiB input, 2 MiB output and 45-second defaults. The child environment contains no inherited API keys or proxy configuration.

## Verification

```text
python -m py_compile autonomous_ai/document_conversion.py tests/test_document_conversion.py
python -m unittest tests.test_document_conversion -v
Ran 4 tests — OK
```

The unit tests cover exact version/isolation invocation, hashes and bounds, outside/unsupported/empty/oversize input rejection, timeout/nonzero/missing/oversize output mapping and Windows symlink rejection.

A real local compatibility probe used `work/markitdown-0.1.9/Scripts/python.exe` with MarkItDown 0.1.9 and its PDF/DOCX/PPTX/XLSX extras. It converted generated `.xlsx` and `.pptx` files successfully. The Excel output preserved a sheet heading/table; the PowerPoint output preserved slide number, title and body. No product data or model call was involved.

## Historical Phase A limits and superseding handoff

At this Phase A handoff the adapter was not connected to Dashboard/M23. M39B has since added original+converted private persistence and explicit preview/authorization for `.pdf/.docx/.pptx/.xlsx`; see [m39-document-workflow.md](m39-document-workflow.md). The tool environment is still not packaged, and process isolation is not an OS sandbox. Cua Driver read-only preflight remains the next desktop-reuse task after real-user file-workflow acceptance.
