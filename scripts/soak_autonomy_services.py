"""Parent driver for the synthetic M13d real-service-class soak.

This tool is intentionally standard-library-only and never constructs real
desktop, model, network, tool, script, or cloud collaborators.
"""

from __future__ import annotations

import argparse
import ctypes
import hashlib
import json
import math
import os
import platform
import sqlite3
import statistics
import subprocess
import sys
import threading
import time
import tracemalloc
from ctypes import wintypes
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from autonomous_ai.autonomy import PersistentAutonomyService, request_autonomy_control
from autonomous_ai.goals import GoalManager
from autonomous_ai.store import SQLiteStore


PARENT_CONFIG = {"heartbeat_seconds": 5.0, "lease_seconds": 30.0, "poll_interval": 0.1}
SUPERVISOR_CONFIG = {"poll_interval": 1.0, "stable_samples": 2,
                     "heartbeat_seconds": 10.0, "lease_seconds": 30.0,
                     "interpreter_timeout_seconds": 0.01}
SCHEDULER_CONFIG = {"poll_interval": 5.0, "lease_seconds": 30.0}
HEALTH_CONFIG = {"interval_seconds": 5.0, "heartbeat_seconds": 10.0,
                 "restart_enabled": False, "restart_daily_limit": 0}
SAMPLE_INTERVAL_SECONDS = 10.0
PAUSE_AT_SECONDS = 1200.0
PAUSE_FOR_SECONDS = 30.0
MAX_JSONL_LINE_BYTES = 64 * 1024
MAX_LOG_BYTES = 256 * 1024


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def sha256_file(path: str | Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def validate_thresholds(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict) or value.get("frozen") is not True:
        raise ValueError("formal thresholds must be a frozen JSON object")
    if not value.get("reviewers") or not value.get("review_date"):
        raise ValueError("formal thresholds require reviewers and review_date")
    if not isinstance(value.get("calibration_report_sha256"), str) or len(value["calibration_report_sha256"]) != 64:
        raise ValueError("formal thresholds require calibration_report_sha256")
    caps = value.get("absolute_caps")
    if not isinstance(caps, dict):
        raise ValueError("formal thresholds require absolute_caps")
    required = ("working_set_bytes", "sqlite_total_bytes", "event_rows", "state_rows",
                "os_threads", "python_threads", "cpu_percent", "sample_gap_seconds",
                "telemetry_stale_seconds", "shutdown_seconds")
    for name in required:
        amount = caps.get(name)
        if isinstance(amount, bool) or not isinstance(amount, (int, float)) or not math.isfinite(amount) or amount <= 0:
            raise ValueError(f"absolute_caps.{name} must be finite and positive")
    if caps["cpu_percent"] > 100:
        raise ValueError("absolute_caps.cpu_percent must be at most 100")
    if not isinstance(value.get("event_growth_cap"), int) or value["event_growth_cap"] < 3800:
        raise ValueError("event_growth_cap must include periodic estimate plus startup/control allowance")
    if not isinstance(value.get("relative_drift"), dict):
        raise ValueError("formal thresholds require relative_drift")
    return value


def validate_stage(stage: str, duration_seconds: float, thresholds_path: str | None) -> None:
    if stage not in {"calibration", "formal"}:
        raise ValueError("stage must be calibration or formal")
    if isinstance(duration_seconds, bool) or not math.isfinite(duration_seconds) or duration_seconds <= 0:
        raise ValueError("duration-seconds must be finite and positive")
    if stage == "calibration" and not 120 <= duration_seconds <= 300:
        raise ValueError("calibration duration must be between 120 and 300 seconds")
    if stage == "formal":
        if duration_seconds < 3600:
            raise ValueError("formal duration must be at least 3600 seconds")
        if not thresholds_path:
            raise ValueError("formal stage requires --thresholds")


def allocate_paths(args: argparse.Namespace) -> dict[str, Path]:
    if args.evidence_dir:
        evidence = Path(args.evidence_dir).expanduser().resolve()
    elif args.report:
        report_stem = Path(args.report).expanduser().resolve().with_suffix("")
        evidence = report_stem.with_name(report_stem.name + "-evidence")
    else:
        evidence = (Path("work") / f"m13d-{args.stage}-evidence").resolve()
    names = {
        "report": Path(args.report).expanduser().resolve() if args.report else evidence / f"m13d-{args.stage}-report.json",
        "samples": Path(args.samples).expanduser().resolve() if args.samples else evidence / f"m13d-{args.stage}-samples.jsonl",
        "child_telemetry": Path(args.child_telemetry).expanduser().resolve() if args.child_telemetry else evidence / "m13d-child-telemetry.jsonl",
        "database": Path(args.database).expanduser().resolve() if args.database else evidence / f"m13d-{args.stage}.sqlite3",
        "evidence_dir": evidence,
    }
    outputs = [names[k] for k in ("report", "samples", "child_telemetry", "database", "evidence_dir")]
    if len(set(outputs)) != len(outputs):
        raise ValueError("output paths must be distinct")
    for path in outputs:
        if path.exists():
            raise FileExistsError(f"refusing to overwrite existing output: {path}")
    return names


def _append_jsonl(path: Path, record: dict[str, Any]) -> None:
    line = json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n"
    if len(line.encode("utf-8")) > MAX_JSONL_LINE_BYTES:
        raise ValueError("JSONL record exceeds bounded line size")
    with path.open("a", encoding="utf-8", newline="\n") as stream:
        stream.write(line)
        stream.flush()


def validate_child_telemetry_line(line: str, expected_sequence: int | None = None) -> dict[str, Any]:
    if len(line.encode("utf-8")) > MAX_JSONL_LINE_BYTES:
        raise ValueError("child telemetry line exceeds maximum size")
    value = json.loads(line)
    required = {"sequence", "utc", "monotonic_ns", "elapsed_seconds", "pid",
                "tracemalloc_current_bytes", "tracemalloc_peak_bytes", "python_thread_count",
                "python_thread_names", "counters"}
    if not isinstance(value, dict) or not required.issubset(value):
        raise ValueError("child telemetry record is missing required fields")
    if expected_sequence is not None and value["sequence"] != expected_sequence:
        raise ValueError("child telemetry sequence is not continuous")
    if not isinstance(value["python_thread_names"], list) or len(value["python_thread_names"]) > 128:
        raise ValueError("child thread names are not bounded")
    if len(value["python_thread_names"]) != value["python_thread_count"]:
        raise ValueError("child thread count does not match thread names")
    return value


class FILETIME(ctypes.Structure):
    _fields_ = [("dwLowDateTime", wintypes.DWORD), ("dwHighDateTime", wintypes.DWORD)]


class PROCESS_MEMORY_COUNTERS(ctypes.Structure):
    _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD),
                ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
                ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t), ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t)]


