"""Soak the unified control plane without reading the desktop or calling a model."""

from __future__ import annotations

import argparse
import json
import sys
import threading
import time
import tracemalloc
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from autonomous_ai.autonomy import (PersistentAutonomyService, autonomy_status,
                                     request_autonomy_control)
from autonomous_ai.store import SQLiteStore


def parser() -> argparse.ArgumentParser:
    result = argparse.ArgumentParser(description=__doc__)
    result.add_argument("--seconds", type=float, default=60.0)
    result.add_argument("--toggle-seconds", type=float, default=5.0)
    result.add_argument("--database", type=Path)
    result.add_argument("--report", type=Path,
                        default=Path("work/autonomy-control-soak-latest.json"))
    return result


def main() -> int:
    args = parser().parse_args()
    if not 2 <= args.seconds <= 86400:
        raise ValueError("--seconds must be between 2 and 86400")
    if not 0.25 <= args.toggle_seconds < args.seconds:
        raise ValueError("--toggle-seconds must be at least 0.25 and less than duration")
    database = args.database or Path("work") / f"autonomy-control-soak-{uuid4().hex[:10]}.sqlite3"
    database.parent.mkdir(parents=True, exist_ok=True)
    if database.exists():
        raise FileExistsError(f"refusing to overwrite existing soak database: {database}")

    counters = {"supervisor": 0, "scheduler": 0, "model_guardian": 0}
    lock = threading.Lock()

    def worker(name):
        def run(stop_event):
            while not stop_event.wait(0.01):
                with lock:
                    counters[name] += 1
            return {"status": "stopped", "iterations": counters[name]}
        return run

    controller_errors = []

    def control_sequence():
        try:
            deadline = time.monotonic() + args.seconds
            command = "pause"
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                time.sleep(min(args.toggle_seconds, remaining))
                if deadline - time.monotonic() <= 0:
                    break
                with SQLiteStore(database) as control_store:
                    request_autonomy_control(control_store, command, source="soak")
                command = "run" if command == "pause" else "pause"
            with SQLiteStore(database) as control_store:
                request_autonomy_control(control_store, "stop", source="soak")
        except BaseException as exc:
            controller_errors.append(type(exc).__name__)

    started_at = datetime.now(timezone.utc)
    wall_start = time.monotonic()
    cpu_start = time.process_time()
    tracemalloc.start()
    controller = threading.Thread(target=control_sequence, name="soak-controller", daemon=True)
    controller.start()
    with SQLiteStore(database) as store:
        service = PersistentAutonomyService(store, worker("supervisor"), worker("scheduler"),
            model_guardian_worker=worker("model_guardian"), heartbeat_seconds=0.5,
            lease_seconds=5, poll_interval=0.05)
        result = service.run()
        status = autonomy_status(store)
        event_count = len(store.list_events(limit=100000))
    controller.join(timeout=5)
    current_memory, peak_memory = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    elapsed = time.monotonic() - wall_start
    cpu_seconds = time.process_time() - cpu_start

    worker_outcomes = {name: value.get("outcome") if isinstance(value, dict) else None
                       for name, value in result["workers"].items()}
    max_expected_events = int(30 + args.seconds * 8)
    checks = {
        "stopped_cleanly": result["status"] == "stopped",
        "lease_released": status["lease"] is not None and status["lease"].get("owner") is None,
        "all_workers_returned": set(worker_outcomes) == set(counters)
                                and set(worker_outcomes.values()) == {"returned"},
        "controller_clean": not controller.is_alive() and not controller_errors,
        "event_growth_bounded": event_count <= max_expected_events,
    }
    report = {
        "passed": all(checks.values()),
        "started_at": started_at.isoformat(),
        "duration_requested_seconds": args.seconds,
        "duration_actual_seconds": elapsed,
        "process_cpu_seconds": cpu_seconds,
        "tracemalloc_current_bytes": current_memory,
        "tracemalloc_peak_bytes": peak_memory,
        "database": str(database.resolve()),
        "database_bytes": database.stat().st_size,
        "event_count": event_count,
        "event_limit": max_expected_events,
        "worker_iterations": counters,
        "worker_outcomes": worker_outcomes,
        "controller_errors": controller_errors,
        "checks": checks,
        "lifecycle_result": result,
    }
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
