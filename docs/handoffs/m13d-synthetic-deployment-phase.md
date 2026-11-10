# M13d Synthetic Deployment Phase Handoff

## B1a result

The literal `python -m autonomous_ai autonomy-run` selector now supports `first`, `second`, and `deployment` phases. Deployment requires a fresh canonical lowercase UUID and a fresh directory under the effective temporary directory. It initializes an isolated SQLite database and fixed markers, then uses the real persistent lifecycle with fixed no-I/O collaborators. One fixed one-cycle, zero-tool sentinel is dispatched. After completion, the supervisor, scheduler, and model guardian remain alive until a durable `autonomy-stop` request is observed. Reuse of the UUID fails closed without changing the existing directory.

`AUTONOMOUS_AI_*` settings cannot redirect this mode. The effective temporary directory may still follow platform `TEMP`, `TMP`, or `TMPDIR` behavior. This is synthetic acceptance only; no Windows Task Scheduler registration, task control, or production deployment evidence was produced.

## Verification

- Selector validation and existing-directory non-touch tests: 2 passed.
- Focused deployment lifecycle and UUID-reuse test: 1 passed.
- Full `tests.test_autonomy_cli_literal_recovery`: 6 passed in 62.255 seconds, including the retained first/second recovery cases.
- `tests.test_autonomy`, `tests.test_supervisor`, `tests.test_scheduler`, and `tests.test_model_health`: 33 passed.

## B1b: status and stop calls

Use the same effective temporary base and the UUID printed or recorded for the deployment process. Set `AUTONOMOUS_AI_DB` to the fixed database path, then invoke the ordinary status and stop commands with the same Python executable:

```powershell
$env:AUTONOMOUS_AI_DB = Join-Path (Join-Path $env:TEMP 'autonomous-ai-synthetic-acceptance') '<UUID>\autonomy.sqlite3'
python -m autonomous_ai autonomy-status
python -m autonomous_ai autonomy-stop
```

Replace `<UUID>` with the canonical UUID passed to `autonomy-run`. If the deployment process uses a non-default effective temp directory, build the path from that same base instead of `$env:TEMP`. `autonomy-stop` writes the durable stop request; the deployment process exits after its workers return. This handoff describes calls only and does not authorize or perform Task Scheduler registration.