class THREADENTRY32(ctypes.Structure):
    _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD),
                ("th32ThreadID", wintypes.DWORD), ("th32OwnerProcessID", wintypes.DWORD),
                ("tpBasePri", wintypes.LONG), ("tpDeltaPri", wintypes.LONG),
                ("dwFlags", wintypes.DWORD)]


class MEMORYSTATUSEX(ctypes.Structure):
    _fields_ = [("dwLength", wintypes.DWORD), ("dwMemoryLoad", wintypes.DWORD),
                ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]


def windows_physical_memory_bytes() -> int:
    if os.name != "nt":
        raise OSError("Windows physical memory API is unavailable")
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.GlobalMemoryStatusEx.argtypes = (ctypes.POINTER(MEMORYSTATUSEX),)
    status = MEMORYSTATUSEX()
    status.dwLength = ctypes.sizeof(status)
    if not kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
        raise ctypes.WinError(ctypes.get_last_error())
    return int(status.ullTotalPhys)


def _filetime_seconds(value: FILETIME) -> float:
    ticks = (int(value.dwHighDateTime) << 32) | int(value.dwLowDateTime)
    return ticks / 10_000_000


def windows_process_sample(pid: int) -> dict[str, Any]:
    if os.name != "nt":
        raise OSError("Windows process telemetry APIs are unavailable on this platform")
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    psapi = ctypes.WinDLL("psapi", use_last_error=True)
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    kernel32.GetProcessTimes.argtypes = (wintypes.HANDLE, ctypes.POINTER(FILETIME),
        ctypes.POINTER(FILETIME), ctypes.POINTER(FILETIME), ctypes.POINTER(FILETIME))
    kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    kernel32.CreateToolhelp32Snapshot.argtypes = (wintypes.DWORD, wintypes.DWORD)
    kernel32.Thread32First.argtypes = (wintypes.HANDLE, ctypes.POINTER(THREADENTRY32))
    kernel32.Thread32Next.argtypes = (wintypes.HANDLE, ctypes.POINTER(THREADENTRY32))
    kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
    psapi.GetProcessMemoryInfo.argtypes = (wintypes.HANDLE,
        ctypes.POINTER(PROCESS_MEMORY_COUNTERS), wintypes.DWORD)
    process = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not process:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        creation, exit_time, kernel_time, user_time = FILETIME(), FILETIME(), FILETIME(), FILETIME()
        if not kernel32.GetProcessTimes(process, ctypes.byref(creation), ctypes.byref(exit_time),
                                        ctypes.byref(kernel_time), ctypes.byref(user_time)):
            raise ctypes.WinError(ctypes.get_last_error())
        counters = PROCESS_MEMORY_COUNTERS()
        counters.cb = ctypes.sizeof(counters)
        if not psapi.GetProcessMemoryInfo(process, ctypes.byref(counters), counters.cb):
            raise ctypes.WinError(ctypes.get_last_error())
        snapshot = kernel32.CreateToolhelp32Snapshot(0x00000004, 0)  # TH32CS_SNAPTHREAD
        if not snapshot or snapshot == ctypes.c_void_p(-1).value:
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            entry = THREADENTRY32()
            entry.dwSize = ctypes.sizeof(entry)
            count = 0
            ok = kernel32.Thread32First(snapshot, ctypes.byref(entry))
            while ok:
                if entry.th32OwnerProcessID == pid:
                    count += 1
                entry.dwSize = ctypes.sizeof(entry)
                ok = kernel32.Thread32Next(snapshot, ctypes.byref(entry))
        finally:
            kernel32.CloseHandle(snapshot)
        return {"cpu_user_seconds": _filetime_seconds(user_time),
                "cpu_kernel_seconds": _filetime_seconds(kernel_time),
                "cpu_seconds": _filetime_seconds(user_time) + _filetime_seconds(kernel_time),
                "working_set_bytes": int(counters.WorkingSetSize),
                "peak_working_set_bytes": int(counters.PeakWorkingSetSize),
                "os_thread_count": count}
    finally:
        kernel32.CloseHandle(process)


def read_database_summary(path: Path) -> dict[str, Any]:
    uri = path.resolve().as_uri() + "?mode=ro"
    connection = sqlite3.connect(uri, uri=True, timeout=2)
    try:
        events = int(connection.execute("SELECT COUNT(*) FROM events").fetchone()[0])
        states = int(connection.execute("SELECT COUNT(*) FROM state").fetchone()[0])
        sequence = int(connection.execute("SELECT COALESCE(MAX(sequence),0) FROM events").fetchone()[0])
        groups = {str(kind): int(count) for kind, count in connection.execute(
            "SELECT event_type,COUNT(*) FROM events GROUP BY event_type").fetchall()}
        return {"event_rows": events, "state_rows": states,
                "latest_event_sequence": sequence, "event_types": groups}
    finally:
        connection.close()


def database_bytes(path: Path) -> dict[str, int]:
    result = {}
    for suffix, target in (("db", path), ("wal", Path(str(path) + "-wal")),
                           ("shm", Path(str(path) + "-shm"))):
        try:
            result[suffix] = target.stat().st_size
        except FileNotFoundError:
            result[suffix] = 0
    result["total"] = sum(result.values())
    return result


