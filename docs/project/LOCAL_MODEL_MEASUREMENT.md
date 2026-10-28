# Local Model Cost and Latency Measurement

Run date: 2026-10-28. Detailed machine-readable results: [`local-model-cost-2026-10-28.json`](../../eval/results/local-model-cost-2026-10-28.json).

## Method

- Model: local `Qwen3-8B-Q4_K_M.gguf` through the already-running llama.cpp OpenAI-compatible endpoint at loopback.
- Suite: four fixed synthetic tasks reflecting finish/action/wait/evidence-summary decisions; two repeats per task in each of two modes (16 calls total), temperature 0, output cap 128 tokens.
- Modes: server-default reasoning vs `chat_template_kwargs: {"enable_thinking": false}`.
- Usage and latency came from actual API responses and monotonic wall time. GPU board power was sampled from `nvidia-smi` every 0.5 seconds after a three-second idle baseline. Energy is an approximation, not a wall-socket meter.
- No hosted inference endpoint was called: hosted API charge is $0.00. Local electricity price was unavailable; estimated incremental GPU energy is 0.619 Wh for the full batch. Approximate electricity-cost formula: `0.619 / 1000 × local price per kWh`.

## Results

| Mode | Requests | P50 latency | P95 latency | Prompt tokens | Completion tokens | Empty / truncated |
|---|---:|---:|---:|---:|---:|---:|
| Server-default reasoning | 8 | 2.72 s | 3.02 s | 564 | 1,024 | 8 / 8 |
| Thinking disabled | 8 | 0.86 s | 1.86 s | 596 | 402 | 0 / 0 |

Across the run the API reported 2,586 total tokens. GPU idle mean was 1.58 W, benchmark mean was 74.04 W, approximate total sampled GPU energy was 0.675 Wh, and idle-subtracted estimate was 0.619 Wh. The aggregate incremental estimate is about 0.239 Wh per 1,000 reported tokens, but it is a small two-repeat sample and should not be treated as a stable hardware benchmark.

After the batch, a real text-only CLI smoke call exercised the project's structured planner with thinking disabled: 118 prompt + 55 completion tokens (173 total). The response usage was persisted to the SQLite proposal event. The synthetic observation body was absent from all event and state rows, and `PRAGMA integrity_check` returned `ok`. The smoke database is ignored by Git.

## Operational decision and limits

For the project's bounded structured-planning requests, disable Qwen's thinking mode in the model template settings. In this sample the default mode spent the full output allowance on hidden reasoning and returned no usable `content` in any request; the disabled mode returned content and stopped normally for every request. This is a model/server-template setting, not a safety control: the runtime still validates decisions and checks every proposed action against its independent allowlist and confirmation gate.

GPU power is board telemetry and may include other GPU users. It omits CPU, system, display, idle/capital amortization, and wall-socket conversion losses. The number of repeats is too small for quality or throughput claims. Electricity cost varies by tariff and was not invented.
