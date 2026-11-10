# Local Assistant Runbook

This runbook covers the repository-local Windows launcher for the already-installed local model server and Dashboard. It does not install software, register startup tasks/services, edit firewall or network settings, or stop existing processes.

## Current machine configuration

- Model server: `E:\dsh\local-llm\runtime\llama-server.exe`
- Model: `E:\dsh\local-llm\models\Qwen3-8B-Q4_K_M.gguf`
- Model endpoint: `http://127.0.0.1:8080`
- Dashboard: `http://127.0.0.1:8765`
- Python: resolved from `Get-Command python`; project root is derived from this repository.

The launcher at `scripts/start_local_assistant.ps1` defaults to inspecting and starting only the model/Dashboard pair. It does not start autonomy unless `-StartAutonomy` is explicitly supplied.

## Inspect without changes

From the repository root:

```powershell
./scripts/start_local_assistant.ps1 -CheckOnly
```

CheckOnly validates configured file paths, reads listener owners and process command metadata, and performs bounded loopback readiness checks. It does not start processes or write files. `reusable` means the expected process role and endpoint were observed. `available` means there was no listener and no TCP response. An unknown, unverified, ambiguous, or mismatched listener fails closed; the launcher will not replace it.

For alternate ports or paths, pass explicit parameters such as `-ModelPort`, `-DashboardPort`, `-PythonPath`, `-LlamaServerPath`, and `-ModelPath`. Model host accepts only `127.0.0.1` or `::1`. Dashboard implementation currently binds IPv4 `127.0.0.1`; this launcher does not expose a non-loopback option.

## Start model and Dashboard

After reviewing CheckOnly output, run:

```powershell
./scripts/start_local_assistant.ps1
```

Existing matching services are reused. New helpers are started hidden. Model readiness is checked through `/health`; Dashboard readiness is checked through its local root endpoint. Each wait is bounded by `-ReadyTimeoutSeconds` (default 45, maximum 300). A timeout never causes a second launch attempt. If a service started but did not become ready, inspect its PID and local runtime logs manually; this launcher does not kill or restart it. The command output contains status, PID, port and loopback address only; it does not print API keys, prompt/observation text, or model response bodies.

## Optional autonomy

`-StartAutonomy` is a separate opt-in and is not required for chat/Dashboard:

```powershell
./scripts/start_local_assistant.ps1 -StartAutonomy
```

The launcher reuses one matching `autonomy-run` process. If none is present, it reads the existing configured database's lifecycle/control status before considering a new process. A durable paused, stopped, or faulted state fails closed; the launcher never calls `autonomy-resume`, changes control state, or repairs an inconsistent running state automatically. An absent/eligible idle lifecycle may start with the existing environment configuration. Review the configured model, database, cloud/reflection/autonomous-goal settings and side-effect permissions before choosing this option.

The current M19 approval does not authorize a real autonomy launch during this delivery. Existing paused/stopped state must be changed only through the normal explicit operator workflow after reviewing the current status and action-safety boundary.

## Optional upstream Cua Driver observation backend

M40 can replace only the continuous supervisor's PowerShell UIA tree reader with a pinned Cua Driver 0.38.0 proxy. It does not replace runtime actions or start a daemon automatically. Provision the official signed binary, keep telemetry disabled, and start a dedicated foreground daemon in an interactive Windows session using the checked-in deny-by-default policy:

```powershell
$env:CUA_DRIVER_POLICY_FILE = (Resolve-Path .\config\cua-driver-observe-only-policy.yaml).Path
& .\work\cua-driver-0.38.0\cua-driver.exe serve --socket '\\.\pipe\aiproject-cua-observer' --no-overlay
```

Then configure the assistant process in a second terminal:

```powershell
$env:AUTONOMOUS_AI_CUA_DRIVER_EXECUTABLE = (Resolve-Path .\work\cua-driver-0.38.0\cua-driver.exe).Path
$env:AUTONOMOUS_AI_CUA_DRIVER_SOCKET = '\\.\pipe\aiproject-cua-observer'
```

The observer always sends `include_screenshot:false`; the upstream policy admits only that bounded `get_window_state` shape and denies actions. The project still performs its own foreground identity and application/window scope decision first. Do not use a normal unrestricted/default daemon for this backend, do not install the optional perception extension, and do not treat the documented command as approval to read a real window. A live acceptance needs an explicitly selected non-sensitive window and a separately approved service handoff.

## Optional Cua Driver set_value backend

M41 adds one explicitly enabled native `Edit` value write. It must use a second daemon because a new snapshot on the observer daemon invalidates an earlier element token. Start the action daemon in its own terminal with the action policy:

```powershell
$env:CUA_DRIVER_POLICY_FILE = (Resolve-Path .\config\cua-driver-set-value-policy.yaml).Path
& .\work\cua-driver-0.38.0\cua-driver.exe serve --socket '\\.\pipe\aiproject-cua-action' --no-overlay
```

Then add these settings only to the assistant host process:

```powershell
$env:AUTONOMOUS_AI_CUA_DRIVER_ACTION_SOCKET = '\\.\pipe\aiproject-cua-action'
$env:AUTONOMOUS_AI_CUA_SET_VALUE_ENABLED = 'true'
```

