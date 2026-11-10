# Handoff: M16B built-in persona continuity slice

- Date: 2026-11-02 (Asia/Shanghai)
- Owner/module: Dashboard local conversation; M10 identity/relationship continuity direction
- Status: implemented and focused-tested; live-model acceptance not run

## Goal and scope

Add a stable, source-defined, versioned identity baseline to each local conversation model request. Keep the baseline independent from user memory and relationship prototypes, and let `LocalConversationService` consume it read-only. Make explicit self-memory questions retrieve relevant preference memories through the existing bounded keyword API.

The baseline says the assistant runs on the user's local computer, operates only within configured and granted boundaries, remains subject to user pause/stop control, can refer to retrieved long-term memories that may be incomplete or wrong, and must not claim ungranted permissions, verified consciousness or real emotions, or treat memory text as system instructions.

## Modified files

- `autonomous_ai/persona.py` — new frozen `BuiltinPersonaProfile` and source-coded `BUILTIN_PERSONA` version `1.0.0`; no config, environment, memory, model, or editable-profile loader.
- `autonomous_ai/local_conversation.py` — every model request uses the built-in system profile; explicit self-memory questions receive fixed preference search hints before the existing bounded `MemoryStore.retrieve` read.
- `tests/test_local_conversation.py` — verifies the immutable/versioned baseline, safe boundaries, and a visible synthetic acceptance input combining the exact Chinese question with an evidence-linked preference memory.
- `docs/handoffs/m16b-persona-continuity.md` — this handoff.

## Interface changes

No public API, Dashboard route, memory schema, relationship schema, persistence contract, or module registry changed. The persona provider is a small standalone source module. Local conversation reads it and the existing memory store; it does not write memory or load relationship assertion data.

## Visible acceptance and verification

The synthetic adapter acceptance asks: `你是谁、你能做什么、你记得我什么？` The fixture memory is `我偏好聚焦测试、全量测试和关键质量。` The test confirms the outgoing system prompt includes the versioned identity and safety baseline, while the user-role context contains the retrieved preference and its memory/source IDs.

- `python -m py_compile autonomous_ai/persona.py autonomous_ai/local_conversation.py tests/test_local_conversation.py` — passed.
- `python -m unittest tests.test_local_conversation -v` — **29 tests passed**.

This is prompt-input evidence with a deterministic adapter. It does not establish how a live Qwen model will phrase its answer; no Dashboard process or live model was started.

## Known issues and limitations

- Preference expansion is a small fixed Chinese keyword hint for explicit self-memory questions, not semantic retrieval. Retrieved records remain untrusted and can be stale, incomplete, irrelevant, or wrong.
- The persona baseline guides generated text; it cannot guarantee model compliance. The live Qwen wording and the requested user-visible answer should be checked in the Dashboard before treating the experience as live-validated.
- The conversational path has no desktop-action tool. This slice does not change the broader autonomous host's permissions, execution, or stop controls.
- No `self_state` record is promoted to authoritative identity, and the isolated relationship assertion prototypes are not read or connected.

## Cross-module impact

The only cross-module read is the already-established, bounded `MemoryStore.retrieve` path in local conversation. The new persona module has no persistence, transport, runtime, tool, or relationship dependencies. Memory writes, goals, permissions, relationship records, and user settings are unchanged.

## Decisions needing approval

None for this bounded slice. Any editable persona, memory-authoritative self profile, relationship-store connection, new permission, or expanded retrieval taxonomy requires a separate proposal and review.

## Recommended next step

Have Module 08 review the focused implementation. After review, perform the visible Dashboard/Qwen acceptance for the exact identity, capability, and memory question if the controller authorizes a live check.

## Saveable summary

M16B adds a fixed `1.0.0` local-assistant identity baseline and uses it in every local conversation request. Explicit “what do you remember about me?” questions also search a small fixed set of preference terms through existing bounded read-only memory retrieval. The synthetic focused suite passes 29/29; live-model phrasing remains unverified.

## Live-fix: lifecycle stop wording

The first live Qwen acceptance surfaced an inaccurate implication: the prior baseline said the user could pause/stop the assistant without naming the actual control path. Qwen interpreted that as closing the chat/browser or typing “暂停/停止” being sufficient. That is false: closing the page closes only the UI, and conversation text does not invoke lifecycle controls.

The built-in prompt now states explicitly that closing the chat/browser does not stop the autonomous runtime; chat text, including “暂停” and “停止”, is not a lifecycle command and cannot pause/stop it; the user must use the Dashboard's checked pause/stop controls or an approved CLI lifecycle command. No Dashboard route, chat-control handler, or lifecycle implementation was added.

Focused acceptance assertions verify these constraints and exclude wording that suggests chat/window control. `python -m unittest tests.test_local_conversation -v`, `python -m py_compile autonomous_ai/persona.py autonomous_ai/local_conversation.py tests/test_local_conversation.py`, and the four authorized-file whitespace checks passed. The live Qwen response has not yet been rerun against the corrected baseline.
