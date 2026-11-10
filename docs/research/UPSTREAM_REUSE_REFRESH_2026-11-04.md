# Upstream reuse refresh — 2026-11-04

Goal: shorten the path from the current safety/persistence foundation to a useful desktop assistant by adopting maintained upstream components instead of implementing commodity parsers, desktop backends, vector indexes or provider routers locally. This is a source/licence/fit review, not blanket authority to install or expose every upstream capability.

## Decisions

| Need | Upstream | Licence / boundary checked | Decision |
| --- | --- | --- | --- |
| PDF and Office extraction | [Microsoft MarkItDown](https://github.com/microsoft/markitdown) | MIT; Python 3.10–3.14; local built-in converters; plugins disabled by default | **Adopt now** through a pinned isolated Python 3.12 subprocess. Do not implement format parsers locally. No cloud Document Intelligence, OCR plugin or URL input. |
| Windows/native GUI automation | [Cua Driver](https://github.com/trycua/cua/tree/main/libs/cua-driver) | Base Driver/CLI is MIT; optional perception artifacts have separate AGPL/Apache terms | **Adopted incrementally.** M40 uses only a pinned no-screenshot UIA observation call. Prefer its fresh target/capture IDs and verification primitives for later actions over adding bespoke Win32 actions. Do not install Cua Spaces, Bench or the optional perception extension. |
| General desktop planning/evaluation | [Agent-S](https://github.com/simular-ai/Agent-S) | Apache-2.0 repository | **Reference only.** Reuse evaluation/task-decomposition ideas, not its broad action loop; this project's confirmation, durable receipts and no-replay authority stay outside the model. |
| Local semantic memory index | [sqlite-vec](https://github.com/asg017/sqlite-vec) | MIT/Apache-2.0; SQLite extension | **Defer until measured retrieval failure.** If adopted, embeddings/index remain rebuildable derivatives; SQLite evidence rows remain canonical. |
| Multi-provider model routing | [LiteLLM](https://github.com/BerriAI/litellm) | Large fast-moving gateway with directory-specific licensing and broad dependencies | **Defer.** The current local/cloud interfaces are already OpenAI-compatible. Re-evaluate only when two real providers must be routed; perform an exact version/licence review first. |
| Conversation/memory/personality patterns | [MaiBot](https://github.com/Mai-with-u/MaiBot) | GPL-3.0 | **Architecture reference only.** Keep chat-stream scheduling, source-linked memory and review concepts; do not copy/import source, prompts or schemas without a GPL distribution decision. |
| Capability/module composition | [DeepSeek Harness](https://github.com/deepseek-ai/deepseek-harness) | MIT | **Continue adapting interfaces.** Use provider/consumer seams and scoped capability graphs; do not import a second runtime merely to duplicate the existing lifecycle. |
| Broader Windows action safety | [dcc-cua](https://github.com/dcc-mcp/dcc-cua) | MIT release bundles; current v1.17.0 pins Cua Driver 0.38.0 | **Reference after M41 acceptance.** It has exact-window grants and sensitive application/control policy, but adopting it now would introduce a second host protocol plus a separate Windows UIA worker over capabilities already owned here. Re-evaluate for general application scope rather than delaying the controlled WPF milestone. |

## Immediate acceleration plan

1. M39A (implemented): version-pinned MarkItDown subprocess adapter with private-root restriction, exact snapshot hashing, size/time bounds, fixed errors, plugins off and no inherited secrets/proxies.
2. M39B (implemented; real-user acceptance open): extend the existing Web file-summary workflow to `.pdf/.docx/.pptx/.xlsx` by storing the original private snapshot and the exact converted Markdown separately, showing both hashes/converter version, and asking the user to authorize the converted text before the local model sees it.
3. M40 (implemented; live acceptance open): probe signed Cua Driver 0.38.0 and add a deny-by-default, no-screenshot supervisor observation adapter. Keep Cua's optional perception extension absent.
4. M41 (implemented; live acceptance open): reuse Cua's fresh `element_token`, background `set_value` and independent `verify_state` behind the existing approval/budget/no-replay contract. Use a dedicated action-daemon socket because upstream snapshots invalidate old tokens across sessions. General use remains closed until password fields can be authoritatively excluded.
5. Do not add vector memory, a graph database, LiteLLM, LangGraph or a plugin marketplace until a measured product requirement makes the current smaller component inadequate.

## M39A host evidence

The main project interpreter is Python 3.15.0, outside MarkItDown's declared range. A separate Python 3.12.14 environment was created at `work/markitdown-0.1.9` and pinned to `markitdown[pdf,docx,pptx,xlsx]==0.1.9`. The adapter successfully converted generated local `.xlsx` and `.pptx` fixtures, returning bounded Markdown plus original/output SHA-256 metadata. No model, network source, cloud API, plugin or product data was used.

This environment is a local compatibility probe, not a portable installation mechanism. Deployment must provision an independently controlled Python 3.10–3.14 tool environment and configure its executable explicitly.

## Security notes

MarkItDown's own documentation warns that it performs I/O with the process's privileges and that untrusted inputs must be restricted. The adapter therefore accepts only a regular non-reparse file under a fixed private root, snapshots bytes before conversion, invokes `python -I`, disables plugins, pins the exact package version, removes inherited API keys/proxy variables, uses a private scratch directory, enforces input/output/time limits and never returns parser stderr. This is process isolation, not a Windows sandbox; the implemented M39B product path keeps document uploads user-selected and local-only.

Cua Driver is a capability surface, not an authority system. Any future adapter must keep this project's explicit user confirmation, goal/tool budgets, durable prepare receipt, exact outcome verification, uncertain-state handling and no replay. Upstream installation does not grant permission to act.

## M40 host evidence

The current stable upstream SemVer release was `cua-driver-rs-v0.38.0` (GitHub marks all monorepo component releases as prereleases to avoid moving the repository-wide Latest pointer). The Windows x64 bare-binary asset matched GitHub SHA-256 `5edaa74d0afa1b55a9668dbc4f32736507bd2bd4d75b18ca1dc8881bb12402b5`; all shipped EXEs had valid `Cua AI, Inc.` Authenticode signatures. `doctor` confirmed interactive Session 1, the attached `Default` desktop and a usable UI Automation COM object. The daemon stayed stopped and no `list_windows` or `get_window_state` content call was made.

The upstream CLI exposes many mutation tools in its default standard mode, so the project does not rely on client discipline alone. `config/cua-driver-observe-only-policy.yaml` is deny-by-default and admits only the precise no-screenshot bounded tree request emitted by `CuaDriverObserver`. The project's own observation-scope gate still runs before that request. Optional perception remains absent because its packaged detector includes AGPL-3.0-only material and is unnecessary for this first semantic UIA slice.

The exact release source (`policy.rs` at commit `85e2b1318bd77ccf3cfa88ccdf875a4bb7eaed19`) was also checked rather than inferring policy behavior from examples. Its YAML evaluator requires every constraint named by a matching rule, compares `allowed` against typed JSON values, applies numeric min/max checks to the supplied values and denies tools without a matching allow entry. The current adapter supplies all five constrained fields and keeps PID/HWND as target selectors; the live-daemon policy-load check remains part of M40 acceptance rather than being simulated locally.

The same pinned source's `cli.rs` was checked for the M41 subprocess boundary. For daemon-backed `call`, it extracts `result.structuredContent` and prints that object directly as JSON, falling back to text content only when structured content is absent. The M40/M41 parsers therefore correctly consume tool fields at the top level; no speculative wrapper-unpacking compatibility layer was added.