`AUTONOMOUS_AI_CUA_DRIVER_EXECUTABLE` remains required. If continuous Cua observation is also configured, its socket must be different. Startup still does not touch a window. The first live action is restricted to a controlled non-sensitive test window because Cua 0.38.0 does not publish a password-field marker in its structured element contract. Do not enable this backend for general applications yet; the command is deployment documentation, not authorization to act.

For the controlled acceptance, reuse the existing `scripts/uia_wpf_fixture.ps1` in a visible terminal. It contains one named scratch field and performs no file or network access. With that window foreground and the action daemon/configuration above active, the existing explicit CLI can obtain the fresh token without a model:

```powershell
python -m autonomous_ai observe-foreground --confirm-readonly
```

Review its `window_fingerprint` and the single `controls` entry, then pass those exact values to the existing `desktop-set-value` command together with a non-sensitive synthetic value and `--confirm-action`. Do not take another Cua action-daemon snapshot between the two commands because that intentionally stales the token. The command records prepared/verified or uncertain metadata in the selected database and never prints or persists the requested value. This manual acceptance route does not require stopping the standalone Dashboard or trusting a model-generated selector.

## Optional cognitive-only goal scheduler

To advance only explicitly created zero-tool goals without starting foreground observation, the full autonomy lifecycle or idle reflection, first inspect the Dashboard's long-term advancement panel and `goal-list`. Then, after separately authorizing the local-model read of the selected goal text, use a bounded foreground run:

```powershell
python -m autonomous_ai scheduler-run --cognitive-only --max-dispatches 1 --exit-when-idle
```

The mode selects only records whose `max_tool_calls` is exactly `0`, uses durable goal metadata instead of `WindowsRuntimeObserver`, constructs an empty runtime tool catalog and records `dispatch_scope=zero_tool_only`. Tool-capable goals, including due waiting goals, are skipped without wake/state mutation. The goal title and configured retrieved memories still enter the configured local model request; this command is therefore not a privacy-free dry run. It also writes normal scheduler leases, run/checkpoint events and goal/runtime progress to the selected database. Review `AUTONOMOUS_AI_DB`, the loopback model settings and the exact goal before starting.

## Optional confirmed native clipboard capability

The unified host can expose the bounded clipboard preview/confirm/status workflow only when explicitly started with:

```powershell
python -m autonomous_ai assistant-run --enable-native-clipboard
```

The flag does not access the clipboard at startup. It only wires the existing scheduler-owned volatile coordinator to the Windows adapter. A live clipboard replacement still needs an active tool-budgeted goal, the complete plaintext preview, explicit non-sensitive-content attestation, a separate one-shot confirmation and exact readback. The previous clipboard value is never saved or restored. Omit the flag to keep the capability unavailable. Standalone `dashboard` and `autonomy-run` never expose it. Do not use this command while the standalone Dashboard already owns the same port; first perform a separately approved graceful handoff. M35 implementation verification does not authorize a real clipboard write.

To run the unified host without foreground/UIA observation, add the independent module flag:

```powershell
python -m autonomous_ai assistant-run --no-observation
```

It can be combined with `--enable-native-clipboard`. In no-observation mode the supervisor slot remains stop-aware for lifecycle integrity, but the foreground source, UIA helper, observation interpreter and cloud observation route are not constructed. Scheduler, model health, reminders, Dashboard and separately enabled capabilities continue. The Dashboard should show observation as unavailable/inactive. Omitting the flag preserves the existing observation-enabled profile.

With M37, leave the clipboard panel's goal ID empty for the normal flow. The Dashboard generates a dedicated `clipboard-action-<uuid>` goal, prepares it paused, and reserves it only for the shown preview. Do not reuse an unrelated goal merely to satisfy the field. Goal preparation and preview still do not write the clipboard; the exact full-text confirmation remains the effect boundary.

For a manual-capability host that must not advance any queued goal, add the M38 profile. The recommended future clipboard acceptance command is:

```powershell
python -m autonomous_ai assistant-run --manual-actions-only --no-observation --enable-native-clipboard
```

`--manual-actions-only` retains scheduler leases and services the manual capability mailbox but does not construct the generic runtime/planner/tools/note workflow/reflection or select, wake and dispatch goals. It does not itself enable clipboard or disable foreground observation; those remain the two separate flags shown above. The Dashboard reports `dispatch_scope=manual_actions_only`. Do not run this command while the standalone Dashboard owns port 8765, and do not treat the documented command as live-operation approval.

## Graceful stop

Use a separate terminal and the same configured Python/environment/database:

```powershell
python -m autonomous_ai autonomy-status
python -m autonomous_ai autonomy-pause
python -m autonomous_ai autonomy-stop
```

Pause is optional; stop is the durable lifecycle stop request. Confirm worker termination and released leases using `autonomy-status` before closing the terminal/session. Do not kill a process to force cleanup; if graceful stop fails, preserve the process and evidence and ask the controller for a bounded recovery task.

Stop Dashboard with Ctrl+C only when running it in a visible foreground terminal. A hidden Dashboard can be stopped through its owning process's documented graceful operator path only; this launcher intentionally has no kill/stop option. Do not stop shared existing processes as part of routine startup.

## Verification scope and limitations

Static PowerShell parsing, the focused launcher checks, and CheckOnly validate syntax, fixed safety properties and current read-only process/port recognition. They do not prove a fresh model/Dashboard launch, durable autonomy lifecycle, long-term reliability, Task Scheduler startup, or production readiness. A real startup requires a separately authorized operator action and review of the current system state.
