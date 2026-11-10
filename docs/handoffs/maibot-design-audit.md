# Handoff: MaiBot Design Audit for Module 10

- Date: 2026-10-30 (Asia/Shanghai)
- Owner/module: 10 — Experience, self, and relationship continuity
- Status: Delivered; read-only architecture study

## Goal and scope

Inspected MaiBot `main` at `2a9af62cec37035d29237acbe2cf3adceb700b27` via a shallow clone in the OS temporary directory. Reviewed the requested memory/episode, person/profile, learner, heart-flow/focus, plugin, ACP/MCP, computer, and dashboard paths. No external source files were copied into this project; no production code, interfaces, contracts, or tests changed.

## Modified files

- `docs/research/MAIBOT_DESIGN_AUDIT.md` — detailed subsystem comparison and recommendations.
- `docs/handoffs/maibot-design-audit.md` — this handoff.

## Interface changes

None.

## Verification performed

- Confirmed source revision with `git -C "$env:TEMP/maibot-readonly-audit" rev-parse HEAD` → `2a9af62cec37035d29237acbe2cf3adceb700b27`; branch `main`.
- Inspected root `LICENSE` and `src/A_memorix/LICENSE`; GPL-3.0 reuse gate is documented.
- Inspected project `git status` before work; existing changes preserved.
- `git diff --check --no-index NUL docs/research/MAIBOT_DESIGN_AUDIT.md` and `git diff --check --no-index NUL docs/handoffs/maibot-design-audit.md` — both completed with no whitespace errors (Git emitted only line-ending notices).
- No tests run; this is static research.

## Findings and priority

1. Reuse only architectural principles: source provenance, metadata/index separation, deterministic lifecycle policy, bounded queues/checkpoints, and explicit unknown outcome/no replay.
2. First implementable task: after 00/01/02/03/08 approve exact event allowlist and fields, test a pure deterministic episode projector over safe goal/lifecycle metadata; no DB schema/write, model call, or API change.
3. Relationship facts/preferences need explicit user assertion, provenance, correction/deletion, expiry and review semantics before storage design.
4. Defer vector/graph retrieval and reject MaiBot dependencies, chat persona/attention drift, proactive messaging, broad plugins, ACP/MCP execution and desktop expansion for current scope.
5. GPL-3.0 compatibility review is a formal gate before any future code port, close adaptation, or dependency choice.

## Known issues and limitations

Static review only; no services/tests were run and no full call graph/security audit was attempted. MaiBot’s episode segmentation is LLM-based and chat-derived; profile writeback includes automatic extraction; plugin capability registration is not equivalent to per-action confirmation. See detailed report for exact paths and limits.

## Cross-module impact

Potential later collaborators: 01 for contracts/license gate; 02/03 for deterministic event projection and provenance; 04/06 for model and relationship authority boundaries; 05/08 for computer and UI safety review. No current code impact.

## Decisions requiring approval

Before implementation, modules 00/01/02/03/08 should approve the event allowlist and projection/persistence boundary. Any future code reuse requires a separate GPL-3.0 compatibility decision. No project charter or shared interface update is proposed in this task.

## Recommended next step

Have the controller review the subsystem decisions in `docs/research/MAIBOT_DESIGN_AUDIT.md`, then authorize one pure-function, deterministic projector/test task with a fixed, reviewed event allowlist.
