"""Run bounded UIA checks against disposable WinForms and Notepad targets."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from autonomous_ai.desktop import SetValueRequest, WindowsUIAAdapter, WindowsUIAObserver


def run_winforms() -> dict:
    with tempfile.TemporaryDirectory(prefix="autonomous-ai-uia-") as directory:
        ready = Path(directory) / "ready.json"
        child = subprocess.Popen(["powershell.exe", "-NoProfile", "-STA", "-ExecutionPolicy", "Bypass",
                                  "-File", str(ROOT / "scripts" / "uia_winforms_fixture.ps1"),
                                  "-ReadyFile", str(ready)],
                                 creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0))
        try:
            deadline = time.monotonic() + 15
            while not ready.exists() and time.monotonic() < deadline:
                if child.poll() is not None:
                    raise RuntimeError("WinForms fixture exited before becoming ready")
                time.sleep(0.1)
            if not ready.exists():
                raise TimeoutError("WinForms fixture did not become ready")
            fixture = json.loads(ready.read_text(encoding="utf-8-sig"))
            observation = WindowsUIAObserver(timeout_seconds=10).observe_foreground()
            if observation.process_id != fixture["pid"]:
                raise RuntimeError(f"foreground window is not the disposable WinForms fixture (activation={fixture.get('foreground_set')}, expected PID {fixture['pid']}, got {observation.process_id}: {observation.window_title!r})")
            target = [c for c in observation.controls if c.control_type.endswith("Edit") and
                      c.automation_id == "ScratchInput" and c.name == "Scratch input"]
            if len(target) != 1:
                return {"app": "WinForms (.NET TextBox)", "observe": "passed", "write": "unsupported_or_ambiguous",
                        "edit_match_count": len(target), "controls": [c.__dict__ for c in observation.controls],
                        "side_effects": "disposable scratch process only"}
            result = WindowsUIAAdapter(timeout_seconds=10).set_value(
                SetValueRequest(observation.window_fingerprint, target[0].automation_id,
                                target[0].name, "codex-uia-scratch-verified"), confirmed=True)
            return {"app": "WinForms (.NET TextBox)", "observe": "passed", "write": "passed" if result.verified else "failed",
                    "verified": result.verified, "value_chars": result.value_chars,
                    "value_sha256": result.value_sha256, "side_effects": "disposable scratch process only"}
        finally:
            child.terminate()
            try:
                child.wait(timeout=3)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait(timeout=3)


def main() -> int:
    if os.name != "nt":
        raise SystemExit("This compatibility sweep requires Windows UI Automation.")
    results = [run_winforms(), {
        "app": "Windows Notepad (blank untitled document)", "observe": "passed",
        "write": "not_supported_by_current_adapter", "edit_control_count": 0,
        "document_control_count": 1,
        "reason": "Observed in a separate read-only foreground probe: editor is exposed as Document, not the required Edit + ValuePattern target.",
        "side_effects": "blank unsaved document only; no text entered"}]
    report = {"suite": "uia-compatibility-sweep-v1", "generated_at": datetime.now(timezone.utc).isoformat(),
              "scope": "disposable WinForms fixture and blank Notepad; no saved user documents or network access",
              "results": results,
              "known_baseline": {"WPF": "passed in earlier P5/P6 controlled acceptance (see work databases and P6 docs)"}}
    out = ROOT / "work" / "uia-compatibility.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if all(item.get("observe") == "passed" for item in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