def _child_main(database: Path, telemetry_path: Path, ready_path: Path,
                start_marker: Path, duration_seconds: float, stage: str,
                test_fast: bool = False) -> int:
    from autonomous_ai.goals import GoalManager, GoalStatus
    from autonomous_ai.model_health import LocalModelGuardian
    from autonomous_ai.runtime import RuntimeResult
    from autonomous_ai.scheduler import PersistentGoalScheduler
    from autonomous_ai.supervisor import EventAnalysis, ObservationSnapshot, PersistentSupervisor

    tracemalloc.start()
    lock = threading.Lock()
    counters = {"source_samples": 0, "interpreter_calls": 0, "processed_observations": 0,
                "fake_runner_calls": 0, "dispatches": 0, "probe_calls": 0,
                "launcher_calls": 0, "model_calls": 0, "network_calls": 0,
                "tool_calls": 0, "desktop_calls": 0, "script_calls": 0, "cloud_calls": 0}
    telemetry_errors: list[str] = []
    measured_start: dict[str, int | float | None] = {"monotonic_ns": None, "wall_seconds": None}
    measured_lock = threading.Lock()
    sequence = 0
    parent_config = ({"heartbeat_seconds": 0.02, "lease_seconds": 0.5, "poll_interval": 0.01}
                     if test_fast else PARENT_CONFIG)
    supervisor_config = ({"poll_interval": 0.1, "stable_samples": 1,
        "heartbeat_seconds": 0.05, "lease_seconds": 0.5, "interpreter_timeout_seconds": 0.01}
        if test_fast else SUPERVISOR_CONFIG)
    scheduler_config = ({"poll_interval": 0.05, "lease_seconds": 0.5}
                        if test_fast else SCHEDULER_CONFIG)
    health_config = ({"interval_seconds": 0.05, "heartbeat_seconds": 0.05,
        "restart_enabled": False, "restart_daily_limit": 0} if test_fast else HEALTH_CONFIG)
    child_sample_interval = 0.05 if test_fast else SAMPLE_INTERVAL_SECONDS

    def counter(name: str, amount: int = 1) -> None:
        with lock:
            counters[name] += amount

    def mark_worker(name: str) -> None:
        ready_path.with_name(f"{ready_path.stem}-{name}").write_text("ready", encoding="utf-8")

    class SyntheticSource:
        def observe(self):
            counter("source_samples")
            return ObservationSnapshot("synthetic:fixed", "fixed-fingerprint",
                                       "harmless synthetic service soak observation")

    class FakeInterpreter:
        timeout_seconds = 0.01
        def interpret(self, snapshot, *, memories=()):
            counter("interpreter_calls")
            counter("processed_observations")
            return EventAnalysis("none", "simple", "unknown", 0.5,
                "Synthetic stable observation; no work proposed.", None,
                "fake-interpreter", "test", None), None

    def source_worker(stop_event):
        store = SQLiteStore(database)
        try:
            worker = PersistentSupervisor(store, SyntheticSource(), FakeInterpreter(),
                poll_interval=supervisor_config["poll_interval"],
                stable_samples=supervisor_config["stable_samples"],
                heartbeat_seconds=supervisor_config["heartbeat_seconds"],
                lease_seconds=supervisor_config["lease_seconds"],
                parent_run_id=service.run_id)
            mark_worker("supervisor")
            return worker.run(stop_event=stop_event)
        finally:
            store.close()

    def scheduler_worker(stop_event):
        store = SQLiteStore(database)
        try:
            goals = GoalManager(store)
            def runner(goal_id, *, cancel_check):
                counter("fake_runner_calls")
                counter("dispatches")
                if cancel_check():
                    goal = goals.get(goal_id)
                    return RuntimeResult(goal_id, goal.status.value, goal.cycles_used,
                        goal.tool_calls_used, termination_reason="external_stop")
                goal = goals.get(goal_id)
                if goal.status == GoalStatus.PENDING:
                    goal = goals.transition(goal_id, GoalStatus.PAUSED,
                        command_id="m13d-soak-fake-runner-blocks-sentinel")
                return RuntimeResult(goal_id, goal.status.value, goal.cycles_used,
                    goal.tool_calls_used, termination_reason="fake_no_io_runner")
            scheduler = PersistentGoalScheduler(store, goals, runner,
                poll_interval=scheduler_config["poll_interval"],
                lease_seconds=scheduler_config["lease_seconds"],
                parent_run_id=service.run_id)
            mark_worker("scheduler")
            return scheduler.run(wait=True, stop_event=stop_event)
        finally:
            store.close()

    def health_worker(stop_event):
        store = SQLiteStore(database)
        try:
            def probe():
                counter("probe_calls")
                return True, None
            guardian = LocalModelGuardian(store, probe,
                interval_seconds=health_config["interval_seconds"],
                heartbeat_seconds=health_config["heartbeat_seconds"],
                restart_enabled=False, launcher=None, restart_daily_limit=0)
            mark_worker("health")
            return guardian.run(stop_event)
        finally:
            store.close()

    lifecycle_store = SQLiteStore(database)
    service = PersistentAutonomyService(lifecycle_store, source_worker,
        scheduler_worker, model_guardian_worker=health_worker,
        heartbeat_seconds=parent_config["heartbeat_seconds"],
        lease_seconds=parent_config["lease_seconds"],
        poll_interval=parent_config["poll_interval"])
    sampler_errors: list[str] = []

    def emit_telemetry(sampler_store: SQLiteStore, final: bool = False) -> None:
        nonlocal sequence
        try:
            current, peak = tracemalloc.get_traced_memory()
            allowlisted = {"MainThread", "m13d-child-telemetry", "m13d-start-watcher",
                "autonomous-ai-supervisor", "autonomous-ai-scheduler",
                "autonomous-ai-model-guardian", "autonomous-ai-sensor"}
            names = [thread.name[:96] if thread.name in allowlisted else "other"
                     for thread in threading.enumerate()][:128]
            with lock:
                current_counters = dict(counters)
            states = {}
            for key in ("autonomy:run", "supervisor:run", "scheduler:run", "scheduler:checkpoint"):
                found = sampler_store.get_state(key)
                states[key] = found[0] if found else None
            with measured_lock:
                started_ns = measured_start["monotonic_ns"]
            elapsed = max(0.0, (time.monotonic_ns() - int(started_ns)) / 1e9) if started_ns else 0.0
            record = {"schema_version": 1, "sequence": sequence, "utc": utc_now(),
                "monotonic_ns": time.monotonic_ns(), "elapsed_seconds": elapsed,
                "pid": os.getpid(), "final": final, "tracemalloc_current_bytes": current,
                "tracemalloc_peak_bytes": peak, "python_thread_count": len(names),
                "python_thread_names": names, "counters": current_counters, "states": states,
                "sampler_errors": list(sampler_errors[-8:])}
            _append_jsonl(telemetry_path, record)
            sequence += 1
        except Exception as exc:
            sampler_errors.append(type(exc).__name__)
            telemetry_errors.append(type(exc).__name__)

    sampler_stop = threading.Event()
    def sampler():
        try:
            with SQLiteStore(database) as sampler_store:
                emit_telemetry(sampler_store)
                while not sampler_stop.wait(child_sample_interval):
                    emit_telemetry(sampler_store)
        except Exception as exc:
            telemetry_errors.append(type(exc).__name__)

    sample_thread = threading.Thread(target=sampler, name="m13d-child-telemetry", daemon=True)
    sample_thread.start()
    ready_path.write_text(json.dumps({"pid": os.getpid(), "ready": True}), encoding="utf-8")
    child_status = {"start_monotonic_ns": None, "start_wall_seconds": None,
                    "end_monotonic_ns": None, "elapsed_seconds": None}
    failure: str | None = None
    worker_result: dict[str, Any] | None = None
    watcher_stop = threading.Event()
    def watch_start_marker():
        while not watcher_stop.is_set():
            if start_marker.exists():
                with measured_lock:
                    measured_start["monotonic_ns"] = time.monotonic_ns()
                    measured_start["wall_seconds"] = time.time()
                    child_status["start_monotonic_ns"] = measured_start["monotonic_ns"]
                    child_status["start_wall_seconds"] = measured_start["wall_seconds"]
                return
            watcher_stop.wait(0.01)
    start_watcher = threading.Thread(target=watch_start_marker, name="m13d-start-watcher", daemon=True)
    start_watcher.start()
    try:
        # The lifecycle host owns this connection and calls run on this same thread.
        worker_result = service.run()
        child_status["worker_result"] = worker_result
    except Exception as exc:
        failure = failure or type(exc).__name__
        raise
    finally:
        watcher_stop.set()
        start_watcher.join(timeout=2)
        sampler_stop.set()
        sample_thread.join(timeout=5)
        if sample_thread.is_alive():
            telemetry_errors.append("sampler_join_timeout")
        child_status["end_monotonic_ns"] = time.monotonic_ns()
        child_status["elapsed_seconds"] = ((child_status["end_monotonic_ns"] - int(child_status["start_monotonic_ns"])) / 1e9
            if child_status["start_monotonic_ns"] is not None else 0.0)
        with SQLiteStore(database) as final_sampler_store:
            emit_telemetry(final_sampler_store, final=True)
        with lock:
            final_counters = dict(counters)
        child_report = {"schema_version": 1, "pid": os.getpid(), "stage": stage,
            "duration_seconds": duration_seconds, "start_monotonic_ns": child_status["start_monotonic_ns"],
            "end_monotonic_ns": child_status["end_monotonic_ns"],
            "elapsed_seconds": child_status["elapsed_seconds"], "worker_result": worker_result,
            "counters": final_counters, "telemetry_records": sequence,
            "telemetry_errors": telemetry_errors, "failure": failure}
        report_path = Path(str(telemetry_path) + ".summary.json")
        report_path.write_text(json.dumps(child_report, indent=2), encoding="utf-8")
        lifecycle_store.close()
    return 0


