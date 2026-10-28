"""Measure local OpenAI-compatible model tokens, latency, and GPU energy."""

from __future__ import annotations

import argparse
import json
import math
import re
import statistics
import subprocess
import threading
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class PowerSampler(threading.Thread):
    def __init__(self, interval: float):
        super().__init__(daemon=True)
        self.interval = interval
        self.samples: list[tuple[float, float]] = []
        self.stop_event = threading.Event()

    def run(self):
        while not self.stop_event.is_set():
            now = time.perf_counter()
            try:
                result = subprocess.run(["nvidia-smi", "--query-gpu=power.draw", "--format=csv,noheader,nounits"],
                    capture_output=True, text=True, timeout=2, check=True)
                values = re.findall(r"\d+(?:\.\d+)?", result.stdout)
                if values:
                    self.samples.append((now, float(values[0])))
            except (OSError, subprocess.SubprocessError, ValueError):
                pass
            self.stop_event.wait(self.interval)


def _json_request(url: str, payload: dict, timeout: float) -> dict:
    req = urllib.request.Request(url, data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def _percentile(values: list[float], p: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    index = max(0, math.ceil(p * len(ordered)) - 1)
    return ordered[index]


def _energy_wh(samples: list[tuple[float, float]]) -> float | None:
    if len(samples) < 2:
        return None
    joules = sum((samples[i][1] + samples[i - 1][1]) / 2 *
                 (samples[i][0] - samples[i - 1][0]) for i in range(1, len(samples)))
    return joules / 3600


def benchmark(*, base_url: str, runs: int, max_tokens: int, timeout: float) -> dict:
    base_url = base_url.rstrip("/")
    with urllib.request.urlopen(f"{base_url}/models", timeout=timeout) as response:
        model_payload = json.loads(response.read().decode("utf-8"))
    model_rows = model_payload.get("data", [])
    if not model_rows or not isinstance(model_rows[0].get("id"), str):
        raise RuntimeError("model endpoint did not return a model id")
    model_id = model_rows[0]["id"]
    task_data = json.loads((ROOT / "eval" / "model_cost_tasks.json").read_text(encoding="utf-8"))
    variants = {"server_default_reasoning": {}, "qwen_thinking_disabled": {"enable_thinking": False}}

    sampler = PowerSampler(0.5)
    sampler.start()
    time.sleep(3.0)
    idle_end = time.perf_counter()
    idle_sample_end = max((i for i, sample in enumerate(sampler.samples) if sample[0] <= idle_end), default=-1)
    measurements = []
    for variant, template_kwargs in variants.items():
        for task in task_data["tasks"]:
            for run_number in range(1, runs + 1):
                payload = {"model": model_id,
                    "messages": [{"role": "system", "content": task["system"]},
                                 {"role": "user", "content": task["user"]}],
                    "temperature": 0, "max_tokens": max_tokens, "stream": False}
                if template_kwargs:
                    payload["chat_template_kwargs"] = template_kwargs
                started = time.perf_counter()
                response = _json_request(f"{base_url}/chat/completions", payload, timeout)
                elapsed = time.perf_counter() - started
                usage = response.get("usage") if isinstance(response.get("usage"), dict) else {}
                message = response.get("choices", [{}])[0].get("message", {})
                content = message.get("content") if isinstance(message, dict) else ""
                measurements.append({"variant": variant, "task_id": task["task_id"],
                    "run": run_number, "latency_seconds": elapsed,
                    "prompt_tokens": usage.get("prompt_tokens"),
                    "completion_tokens": usage.get("completion_tokens"),
                    "total_tokens": usage.get("total_tokens"),
                    "finish_reason": response.get("choices", [{}])[0].get("finish_reason"),
                    "content_chars": len(content) if isinstance(content, str) else None})
                time.sleep(0.15)
    sampler.stop_event.set()
    sampler.join(timeout=3)
    all_samples = sampler.samples
    idle_samples = all_samples[:idle_sample_end + 1]
    work_samples = all_samples[idle_sample_end + 1:]
    idle_mean = statistics.mean([value for _, value in idle_samples]) if idle_samples else None
    work_mean = statistics.mean([value for _, value in work_samples]) if work_samples else None
    total_latency = sum(item["latency_seconds"] for item in measurements)
    gpu_total_wh = _energy_wh(work_samples)
    gpu_incremental_wh = (max(0.0, work_mean - idle_mean) * total_latency / 3600
                          if idle_mean is not None and work_mean is not None else None)

    summary_by_variant = {}
    for variant in variants:
        selected = [item for item in measurements if item["variant"] == variant]
        latencies = [item["latency_seconds"] for item in selected]
        prompt = [item["prompt_tokens"] for item in selected if isinstance(item["prompt_tokens"], int)]
        completion = [item["completion_tokens"] for item in selected if isinstance(item["completion_tokens"], int)]
        summary_by_variant[variant] = {"requests": len(selected),
            "p50_latency_seconds": statistics.median(latencies) if latencies else None,
            "p95_latency_seconds": _percentile(latencies, 0.95),
            "prompt_tokens_total": sum(prompt) if len(prompt) == len(selected) else None,
            "completion_tokens_total": sum(completion) if len(completion) == len(selected) else None,
            "empty_content_requests": sum(item["content_chars"] == 0 for item in selected),
            "truncated_requests": sum(item["finish_reason"] == "length" for item in selected)}
    return {"suite": task_data["suite"], "generated_at": datetime.now(timezone.utc).isoformat(),
        "model_id": model_id, "server": base_url, "runs_per_task_variant": runs,
        "max_output_tokens_per_request": max_tokens,
        "measurement": {"request_count": len(measurements), "total_request_latency_seconds": total_latency,
            "gpu_power_sensor": "nvidia-smi power.draw", "gpu_idle_mean_watts": idle_mean,
            "gpu_during_benchmark_mean_watts": work_mean,
            "gpu_energy_total_wh_approx": gpu_total_wh,
            "gpu_energy_incremental_wh_approx": gpu_incremental_wh,
            "gpu_energy_scope_note": "Board power sampled every 0.5s; approximate and includes other GPU consumers. Incremental estimate subtracts idle mean. CPU/system energy and capital costs are excluded.",
            "provider_api_charge_usd": 0.0,
            "electricity_cost": None,
            "electricity_cost_formula": "gpu_energy_incremental_wh_approx / 1000 * local electricity price per kWh; exact tariff not available.",
            "cost_scope_note": "The model ran on the existing local GPU; no hosted inference API was called."},
        "variants": summary_by_variant, "requests": measurements}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", default="http://127.0.0.1:8080/v1")
    parser.add_argument("--runs", type=int, default=2)
    parser.add_argument("--max-tokens", type=int, default=128)
    parser.add_argument("--timeout", type=float, default=120)
    parser.add_argument("--report", default="work/local-model-cost.json")
    args = parser.parse_args()
    if args.runs < 1 or args.runs > 10 or args.max_tokens < 16 or args.max_tokens > 512:
        parser.error("runs must be 1..10; max-tokens must be 16..512")
    report = benchmark(base_url=args.base_url, runs=args.runs, max_tokens=args.max_tokens, timeout=args.timeout)
    target = Path(args.report)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"report": str(target), "model_id": report["model_id"],
        "measurement": report["measurement"], "variants": report["variants"]}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
