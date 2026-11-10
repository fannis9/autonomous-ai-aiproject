"""Fast tests for the synthetic real-service M13d soak harness."""

from __future__ import annotations

import argparse
import json
import os
import tempfile
import unittest
from pathlib import Path

from scripts import soak_autonomy_services as soak


def frozen_thresholds() -> dict:
    return {
        "frozen": True,
        "reviewers": ["02", "08", "controller"],
        "review_date": "2026-10-29",
        "calibration_report_sha256": "a" * 64,
        "absolute_caps": {
            "working_set_bytes": 1024 * 1024 * 1024,
            "sqlite_total_bytes": 256 * 1024 * 1024,
            "event_rows": 20_000,
            "state_rows": 10_000,
            "os_threads": 64,
            "python_threads": 64,
            "cpu_percent": 95,
            "sample_gap_seconds": 30,
            "telemetry_stale_seconds": 30,
            "shutdown_seconds": 30,
        },
        "relative_drift": {
            "tracemalloc_current_delta_bytes": 64 * 1024 * 1024,
            "working_set_delta_bytes": 64 * 1024 * 1024,
            "python_slope_bytes_per_minute": 1024 * 1024,
            "working_set_slope_bytes_per_minute": 2 * 1024 * 1024,
            "final_thread_growth": 2,
        },
        "event_growth_cap": 4000,
    }


class AutonomyServiceSoakHarnessTests(unittest.TestCase):
    def test_stage_gates_reject_short_or_unreviewed_formal_runs(self):
        soak.validate_stage("calibration", 180, None)
        soak.validate_stage("formal", 3600, "thresholds.json")
        for stage, duration, thresholds in (
            ("calibration", 119, None),
            ("calibration", 301, None),
            ("formal", 3599.99, "thresholds.json"),
            ("formal", 3600, None),
        ):
            with self.assertRaises(ValueError):
                soak.validate_stage(stage, duration, thresholds)

    def test_frozen_threshold_schema_and_hash(self):
        value = frozen_thresholds()
        self.assertIs(value, soak.validate_thresholds(value))
        self.assertEqual(30.0, soak.shutdown_limit_seconds(value, test_fast=False))
        with self.assertRaises(ValueError):
            soak.validate_thresholds({**value, "frozen": False})
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "thresholds.json"
            path.write_text(json.dumps(value, sort_keys=True), encoding="utf-8")
            first = soak.sha256_file(path)
            path.write_text(json.dumps({**value, "review_date": "changed"}, sort_keys=True),
                            encoding="utf-8")
            self.assertNotEqual(first, soak.sha256_file(path))

    def test_telemetry_validation_is_bounded_and_contiguous(self):
        record = {
            "sequence": 0,
            "utc": "2026-10-29T00:00:00+00:00",
            "monotonic_ns": 1,
            "elapsed_seconds": 0.0,
            "pid": 1,
            "tracemalloc_current_bytes": 1,
            "tracemalloc_peak_bytes": 2,
            "python_thread_count": 1,
            "python_thread_names": ["MainThread"],
            "counters": {},
        }
        line = json.dumps(record)
        self.assertEqual(0, soak.validate_child_telemetry_line(line, 0)["sequence"])
        with self.assertRaises(ValueError):
            soak.validate_child_telemetry_line(line, 1)

    @unittest.skipUnless(os.name == "nt", "Windows-only process telemetry")
    def test_windows_sampler_closes_handles_and_returns_current_process_metrics(self):
        sample = soak.windows_process_sample(os.getpid())
        self.assertGreater(sample["working_set_bytes"], 0)
        self.assertGreaterEqual(sample["cpu_seconds"], 0)
        self.assertGreaterEqual(sample["os_thread_count"], 1)

    def test_relative_drift_accepts_stable_series(self):
        samples = []
        for elapsed in (600, 900, 1200, 3000, 3300, 3600):
            samples.append({
                "elapsed_seconds": elapsed,
                "child_python": {"tracemalloc_current_bytes": 10_000_000},
                "process": {"working_set_bytes": 50_000_000, "os_thread_count": 7},
            })
        result = soak.evaluate_relative_drift(samples, frozen_thresholds())
        self.assertTrue(result["passed"])

    def test_calibration_always_enforces_evidence_freshness(self):
        sample = {
            "parent_child_telemetry_age_seconds": 31.0,
            "sample_gap_seconds": 10.0,
            "wall_monotonic_discrepancy_seconds": 0.0,
            "counters": {"dispatches": 1},
            "states": {
                "autonomy:lease": {"owner": "parent", "run_id": "run"},
                "supervisor:lease": {"owner": "supervisor", "parent_run_id": "run"},
                "scheduler:lease": {"owner_id": "scheduler", "parent_run_id": "run"},
            },
        }
        with self.assertRaisesRegex(RuntimeError, "telemetry is stale"):
            soak._enforce_caps(sample, None)
        sample["parent_child_telemetry_age_seconds"] = 0.0
        soak._enforce_caps(sample, None)

    @unittest.skipUnless(os.name == "nt", "Windows-only end-to-end harness")
    def test_fast_calibration_uses_real_services_and_no_external_effects(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            evidence = Path(temp_dir) / "evidence"
            args = argparse.Namespace(
                stage="calibration",
                duration_seconds=180.0,
                thresholds=None,
                report=None,
                samples=None,
                child_telemetry=None,
                database=None,
                evidence_dir=str(evidence),
            )
            report = soak.run_driver(args, test_fast=True)
            self.assertEqual("passed", report["status"])
            counters = report["child"]["counters"]
            self.assertEqual(1, counters["interpreter_calls"])
            self.assertEqual(1, counters["dispatches"])
            self.assertEqual(1, counters["fake_runner_calls"])
            for name in ("launcher_calls", "model_calls", "network_calls", "tool_calls",
                         "desktop_calls", "script_calls", "cloud_calls"):
                self.assertEqual(0, counters[name])
            self.assertFalse(report["proposed_thresholds"]["frozen"])
            self.assertTrue((evidence / "m13d-calibration-report.json").exists())


if __name__ == "__main__":
    unittest.main()