def _tail_telemetry(path: Path) -> tuple[list[dict[str, Any]], int]:
    records = []
    data = path.read_bytes()
    lines = data.splitlines(keepends=True)
    for index, line in enumerate(lines):
        # A concurrent append may expose the last line before its newline. Ignore
        # only that incomplete tail; every completed record is still validated.
        if not line.endswith((b"\n", b"\r")):
            if index == len(lines) - 1:
                break
            raise ValueError("child telemetry contains an incomplete record")
        if len(line) > MAX_JSONL_LINE_BYTES:
            raise ValueError("child telemetry line exceeded maximum size")
        records.append(validate_child_telemetry_line(
            line.decode("utf-8").rstrip("\r\n"), len(records)))
    if not records:
        raise ValueError("child telemetry is missing")
    age = time.time() - datetime.fromisoformat(records[-1]["utc"]).timestamp()
    return records, age


def _manifest(stage: str, duration: float, threshold_hash: str | None) -> dict[str, Any]:
    return {"schema_version": 1, "stage": stage, "requested_duration_seconds": duration,
        "created_at": utc_now(), "python_version": platform.python_version(),
        "python_executable": sys.executable, "platform": platform.platform(),
        "windows_version": platform.version(), "pid": os.getpid(),
        "physical_memory_bytes": windows_physical_memory_bytes(),
        "revision": subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True,
            text=True, check=False).stdout.strip() or None,
        "dirty_state_note": "working tree may contain pre-existing uncommitted work",
        "threshold_sha256": threshold_hash, "configuration": {
            "lifecycle": PARENT_CONFIG, "supervisor": SUPERVISOR_CONFIG,
            "scheduler": SCHEDULER_CONFIG, "health": HEALTH_CONFIG,
            "sample_interval_seconds": SAMPLE_INTERVAL_SECONDS,
            "pause_at_seconds": PAUSE_AT_SECONDS, "pause_for_seconds": PAUSE_FOR_SECONDS}}


def _latest_state(store: SQLiteStore, key: str) -> dict[str, Any] | None:
    found = store.get_state(key)
    return found[0] if found else None


def _read_safe_states(store: SQLiteStore) -> dict[str, Any]:
    keys = ("autonomy:lease", "autonomy:run", "supervisor:lease", "supervisor:run",
            "supervisor:checkpoint", "scheduler:lease", "scheduler:run",
            "scheduler:checkpoint", "model-health:local")
    return {key: _latest_state(store, key) for key in keys}


def _ready(states: dict[str, Any]) -> bool:
    parent = states.get("autonomy:lease") or {}
    parent_run = states.get("autonomy:run") or {}
    sl, sr = states.get("supervisor:lease") or {}, states.get("supervisor:run") or {}
    ql, qr, qc = (states.get("scheduler:lease") or {}, states.get("scheduler:run") or {},
                  states.get("scheduler:checkpoint") or {})
    health = states.get("model-health:local") or {}
    sc = states.get("supervisor:checkpoint") or {}
    return bool(parent.get("owner") and parent.get("run_id") == parent_run.get("run_id")
        and parent_run.get("status") == "running"
        and set((parent_run.get("workers") or {}).keys()) == {"supervisor", "scheduler", "model_guardian"}
        and sl.get("owner") and sl.get("parent_run_id") == parent.get("run_id")
        and sr.get("status") in {"monitoring", "started"} and sc.get("status") == "processed"
        and ql.get("owner_id") and ql.get("parent_run_id") == parent.get("run_id")
        and qr.get("status") in {"running", "idle", "dispatching"}
        and qc.get("goal_id") == "m13d-soak-sentinel"
        and qc.get("result", {}).get("tool_calls_used") == 0
        and health.get("status") == "healthy" and health.get("restart_enabled") is False)


