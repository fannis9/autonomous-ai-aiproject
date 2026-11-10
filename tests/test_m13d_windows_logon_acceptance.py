from __future__ import annotations

import contextlib
import io
import shutil
import subprocess
import unittest
from pathlib import Path
from uuid import uuid4

from autonomous_ai.synthetic_acceptance import acceptance_root
from scripts.m13d_windows_logon_controller import main as controller_main


class M13dWindowsLogonAcceptanceSafetyTests(unittest.TestCase):
    def test_controller_rejects_noncanonical_uuid_without_opening_a_database(self):
        acceptance_id = str(uuid4())
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr), self.assertRaises(SystemExit) as raised:
            controller_main(["status", acceptance_id.upper()])
        self.assertEqual(2, raised.exception.code)
        self.assertIn("lowercase canonical UUID", stderr.getvalue())

    def test_controller_only_accepts_fixed_actions_and_uuid(self):
        source = Path(__file__).resolve().parents[1] / "scripts" / "m13d_windows_logon_controller.py"
        text = source.read_text(encoding="utf-8")
        self.assertIn('choices=("status", "stop", "snapshot")', text)
        self.assertIn('acceptance_root(args.acceptance_id)', text)
        self.assertIn('root / "autonomy.sqlite3"', text)
        self.assertNotIn("AUTONOMOUS_AI_DB", text)
        self.assertNotIn("database_path", text)
        sample_id = str(uuid4())
        root = acceptance_root(sample_id)
        self.assertEqual(sample_id, root.name)
        self.assertEqual("autonomous-ai-synthetic-acceptance", root.parent.name)

    def test_powershell_orchestrator_uses_fixed_task_contract_and_no_fallback(self):
        source = Path(__file__).resolve().parents[1] / "scripts" / "m13d_windows_logon_acceptance.ps1"
        text = source.read_text(encoding="utf-8")
        required = (
            "DESKTOP-KPNC6JO\\Cypress",
            "Test-ExpectedUserId",
            "[string]$normalizedPrincipal.RunLevel -ceq 'Limited'",
            "-LogonType Interactive",
            "-RunLevel Limited",
            "-MultipleInstances IgnoreNew",
            "-AtLogOn -User $ExpectedUser",
            "-RunOnlyIfNetworkAvailable:$false",
            "-WakeToRun:$false",
            "[bool]$settings.DisallowStartIfOnBatteries",
            "[bool]$settings.StopIfGoingOnBatteries",
            "Disable-ScheduledTask -TaskName $TaskName | Out-Null",
            "Enable-ScheduledTask -TaskName $TaskName | Out-Null",
            "@(Find-HostProcesses)",
            "Start-ScheduledTask -TaskName $TaskName",
            "Unregister-ScheduledTask -TaskName $TaskName",
            "post-removal-negative-start.json",
            "[Text.Encoding]::Unicode",
            "Start-Process -FilePath $Python -ArgumentList $arguments",
            "-RedirectStandardInput $stdinPath",
            "[ValidateSet('status', 'stop', 'snapshot')]",
            "status = 3000; snapshot = 3000; stop = 5000",
            "$process.Kill()",
            "$process.WaitForExit(2000)",
            "$ControllerMaximumOutputBytes = 262144",
            "controller-call-records.jsonl",
            "Get-LoopControllerTimeout",
        )
        for text_fragment in required:
            with self.subTest(text_fragment=text_fragment):
                self.assertIn(text_fragment, text)
        self.assertNotIn("AUTONOMOUS_AI_DB", text)
        self.assertNotIn("& $Python -m", text)
        self.assertNotIn("Register-ScheduledTask -TaskName $TaskName -Force", text)
        self.assertNotIn("schtasks.exe", text.lower())

    def test_bounded_controller_runner_kills_hang_and_continues_without_task_access(self):
        pwsh = shutil.which("pwsh")
        if pwsh is None:
            self.skipTest("PowerShell 7 is unavailable")
        project_root = Path(__file__).resolve().parents[1]
        helper = project_root / "tests" / "fixtures" / "m13d_controller_runner_timeout_test.ps1"
        result = subprocess.run(
            [pwsh, "-NoProfile", "-File", str(helper), "-ProjectRoot", str(project_root)],
            cwd=project_root, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace",
            timeout=15, check=False,
        )
        self.assertEqual(0, result.returncode, f"stdout={result.stdout!r}; stderr={result.stderr!r}")
        self.assertIn("bounded controller runner fixture passed", result.stdout)


if __name__ == "__main__":
    unittest.main()
