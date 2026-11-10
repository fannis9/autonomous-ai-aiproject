# M40 Cua Driver observer — implementation handoff

## Goal and result

Reuse the upstream Windows automation backend for bounded foreground UIA observation without exposing its action surface. Cua Driver 0.38.0 was downloaded as the official Windows x64 bare-binary release into ignored `work/`, verified against GitHub's SHA-256 and Authenticode signer, and probed only with version/tool/daemon/doctor diagnostics. The optional Python observer and supervisor assembly are implemented; production remains unconfigured.

## Modified files

- `autonomous_ai/cua_driver.py`
- `autonomous_ai/config.py`
- `autonomous_ai/synthetic_acceptance.py`
- `autonomous_ai/__main__.py`
- `config/cua-driver-observe-only-policy.yaml`
- `tests/test_cua_driver.py`
- `docs/project/M40_CUA_DRIVER_OBSERVER_APPROVAL.md`
- `docs/project/INTERFACES.md`
- `docs/project/LOCAL_ASSISTANT_RUNBOOK.md`
- `docs/project/PRODUCT_STAGES.md`
- `docs/project/STATUS.md`
- `docs/research/UPSTREAM_REUSE_REFRESH_2026-11-04.md`

## Upstream and host evidence

- Release: `cua-driver-rs-v0.38.0`, source commit `85e2b1318bd77ccf3cfa88ccdf875a4bb7eaed19`.
- Asset: `cua-driver-rs-0.38.0-windows-x86_64-binary.zip`, 35,890,999 bytes.
- SHA-256: `5edaa74d0afa1b55a9668dbc4f32736507bd2bd4d75b18ca1dc8881bb12402b5`, exact match to the GitHub release API.
- `cua-driver.exe`, `cua-driver-uia.exe` and `cua-cursor-theme.exe` all had a valid Authenticode signature issued to `Cua AI, Inc.`.
- `cua-driver --version` returned `0.38.0`; `doctor` reported interactive Session 1, attached `Default` desktop, successful `CUIAutomation` creation and 15 visible windows. No window tree or screenshot was requested.
- The daemon remained stopped. Default content-free telemetry was discovered during the diagnostic, disabled immediately, and its generated installation ID/event markers were erased; only the disabled preference and empty lock files remain in the upstream user config.

## Interface and privacy behavior

`CuaDriverObserver` validates the exact binary version, rechecks the current foreground fingerprint after the project's scope decision, invokes only `call get_window_state` through the configured local pipe, omits screenshots and caps response bytes, UIA nodes, UIA time and returned characters. It strips API/proxy variables from the proxy process environment and never exposes driver stdout/stderr on an error. Response PID/HWND must match the approved identity and screenshot/capture fields are rejected.

The returned `DesktopObservation` keeps the existing transient text/fingerprint shape but has an empty `controls` tuple. This prevents the upstream observation from becoming authority for the legacy `desktop_set_value` selector. Ordinary snapshots and durable events keep their prior hash-only behavior.

## Verification

```text
python -m py_compile autonomous_ai/cua_driver.py autonomous_ai/config.py autonomous_ai/synthetic_acceptance.py autonomous_ai/__main__.py tests/test_cua_driver.py
python -m unittest tests.test_cua_driver tests.test_config
Ran 7 tests — OK

python -c "from autonomous_ai.cua_driver import CuaDriverObserver; o=CuaDriverObserver(r'work\cua-driver-0.38.0\cua-driver.exe'); o._ensure_version(); print('version_ok')"
version_ok
```

The three adapter tests cover exact no-screenshot arguments and bounded truncation, environment filtering and empty legacy action targets, pinned-version/private-error failure, and foreground mismatch before tree invocation. These are fake-process tests plus a real binary version probe, not a real window-content acceptance.

## Known limits and next step

The binary and zip are ignored host-local dependencies, not packaged release artifacts. The project does not manage the daemon lifecycle yet. The policy schema and evaluation behavior were checked against both the upstream permissions guide and `policy.rs` at the exact release source commit: configured YAML is deny-by-default, every named constraint is required, `allowed` compares typed JSON values (including booleans), and unmentioned request arguments do not bypass the named constraints. The policy has still not been loaded by a live daemon because doing so belongs to the separately open production/read-content acceptance. M40 does not improve desktop actions by itself.

After explicit operator approval, start a dedicated daemon with the checked-in policy and custom pipe, configure the two environment variables, select a non-sensitive test window in the observation-scope allowlist, and verify one pause/read/resume cycle without screenshot or foreground change. Then implement a separate Cua-native one-action contract rather than extending the legacy PowerShell selector.