def _child_ready(states: dict[str, Any], telemetry_path: Path) -> bool:
    if not _ready(states):
        return False
    try:
        telemetry, _age = _tail_telemetry(telemetry_path)
    except (OSError, ValueError, json.JSONDecodeError):
        return False
    counters = telemetry[-1]["counters"]
    return (counters.get("source_samples", 0) >= 2
            and counters.get("interpreter_calls", 0) == 1
            and counters.get("processed_observations", 0) == 1
            and counters.get("dispatches", 0) == 1
            and counters.get("probe_calls", 0) >= 1)


def _db_readonly_summary(path: Path) -> dict[str, Any]:
    return read_database_summary(path)


def _sample_record(sequence: int, pid: int, start_mono: float, start_wall: float,
                   process_previous: dict[str, Any] | None, previous_mono: float | None,
                   database: Path, store: SQLiteStore, telemetry_path: Path) -> tuple[dict[str, Any], dict[str, Any]]:
    now_mono, now_wall = time.monotonic(), time.time()
    process = windows_process_sample(pid)
    current_cpu = process["cpu_seconds"]
    previous_cpu = process_previous["cpu_seconds"] if process_previous else current_cpu
    interval = now_mono - previous_mono if previous_mono is not None else 0.0
    process["cpu_percent_one_core"] = 100.0 * max(0.0, current_cpu - previous_cpu) / interval if interval else 0.0
    db = _db_readonly_summary(database)
    states = _read_safe_states(store)
    telemetry, telemetry_age = _tail_telemetry(telemetry_path)
    child = telemetry[-1]
    sample = {"schema_version": 1, "sequence": sequence, "utc": utc_now(),
        "monotonic_ns": time.monotonic_ns(), "elapsed_seconds": now_mono - start_mono,
        "wall_elapsed_seconds": now_wall - start_wall, "wall_monotonic_discrepancy_seconds":
            abs((now_wall - start_wall) - (now_mono - start_mono)), "child_pid": pid,
        "parent_child_telemetry_age_seconds": telemetry_age, "child_sequence": child["sequence"],
        "sample_gap_seconds": interval,
        "child_elapsed_seconds": child["elapsed_seconds"], "child_sample_age_seconds":
            max(0.0, now_mono - child["monotonic_ns"] / 1e9 + time.monotonic() - now_mono),
        "process": process, "child_python": {k: child[k] for k in
            ("tracemalloc_current_bytes", "tracemalloc_peak_bytes", "python_thread_count", "python_thread_names")},
        "counters": child["counters"], "states": states, "database": db,
        "sqlite_files": database_bytes(database)}
    return sample, process


def _enforce_caps(sample: dict[str, Any], thresholds: dict[str, Any] | None) -> None:
    # Evidence-integrity gates apply to calibration too. Calibration may suggest
    # resource limits, but it may never accept stale or discontinuous evidence.
    caps = thresholds["absolute_caps"] if thresholds is not None else {
        "telemetry_stale_seconds": 30.0, "sample_gap_seconds": 30.0}
    if sample["parent_child_telemetry_age_seconds"] > caps["telemetry_stale_seconds"]:
        raise RuntimeError("child telemetry is stale")
    if sample["sample_gap_seconds"] and sample["sample_gap_seconds"] > caps["sample_gap_seconds"]:
        raise RuntimeError("parent sample gap exceeded the evidence-integrity cap")
    if sample["wall_monotonic_discrepancy_seconds"] > 5:
        raise RuntimeError("wall/monotonic discrepancy indicates host suspend or clock discontinuity")
    counters = sample["counters"]
    if counters.get("dispatches", 0) > 1 or any(counters.get(key, 0) for key in (
            "launcher_calls", "model_calls", "network_calls", "tool_calls",
            "desktop_calls", "script_calls", "cloud_calls")):
        raise RuntimeError("calibration/formal evidence observed a forbidden or duplicate effect")
    states = sample["states"]
    parent = states.get("autonomy:lease") or {}
    supervisor = states.get("supervisor:lease") or {}
    scheduler = states.get("scheduler:lease") or {}
    if not parent.get("owner"):
        raise RuntimeError("active lifecycle lease owner is missing")
    if (not supervisor.get("owner") or supervisor.get("parent_run_id") != parent.get("run_id")):
        raise RuntimeError("active supervisor lease linkage is invalid")
    if (not scheduler.get("owner_id") or scheduler.get("parent_run_id") != parent.get("run_id")):
        raise RuntimeError("active scheduler lease linkage is invalid")
    if thresholds is None:
        return
    checks = (("working_set_bytes", sample["process"]["working_set_bytes"]),
              ("sqlite_total_bytes", sample["sqlite_files"]["total"]),
              ("event_rows", sample["database"]["event_rows"]),
              ("state_rows", sample["database"]["state_rows"]),
              ("os_threads", sample["process"]["os_thread_count"]),
              ("python_threads", sample["child_python"]["python_thread_count"]))
    for key, value in checks:
        if value > caps[key]:
            raise RuntimeError(f"absolute threshold exceeded: {key}")
    if sample["database"]["event_rows"] > thresholds["event_growth_cap"]:
        raise RuntimeError("event growth exceeded the frozen cap")


def _linear_slope_per_minute(samples: list[dict[str, Any]], getter) -> float:
    points = [(float(item["elapsed_seconds"]) / 60.0, float(getter(item)))
              for item in samples if 600 <= float(item["elapsed_seconds"]) <= 3600]
    if len(points) < 2:
        raise ValueError("formal drift evaluation lacks samples from minutes 10-60")
    mean_x = statistics.fmean(x for x, _ in points)
    mean_y = statistics.fmean(y for _, y in points)
    denominator = sum((x - mean_x) ** 2 for x, _ in points)
    return 0.0 if denominator == 0 else sum(
        (x - mean_x) * (y - mean_y) for x, y in points) / denominator


