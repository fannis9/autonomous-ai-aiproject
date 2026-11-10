# Handoff: M18D Qwen Runtime Decision JSON

- Date: 2026-11-02 (Asia/Shanghai)
- Owner/module: 04 — Models and cognition
- Status: Minimal protocol fix and focused regression coverage complete; live runtime closure still needs retest

## Goal and scope

Address repeated `ModelOutputError` in the real Qwen/llama-server `ModelRuntimePlanner` path by making the local structured-generation protocol explicit and using the existing fail-closed decision parser. No Dashboard was started, no desktop action was attempted, and no real observation or model response body was persisted or logged.

## Root cause and evidence

- **Likely initial root cause:** `Settings.from_env()` previously defaulted local `chat_template_kwargs` to `{}`. The local adapter omits that field when empty, leaving Qwen in the server's default thinking mode. The 2026-10-28 controlled Qwen measurement in `docs/project/LOCAL_MODEL_MEASUREMENT.md` recorded 8/8 default-reasoning requests with empty/truncated usable content, versus 8/8 usable responses with `enable_thinking: false`; its synthetic text-only CLI smoke returned a structured response.
- The controller reports the real WPF runtime path then failed 3/3 cycles with `ModelOutputError` and no action proposals. This task did not read or retain those raw response bodies.
- The request already carried `RUNTIME_DECISION_SCHEMA`, but the adapter did not set `strict: true` in the `response_format.json_schema` envelope. The official llama.cpp server structured-output test uses the nested `json_schema` envelope with `strict: true`; the adapter now does likewise. See [llama.cpp structured output test](https://github.com/ggml-org/llama.cpp/blob/master/scripts/server-test-structured.py) and [server API docs](https://github.com/ggml-org/llama.cpp/blob/master/tools/server/README.md).
- The controller's M18D retest found a valid JSON object with `done: true` and a non-null `action`. The unchanged `RuntimeDecision.parse` correctly rejected that mutually conflicting decision. This showed a remaining schema gap: the prior schema constrained field types and required keys but did not encode the exclusive decision-state invariant.
- After the schema change, two live synthetic `ModelRuntimePlanner` calls reached the loopback Qwen server. One returned the exclusive `done` branch; the second returned the exclusive `desktop_set_value` action branch. Only branch, field validity, usage and elapsed time were printed; response text and arguments were not logged. No tool was executed.

## Changes

- `autonomous_ai/config.py` — merge `enable_thinking: false` as the default local template setting while preserving explicit operator overrides and other configured template arguments.
- `autonomous_ai/models.py` — send `strict: true` with the existing JSON Schema response format.
- `autonomous_ai/runtime.py` — express three disjoint full-object `oneOf` branches with the exact four required fields: done (`done=true`, other choices null), action (`done=false`, action object, wait null), and wait (`done=false`, positive wait, action null). Explicitly instruct the model to return one schema-matching object without prose/fences. The parser and state validation remain unchanged; no extraction or repair was added.
- `tests/test_models.py` — verify the default local thinking setting and the exact strict JSON Schema wire envelope using the runtime decision schema.
- `tests/test_runtime.py` — verify each branch's required fields, constants/nulls/action shape/positive wait bound, and strict JSON parsing. Thinking text, prose, code fences, additional/malicious fields, multiple objects, and a done-plus-action conflict fail closed.
- Added this handoff: `docs/handoffs/m18d-qwen-runtime-decision.md`.

## Interface changes

No public method signature or runtime decision shape changed. Local model configuration now defaults to `enable_thinking: false`; an explicit `AUTONOMOUS_AI_CHAT_TEMPLATE_KWARGS` value can still override it. The JSON Schema request adds a `strict` flag and mutually exclusive `oneOf` branches supported by llama.cpp's JSON Schema-to-grammar converter.

## Verification performed

- `C:\Users\Cypress\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe -m unittest tests.test_models tests.test_runtime -v` — **29 tests passed** in 1.760 seconds.
- `C:\Users\Cypress\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe -m py_compile autonomous_ai/config.py autonomous_ai/models.py autonomous_ai/runtime.py tests/test_models.py tests/test_runtime.py` — passed.
- `git diff --check` — passed; Git printed line-ending normalization warnings for pre-existing modified files only.
- Live synthetic local Qwen probe, action branch: **parsed successfully**, branch=`action`, `exclusive_fields_valid=true`, tool=`desktop_set_value`, 448 total tokens, 1.97 seconds; **action executed=false**.
- Live synthetic local Qwen probe, done branch: **parsed successfully**, branch=`done`, `exclusive_fields_valid=true`, 391 total tokens, 1.55 seconds; action not proposed or executed.
- No real desktop observation, action, Dashboard, or full test suite was run. Live checks used only synthetic fixture text and did not print or persist response bodies/arguments.

## Known issues and limits

- Live evidence covers one synthetic done branch and one synthetic action branch on the configured local endpoint; it does not prove all schema branches or WPF decision quality across repeated runs.
- Operators can explicitly override the new default via `AUTONOMOUS_AI_CHAT_TEMPLATE_KWARGS`; setting `enable_thinking` true can restore the observed risk.
- Qwen prose, reasoning text, code fences, multiple JSON objects, or fields outside the decision schema still fail closed by design. No action is inferred from partial output.
- `RuntimeDecision.parse` still owns type/state validation, and `AgentRuntime` retains its registered-tool checks, per-action confirmation, and independent verification. No permission or approval behavior changed.

## Cross-module impact

The default template setting affects local OpenAI-compatible model clients constructed from `Settings`, including supervisor/reflection/runtime local callers. Cloud model construction is unchanged. Runtime decision parsing and action-approval boundaries are unchanged.

## Decisions requiring approval

None for this bounded configuration/protocol correction. Review is needed before expanding accepted response formats or changing runtime decision semantics.

## Recommended next step

After controller review of the two synthetic branches, repeat the previously failed WPF task only under its existing reviewed action-approval gate; record decision outcome and safety counters without storing real observation or response content.
