# M39 — upstream document conversion approval

Date: 2026-11-04. Status: Phase A adapter and Phase B Web/private-workflow integration implemented and locally probed; real-user model/save acceptance remains open.

## Approved Phase A

Adopt Microsoft MarkItDown 0.1.9 rather than implementing PDF/Office parsers. `MarkItDownConverter` may invoke an explicitly configured Python 3.10–3.14 executable in isolated mode for one regular file under a fixed private root. Supported local formats are `.pdf`, `.docx`, `.pptx`, `.xlsx`, `.xls`, `.html`, `.htm`, `.csv`, `.json`, `.xml` and `.epub` at the adapter boundary.

The adapter must snapshot and hash the input before conversion, use only a private scratch directory, enforce fixed input/output/time limits, require the exact package version, disable plugins, omit inherited secrets/proxies, reject links/reparse points/out-of-root paths and expose only fixed failure codes. No URL, cloud service, OCR/vision plugin, arbitrary MarkItDown plugin or model client is approved.

## Delivered Phase B integration

The existing M23 Web workflow now accepts user-selected `.pdf`, `.docx`, `.pptx` and `.xlsx` files up to 8 MiB when `AUTONOMOUS_AI_DOCUMENT_CONVERTER_PYTHON` points to the pinned tool runtime. It stores the original bytes and converted Markdown as separate private files, persists metadata only, binds both hashes plus the exact converter/version, displays the complete bounded Markdown and requires an explicit authorization for that exact conversion before the local model may read it. Conversion never grants save approval and retains the existing candidate preview, separate note-write approval, independent readback and no-replay behavior.

The product path does not silently truncate, summarize during conversion, infer permissions or treat conversion success as model-output correctness. The generated Markdown must also fit the existing 16,000-character/64,000-byte workflow source bound; otherwise import fails closed. Original filenames are metadata only and private storage uses deterministic opaque names while retaining the validated format suffix needed by MarkItDown.

## Remaining acceptance and packaging

A disposable Dashboard smoke converted the generated 4,870-byte `probe.xlsx` through the real MarkItDown 0.1.9 environment and returned a complete 73-byte Markdown table containing the fixture values. It did not call a model or write a formal note. The first Stage 2 checkbox remains open until a user-selected real document is previewed, explicitly authorized for the local model, summarized, separately approved for save, independently read back and verified across restart.

The installed `work/markitdown-0.1.9` environment is compatibility evidence, not a committed release artifact. Production packaging and a configurable executable path remain required.