def evaluate_relative_drift(samples: list[dict[str, Any]],
                            thresholds: dict[str, Any]) -> dict[str, Any]:
    early = [item for item in samples if 600 <= float(item["elapsed_seconds"]) <= 1200]
    late = [item for item in samples if 3000 <= float(item["elapsed_seconds"]) <= 3600]
    if not early or not late:
        raise ValueError("formal drift evaluation lacks required 10-20/50-60 minute windows")
    limits = thresholds["relative_drift"]
    py_early = statistics.median(x["child_python"]["tracemalloc_current_bytes"] for x in early)
    py_late = statistics.median(x["child_python"]["tracemalloc_current_bytes"] for x in late)
    ws_early = statistics.median(x["process"]["working_set_bytes"] for x in early)
    ws_late = statistics.median(x["process"]["working_set_bytes"] for x in late)
    py_slope = _linear_slope_per_minute(
        samples, lambda x: x["child_python"]["tracemalloc_current_bytes"])
    ws_slope = _linear_slope_per_minute(samples, lambda x: x["process"]["working_set_bytes"])
    early_threads = statistics.median(x["process"]["os_thread_count"] for x in early)
    final_threads = int(late[-1]["process"]["os_thread_count"])
    checks = {
        "python_median_delta": py_late - py_early <= limits["tracemalloc_current_delta_bytes"],
        "working_set_median_delta": ws_late - ws_early <= limits["working_set_delta_bytes"],
        "python_slope": py_slope <= limits["python_slope_bytes_per_minute"],
        "working_set_slope": ws_slope <= limits["working_set_slope_bytes_per_minute"],
        "thread_growth": final_threads - early_threads <= limits["final_thread_growth"],
    }
    result = {"passed": all(checks.values()), "checks": checks,
        "python_early_median_bytes": py_early, "python_late_median_bytes": py_late,
        "working_set_early_median_bytes": ws_early,
        "working_set_late_median_bytes": ws_late,
        "python_slope_bytes_per_minute": py_slope,
        "working_set_slope_bytes_per_minute": ws_slope,
        "early_os_threads_median": early_threads, "final_os_threads": final_threads}
    if not result["passed"]:
        raise RuntimeError("formal relative drift criteria failed")
    return result


def stop_child_safely(process: subprocess.Popen[bytes], store: SQLiteStore,
                      timeout_seconds: float) -> tuple[bytes, bytes, int]:
    try:
        request_autonomy_control(store, "stop", source="m13d_soak_parent")
    except Exception:
        pass
    try:
        stdout, stderr = process.communicate(timeout=timeout_seconds)
    except subprocess.TimeoutExpired:
        process.kill()
        stdout, stderr = process.communicate(timeout=10)
    return stdout[-MAX_LOG_BYTES:], stderr[-MAX_LOG_BYTES:], int(process.returncode or 0)


def shutdown_limit_seconds(thresholds: dict[str, Any] | None, *, test_fast: bool) -> float:
    if thresholds is not None:
        return float(thresholds["absolute_caps"]["shutdown_seconds"])
    return 3.0 if test_fast else 30.0


