# MaiBot and DeepSeek Harness: references for the original aiproject

Read-only design comparison, 2026-11-03. Primary references: [MaiBot repository](https://github.com/Mai-with-u/MaiBot), prior [MaiBot source audit](MAIBOT_DESIGN_AUDIT.md) at revision `2a9af62cec37035d29237acbe2cf3adceb700b27`, [DeepSeek Harness architecture](https://github.com/deepseek-ai/deepseek-harness/blob/master/docs/architecture.md), and the current [six-stage product tracker](../project/PRODUCT_STAGES.md). The upstream repositories continue to change; this document does not claim that a static review proves their runtime behavior.

| Upstream mechanism | Useful local application | Stage / constraint |
| --- | --- | --- |
| MaiBot source-linked memory, metadata first and rebuildable retrieval indexes | Keep durable evidence and source IDs authoritative; improve retrieval as a derived index | Stage 3, after M22; summaries and inferred relationships remain reviewable claims |
| MaiBot bounded conversation queues, style/person context and proactive timing | A desktop-centered interaction stream with user-controlled silence and bounded suggestions | Stages 3–5; user preference and authority must remain explicit |
| MaiBot computer bridge operation IDs, pause/takeover and unknown-result handling | Preserve per-action identity, interruption and no-replay rules across additional desktop capabilities | Stage 2/4; each action needs its own outcome evidence |
| DeepSeek Harness service/provider/consumer seams and explicit capability graph | Keep model, note/file tool, approval, scheduler and Web as replaceable interfaces with one owner for each authority | M22 and later; no need to import its plugin runtime into this Python project |
| DeepSeek Harness durable session facts versus live agent/capability events | Separate replayable facts from process-local UI updates and transient model inputs | Stages 2–3; event payload privacy contract still applies |
| DeepSeek Harness scoped tool registry and guarded execution pipeline | Bind tool availability and execution policy to the task and permission scope | Stages 2–4; model output cannot register tools or grant permission |
| DeepSeek Harness profile composition | Later allow a small number of explicit desktop modes, such as observe, assist and paused | Stage 4/5; do not introduce a large configuration/plugin tree for the first workflow |

M22's fixed note-summary workflow is a first seam exercise: one source ID and hash, one local model invocation, one candidate, and one approved save action. Its current task is to make that path work and verify it; adopting a general plugin engine now would not complete the user-visible workflow sooner.

MaiBot is GPL-3.0, while DeepSeek Harness declares MIT. These references are architectural ideas only. Do not copy MaiBot implementation, prompts, schemas or close adaptations into this project without a separate license decision. No upstream code was copied for this note.
