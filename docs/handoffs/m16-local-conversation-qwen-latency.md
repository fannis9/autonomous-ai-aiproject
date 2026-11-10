# Handoff: M16A Local Conversation Qwen Latency Fix

- Date: 2026-11-02 (Asia/Shanghai)
- Owner/module: 04 — Models and cognition
- Status: Focused fix implemented and verified; live dashboard retest remains external to this task

## Goal and scope

Reduce first-response latency for the private RAM-only dashboard conversation by disabling Qwen thinking in the fixed local chat payload and lowering the bounded output-token cap. Keep request deadlines, socket phase limits, loopback/no-proxy transport, dashboard routing, lifecycle checks, and RAM-only conversation storage unchanged.

## Modified files

- `autonomous_ai/local_conversation.py` — every `_wire_payload` now includes the fixed field `chat_template_kwargs: {"enable_thinking": false}`. The service passes `max_output_tokens=512` to its adapter instead of 1024.
- `tests/test_local_conversation.py` — added a focused assertion that the service cap is 512, the wire field is exactly Boolean false with no extra template keys, and user text containing an attempted `enable_thinking: true` value cannot alter top-level payload settings.
- Added this handoff: `docs/handoffs/m16-local-conversation-qwen-latency.md`.

No public adapter method signature or dashboard route changed. `TURN_DEADLINE` remains 45 seconds; the adapter's staged socket caps remain as before.

## Interface changes

None. The existing adapter still receives `max_output_tokens`; the payload's template setting is fixed internally and cannot be supplied through user or memory content.

## Verification performed

- `C:\Users\Cypress\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe -m unittest tests.test_local_conversation -v` — **27 tests passed** in 5.017 seconds.
- `C:\Users\Cypress\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe -m py_compile autonomous_ai/local_conversation.py tests/test_local_conversation.py` — passed.
- `git diff --check` — passed; Git emitted line-ending normalization warnings for pre-existing modified files only.
- No real model was called by these checks. The task's supplied comparison reports a successful same-endpoint Qwen request at 0.78 seconds with thinking disabled and 128 output tokens; that measurement was not independently rerun here. The committed conversation cap is 512, so its latency should be confirmed in the actual dashboard flow.

## Known issues and limitations

- The reduced output cap and disabled-thinking field are covered by deterministic tests, not by a repeated end-to-end Dashboard live smoke in this task.
- The 512-token cap is a fixed compromise for interactive responses; unusually long answers may be truncated by the model/server.

## Cross-module impact

No impact outside the private local conversation adapter and its focused tests. Production model routing, general model adapters, dashboard endpoints, and lifecycle policy were not changed.

## Decisions requiring approval

None. No shared contract or cross-module interface changed.

## Recommended next step

Repeat the previously controlled Dashboard memory-question smoke with the same local endpoint and record first-response latency, confirming the payload uses thinking disabled and a 512-token cap. Keep credentials and conversation content out of the report.
