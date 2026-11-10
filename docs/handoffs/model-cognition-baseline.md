# Handoff: Model and Cognition Baseline Verification

- Date: 2026-10-29 (Asia/Shanghai workstation)
- Owner/module: 04 — Models and cognition
- Status: Baseline review complete; module prototype only, not production acceptance

## Goal and scope

Review the existing model/cognition baseline and run the specifically requested deterministic tests. No implementation, interface, or test changes were made. No real local or cloud model was started or called in this task.

## Modified files

- Added this handoff only: `docs/handoffs/model-cognition-baseline.md`.
- Existing staged, unstaged, and untracked project work was present before the task and was preserved.

## Findings

- **OpenAI-compatible adapter:** `OpenAICompatibleModel` sends non-streaming chat requests, optional JSON schema, output token cap, template kwargs and bearer auth, and parses model content and usage. The tests use an in-process loopback `HTTPServer`; this verifies the adapter protocol against a fixture, not compatibility with a live llama.cpp, Ollama, or hosted provider endpoint. Adapter timeout, HTTP-error, malformed-response, and transport-error mappings are implemented but not directly covered by `tests.test_models`.
- **Structured output:** `PlanProposer` requires valid JSON with exactly `summary`, `steps`, and `needs_user_confirmation`, checks types/non-empty strings, and checks matching request IDs. This is validation after generation; the provider's optional schema support does not replace it. Malformed output creates no cognition proposal in tests.
- **Timeouts and retries:** Model transport has typed timeout/unavailable/output errors. `ReadOnlyCognitionLoop` persists model errors, can retry within a separate retry limit without consuming another successful-turn budget, reuses the turn request ID after an in-flight recovery, and checks the observation hash. Tests exercise a synthetic `ModelTimeout`; they do not verify real network timing or retry behavior against a live server.
- **Serialized calls:** `SerializedModel` acquires a versioned SQLite lease, releases it in `finally`, and bounds acquisition wait by the request timeout/configured maximum. Tests verify release and a synthetic busy-lease timeout. Cross-process crash/expiry recovery and real concurrent model requests are not established by these tests.
- **Privacy and cloud boundary:** Cognition defaults to not persisting observation text, supports omitting proposal content from durable state/events, and checks the resumed observation hash. The privacy fixture confirms an echoed sensitive string is not in persisted state or events, though the returned in-memory result still contains it. Supervisor cloud routing is separately configured and defaults off; its implementation denies sensitive/unknown events, sends a minimized locally redacted summary, reserves daily request/token budgets, validates response shape, and does not grant tool authority. `tests.test_supervisor` has fake-model coverage for minimized summary routing, budget rejection, sensitive denial, disabled routing, and stop-before-escalation. No real cloud credential or provider call was made, so hosted compatibility, operational privacy handling, latency and actual cost remain unverified.
- **Health and restart gate:** Health probing maps `/v1` to `/health`, accepts only JSON status `ok`, and records bounded status/error codes. Restart defaults off, requires an explicit launcher, waits for consecutive failures, and enforces cooldown and daily limits. Tests use mocked HTTP responses and a fake launcher. The fixed PowerShell launcher's actual process behavior is not tested by this test selection. Separately, `docs/project/M13_LIFECYCLE_ACCEPTANCE.md` records a real local llama.cpp health/restart recovery drill using operator-reviewed fixed scripts; that is limited workstation evidence, not arbitrary-server compatibility or unattended deployment acceptance.

## Interface changes

None. No model, cognition, health, contract, supervisor, reflection, or runtime interfaces changed.

## Verification performed

- Read root `AGENTS.md`, project interface/architecture/continuous-cognition documents, model/cognition/health/contracts implementations, related tests, accepted routing/lifecycle decisions, and the model measurement and M13 acceptance records.
- Ran exactly: `C:\Users\Cypress\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe -m unittest tests.test_models tests.test_cognition tests.test_model_health -v`
- Result: **19 tests passed** in 0.952 seconds. All model adapter/validation/lease, cognition, and health tests in the selected modules passed. Tests were fixture/simulation based; none started or called a real model.
- `git diff --check`: passed (Git emitted line-ending normalization warnings for pre-existing modified files; no whitespace errors).
- Final path review: among `docs/handoffs/`, this task added only `model-cognition-baseline.md`; pre-existing `architecture.md` and `runtime-persistence-baseline.md` were preserved. The pre-task status already showed the existing handoffs directory as untracked.

## Gate conclusion

**Deterministic module baseline: pass.** The selected tests support the bounded contracts they exercise: adapter request/response shape, strict plan parsing, lease release/busy timeout, resumable cognition state, privacy persistence switches, and health/restart policy with mocks.

**Operational/provider gate: not passed / not assessed here.** Existing project records provide a real local Qwen measurement and controlled local recovery/lifecycle smoke evidence. These are distinct from the mock tests and do not establish long-duration reliability. Real cloud inference remains unverified. M13d still lists hour-scale soak, main-process crash/restart, resource ceilings, real desktop fixtures, and Windows logon startup as open. The project plan also lists real cloud credential integration as unperformed.

## Known issues and limitations

- The requested test selection does not directly test adapter HTTP timeout/status/error mappings or exercise the concrete `PowerShellModelLauncher` subprocess against an actual reviewed launcher script.
- `tests.test_cognition` exercises data persistence privacy controls, not policy approval to send a particular observation to any provider. Cloud routing policy is implemented and fixture-tested in the supervisor module, but no live cloud behavior is evidenced.
- A model returning valid schema-shaped content is not evidence that its semantic classification is correct; proposal content remains untrusted.
- This task did not run broader tests, real model calls, service processes, or deployment drills.

## Cross-module impact

No code or interface impact. Findings reference the supervisor's cloud routing and the lifecycle health worker because they consume this module's model boundary. No cross-module changes are proposed.

## Decisions requiring approval

None for this baseline handoff. Any change to shared model contracts, persistence semantics, routing policy, or supervisor/runtime interfaces requires a separate proposal and controller approval under `AGENTS.md`.

## Recommended next step

Assign one narrow, deterministic acceptance task: add explicit mock-transport tests for `OpenAICompatibleModel` timeout, HTTP failure, malformed JSON, and missing chat content. Keep it tests-only, preserve the current interfaces, and then review any resulting defects as a separate approved implementation task.
