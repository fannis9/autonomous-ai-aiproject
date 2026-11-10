# M36 modular no-observation profile — implementation handoff

## Goal and result

Add a unified-host profile that can run functional modules without continuous foreground observation. `assistant-run --no-observation` is implemented; default behavior remains unchanged.

## Modified files

- `autonomous_ai/__main__.py`
- `tests/test_autonomy_cli_injection.py`
- `docs/project/M36_MODULAR_OBSERVATION_PROFILE_APPROVAL.md`
- `docs/project/INTERFACES.md`
- `docs/project/LOCAL_ASSISTANT_RUNBOOK.md`
- `docs/project/PRODUCT_STAGES.md`
- `docs/project/STATUS.md`
- `docs/handoffs/m36-modular-observation-profile.md`

## Interface and behavior

The new flag is owned only by `assistant-run`. When selected, `supervisor_worker` becomes a passive `stop_event` waiter and returns a fixed stopped result during lifecycle shutdown. It does not open a worker SQLite connection or construct any observation/model objects. Startup JSON reports `observation_enabled: false` and lists `observation_disabled` instead of `foreground_event_monitor`.

The parent lifecycle still owns pause/stop propagation and joins the passive worker. Other modules are not implicitly disabled. The supervisor Dashboard surface correctly has no fresh child lease/checkpoint to treat as active.

## Verification

```text
python -m py_compile autonomous_ai/__main__.py
python -m unittest tests.test_autonomy_cli_injection tests.test_assistant_host -q
Ran 18 tests in 1.872s — OK
```

The integrated CLI test supplied an observation-source factory that raises if called, reached Dashboard readiness, accepted an external durable stop, joined the host, and found no `supervisor:checkpoint` in the disposable database. No UIA, model network, production service or clipboard call occurred.

The final combined M35/M36 gate ran the CLI, host, clipboard core, bridge, coordinator and fake integration modules together: 57 tests passed in 3.398 seconds. The printed `dashboard_drain_timeout` record belongs to an existing negative-path test whose asserted result is a host fault; the suite passed.

## Known limits and next step

This is construction-time module exclusion, not yet a general plugin manifest or runtime hot-unload system. The parent lifecycle still uses the historical worker name `supervisor` for the passive slot, while truthful child readiness remains absent. A production handoff from the current standalone Dashboard to this unified profile needs separate operator approval because port 8765 is already occupied. Complete M23 first if the user authorizes its exact local-model source read. M37 now supplies the dedicated clipboard action-goal entry that was missing when this profile was first implemented.