def run_driver(args: argparse.Namespace, *, test_fast: bool = False) -> dict[str, Any]:
    if test_fast and args.stage != "calibration":
        raise ValueError("fast test path is calibration-only")
    validate_stage(args.stage, args.duration_seconds, args.thresholds)
    paths = allocate_paths(args)
    paths["evidence_dir"].mkdir(parents=True)
    for key in ("report", "samples", "child_telemetry", "database"):
        paths[key].parent.mkdir(parents=True, exist_ok=True)
    thresholds = None
    threshold_hash = None
    if args.stage == "formal":
        threshold_path = Path(args.thresholds).resolve()
        thresholds = validate_thresholds(json.loads(threshold_path.read_text(encoding="utf-8")))
        threshold_hash = sha256_file(threshold_path)
    manifest = _manifest(args.stage, args.duration_seconds, threshold_hash)
    database = paths["database"]
    with SQLiteStore(database) as store:
        GoalManager(store).create("m13d-soak-sentinel", "No I/O synthetic sentinel",
            max_cycles=1, max_tool_calls=0)
    ready_path = paths["evidence_dir"] / "child-ready.json"
    child_args = [sys.executable, str(Path(__file__).resolve()), "--child",
        str(database), str(paths["child_telemetry"]), str(ready_path),
        str(paths["evidence_dir"] / "measure-start"),
        str(args.duration_seconds), args.stage, "1" if test_fast else "0"]
    child = subprocess.Popen(child_args, cwd=Path(__file__).resolve().parents[1],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    start_deadline = time.monotonic() + (3 if test_fast else 30)
    store = SQLiteStore(database)
    samples: list[dict[str, Any]] = []
    failure: str | None = None
    process_previous = None
    previous_sample_mono = None
    parent_start_mono = None
    parent_start_wall = None
    next_pause = PAUSE_AT_SECONDS
    pause_done = False
    last_child_telemetry = -1
    high_cpu_samples = 0
    try:
        while time.monotonic() < start_deadline and not ready_path.exists():
            if child.poll() is not None:
                raise RuntimeError(f"child exited before ready with code {child.returncode}")
            time.sleep(0.02)
        if not ready_path.exists():
            raise TimeoutError("child did not create readiness hint before deadline")
        ready = json.loads(ready_path.read_text(encoding="utf-8"))
        pid = int(ready["pid"])
        while not _child_ready(_read_safe_states(store), paths["child_telemetry"]):
            if child.poll() is not None:
                raise RuntimeError(f"child exited before durable readiness with code {child.returncode}")
            if time.monotonic() > start_deadline:
                raise TimeoutError("durable service readiness timed out")
            time.sleep(0.02)
        # The first durable readiness gate is the warm-up boundary.
        (paths["evidence_dir"] / "measure-start").write_text("start", encoding="utf-8")
        parent_start_mono, parent_start_wall = time.monotonic(), time.time()
        parent_start_ns = time.monotonic_ns()
        child_summary_path = Path(str(paths["child_telemetry"]) + ".summary.json")
        sample_interval = 0.05 if test_fast else SAMPLE_INTERVAL_SECONDS
        test_duration = min(args.duration_seconds, 0.8) if test_fast else args.duration_seconds
        last_sample = 0.0
        paused_at = None
        while time.monotonic() - parent_start_mono < test_duration:
            elapsed = time.monotonic() - parent_start_mono
            if not pause_done and ((args.stage == "calibration" and elapsed >= test_duration * 0.35)
                                   or (args.stage == "formal" and elapsed >= next_pause)):
                request_autonomy_control(store, "pause", source="m13d_soak_parent")
                pause_deadline = time.monotonic() + (0.5 if test_fast else 30)
                while True:
                    states = _read_safe_states(store)
                    if ((states["autonomy:run"] or {}).get("status") == "paused"
                        and (states["supervisor:run"] or {}).get("status") == "paused"
                        and (states["scheduler:run"] or {}).get("status") == "paused"):
                        break
                    if time.monotonic() > pause_deadline:
                        raise TimeoutError("services did not enter pause state")
                    time.sleep(0.02)
                paused_at = time.monotonic()
                hold = min(PAUSE_FOR_SECONDS, 0.05) if test_fast else PAUSE_FOR_SECONDS
                while time.monotonic() - paused_at < hold:
                    if time.monotonic() - last_sample >= sample_interval:
                        sample, process_previous = _sample_record(len(samples), pid,
                            parent_start_mono, parent_start_wall, process_previous,
                            previous_sample_mono, database, store, paths["child_telemetry"])
                        _append_jsonl(paths["samples"], sample)
                        samples.append(sample)
                        _enforce_caps(sample, thresholds)
                        previous_sample_mono = time.monotonic()
                        last_sample = previous_sample_mono
                    time.sleep(0.01)
                request_autonomy_control(store, "run", source="m13d_soak_parent")
                resume_deadline = time.monotonic() + (0.5 if test_fast else 30)
                while True:
                    states = _read_safe_states(store)
                    if ((states["autonomy:run"] or {}).get("status") == "running"
                        and (states["supervisor:run"] or {}).get("status") in {"monitoring", "resumed"}
                        and (states["scheduler:run"] or {}).get("status") in {"running", "idle"}):
                        break
                    if time.monotonic() > resume_deadline:
                        raise TimeoutError("services did not return to run state")
                    time.sleep(0.02)
                pause_done = True
            if time.monotonic() - last_sample >= sample_interval:
                sample, process_previous = _sample_record(len(samples), pid,
                    parent_start_mono, parent_start_wall, process_previous,
                    previous_sample_mono, database, store, paths["child_telemetry"])
                _append_jsonl(paths["samples"], sample)
                samples.append(sample)
                previous_sample_mono = time.monotonic()
                last_sample = previous_sample_mono
                _enforce_caps(sample, thresholds)
                if thresholds is not None:
                    if sample["process"]["cpu_percent_one_core"] > thresholds["absolute_caps"]["cpu_percent"]:
                        high_cpu_samples += 1
                    else:
                        high_cpu_samples = 0
                    if high_cpu_samples >= 3:
                        raise RuntimeError("child CPU exceeded the frozen cap for three samples")
                if args.stage == "formal" and sha256_file(args.thresholds) != threshold_hash:
                    raise RuntimeError("frozen threshold hash changed during formal run")
                if sample["child_sequence"] <= last_child_telemetry:
                    raise RuntimeError("child telemetry sequence did not advance")
                last_child_telemetry = sample["child_sequence"]
            if child.poll() is not None:
                raise RuntimeError(f"child exited during soak with code {child.returncode}")
            time.sleep(0.01 if test_fast else min(0.25, sample_interval / 10))
        if args.stage == "formal" and time.monotonic() - parent_start_mono < 3600:
            raise RuntimeError("parent measured duration below the formal minimum")
        if not test_fast:
            child_duration_deadline = time.monotonic() + max(15.0, sample_interval * 2)
            while True:
                telemetry, _age = _tail_telemetry(paths["child_telemetry"])
                if float(telemetry[-1]["elapsed_seconds"]) >= args.duration_seconds:
                    break
                if child.poll() is not None:
                    raise RuntimeError("child exited before its measured duration reached the target")
                if time.monotonic() > child_duration_deadline:
                    raise TimeoutError("child monotonic duration did not reach the target")
                time.sleep(0.1)
        # Capture a final active sample at or after the duration boundary.
        sample, process_previous = _sample_record(len(samples), pid,
            parent_start_mono, parent_start_wall, process_previous,
            previous_sample_mono, database, store, paths["child_telemetry"])
        _append_jsonl(paths["samples"], sample)
        samples.append(sample)
        _enforce_caps(sample, thresholds)
        shutdown_limit = shutdown_limit_seconds(thresholds, test_fast=test_fast)
        shutdown_started = time.monotonic()
        stdout, stderr, exit_code = stop_child_safely(child, store, shutdown_limit)
        shutdown_elapsed = time.monotonic() - shutdown_started
        if shutdown_elapsed > shutdown_limit:
            raise RuntimeError("clean shutdown exceeded the applicable limit")
        child_summary_path = Path(str(paths["child_telemetry"]) + ".summary.json")
        child_report = json.loads(child_summary_path.read_text(encoding="utf-8"))
        if child_report["elapsed_seconds"] < args.duration_seconds and not test_fast:
            raise RuntimeError("child measured duration below requested stage duration")
        if args.stage == "formal" and sha256_file(args.thresholds) != threshold_hash:
            raise RuntimeError("frozen threshold hash changed before formal report")
        if exit_code != 0:
            raise RuntimeError(f"service child exited with code {exit_code}")
        if child_report.get("telemetry_errors"):
            raise RuntimeError("child telemetry recorded errors")
        final_states = _read_safe_states(store)
        final_events = _db_readonly_summary(database)
        counters = child_report["counters"]
        if counters["dispatches"] != 1 or counters["fake_runner_calls"] != 1:
            raise RuntimeError("sentinel was not dispatched exactly once")
        if (counters["interpreter_calls"] != 1 or counters["processed_observations"] != 1
                or counters["source_samples"] < 2 or counters["probe_calls"] < 1):
            raise RuntimeError("synthetic deduplication or health-probe counters are invalid")
        if any(counters[k] != 0 for k in ("launcher_calls", "model_calls", "network_calls",
            "tool_calls", "desktop_calls", "script_calls", "cloud_calls")):
            raise RuntimeError("forbidden-effect counter was nonzero")
        if final_states["autonomy:lease"]["owner"] is not None:
            raise RuntimeError("top-level lifecycle lease was not released")
        if final_states["supervisor:lease"]["owner"] is not None:
            raise RuntimeError("supervisor lease was not released")
        if final_states["scheduler:lease"]["owner_id"] is not None:
            raise RuntimeError("scheduler lease was not released")
        if final_states["autonomy:run"]["status"] != "stopped":
            raise RuntimeError("top-level lifecycle did not stop cleanly")
        if final_states["supervisor:run"]["status"] != "stopped":
            raise RuntimeError("supervisor did not stop cleanly")
        if final_states["scheduler:run"]["status"] != "stopped":
            raise RuntimeError("scheduler did not stop cleanly")
        if final_states["model-health:local"]["status"] != "healthy":
            raise RuntimeError("health guardian final status is not healthy")
        worker_states = (child_report.get("worker_result") or {}).get("workers") or {}
        if set(worker_states) != {"supervisor", "scheduler", "model_guardian"} or any(
                not isinstance(value, dict) or value.get("outcome") != "returned"
                for value in worker_states.values()):
            raise RuntimeError("one or more lifecycle workers did not return cleanly")
        event_types = final_events["event_types"]
        if event_types.get("supervisor.event_processed", 0) != 1:
            raise RuntimeError("stable observation was not processed exactly once")
        if event_types.get("scheduler.goal_dispatched", 0) != 1:
            raise RuntimeError("sentinel dispatch event count was not exactly one")
        drift = evaluate_relative_drift(samples, thresholds) if args.stage == "formal" else None
        report = {"status": "passed", "manifest": manifest,
            "parent_start_monotonic_ns": parent_start_ns,
            "parent_elapsed_seconds": time.monotonic() - parent_start_mono,
            "shutdown_seconds": shutdown_elapsed,
            "child": child_report, "samples": samples,
            "final_states": final_states, "database": final_events,
            "stdout_tail": stdout.decode("utf-8", errors="replace"),
            "stderr_tail": stderr.decode("utf-8", errors="replace"),
            "threshold_sha256": threshold_hash, "relative_drift": drift}
        if args.stage == "calibration":
            report["proposed_thresholds"] = proposed_thresholds(samples, final_events)
        paths["report"].write_text(json.dumps(report, indent=2), encoding="utf-8")
        return report
    except Exception as exc:
        failure = f"{type(exc).__name__}: {exc}"
        if child.poll() is None:
            stdout, stderr, exit_code = stop_child_safely(child, store, 10)
        else:
            stdout, stderr = child.communicate(timeout=2)
            exit_code = int(child.returncode or 0)
        partial = {"status": "failed_or_incomplete", "failure": failure,
            "manifest": manifest, "samples_written": len(samples),
            "sample_tail": samples[-3:], "child_exit_code": exit_code,
            "stdout_tail": stdout.decode("utf-8", errors="replace")[-MAX_LOG_BYTES:].replace("\x00", ""),
            "stderr_tail": stderr.decode("utf-8", errors="replace")[-MAX_LOG_BYTES:].replace("\x00", ""),
            "threshold_sha256": threshold_hash}
        try:
            paths["report"].write_text(json.dumps(partial, indent=2), encoding="utf-8")
        except Exception:
            pass
        raise
    finally:
        if child.poll() is None:
            child.kill()
            child.wait(timeout=10)
        store.close()


def proposed_thresholds(samples: list[dict[str, Any]], database: dict[str, Any]) -> dict[str, Any]:
    if not samples:
        raise ValueError("calibration requires at least one parent sample")
    peaks = {"working_set_bytes": max(x["process"]["working_set_bytes"] for x in samples),
             "sqlite_total_bytes": max(x["sqlite_files"]["total"] for x in samples),
             "event_rows": max(x["database"]["event_rows"] for x in samples),
             "state_rows": max(x["database"]["state_rows"] for x in samples),
             "os_threads": max(x["process"]["os_thread_count"] for x in samples),
             "python_threads": max(x["child_python"]["python_thread_count"] for x in samples)}
    return {"frozen": False, "reviewers": [], "review_date": None,
        "calibration_report_sha256": None,
        "absolute_caps": {"working_set_bytes": max(512 * 1024 * 1024, peaks["working_set_bytes"] * 2),
            "sqlite_total_bytes": max(256 * 1024 * 1024, peaks["sqlite_total_bytes"] * 2),
            "event_rows": 20_000, "state_rows": 10_000,
            "os_threads": peaks["os_threads"] + 4, "python_threads": peaks["python_threads"] + 4,
            "cpu_percent": 95, "sample_gap_seconds": 30,
            "telemetry_stale_seconds": 30, "shutdown_seconds": 30},
        "relative_drift": {"tracemalloc_current_delta_bytes": 64 * 1024 * 1024,
            "working_set_delta_bytes": 64 * 1024 * 1024,
            "python_slope_bytes_per_minute": 1024 * 1024,
            "working_set_slope_bytes_per_minute": 2 * 1024 * 1024,
            "final_thread_growth": 2},
        "event_growth_cap": max(3800, database["event_rows"] + 3800),
        "periodic_event_estimate": "4*ceil(3600/5)+2*ceil(3600/10)=3600",
        "calibration_peaks": peaks,
        "note": "Candidate only; review/freeze required. Calibration never authorizes formal stage."}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stage", choices=("calibration", "formal"))
    parser.add_argument("--duration-seconds", type=float)
    parser.add_argument("--thresholds")
    parser.add_argument("--report")
    parser.add_argument("--samples")
    parser.add_argument("--child-telemetry")
    parser.add_argument("--database")
    parser.add_argument("--evidence-dir", required=False)
    parser.add_argument("--child", nargs=7, metavar=("DATABASE", "TELEMETRY", "READY",
        "START_MARKER", "DURATION", "STAGE", "TEST_FAST"), help=argparse.SUPPRESS)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.child:
        database, telemetry, ready, start_marker, duration, stage, test_fast = args.child
        return _child_main(Path(database), Path(telemetry), Path(ready), Path(start_marker),
                           float(duration), stage, test_fast == "1")
    if not args.stage or args.duration_seconds is None:
        parser.error("--stage and --duration-seconds are required")
    try:
        report = run_driver(args)
        print(json.dumps({"status": report["status"], "stage": args.stage,
                          "report": str(Path(args.report).resolve()) if args.report else None}, indent=2))
        return 0
    except Exception as exc:
        print(f"Soak failed/incomplete: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
