# M34 cognitive-only scheduler scope — implementation handoff

- Date: 2026-11-04
- Owner/module: 00 controller / scheduler, runtime composition and Dashboard projection
- Status: delivered with regression and live read-only Dashboard evidence; production model/goal run pending explicit authorization

## Goal and scope

Provide a real, reusable way to advance zero-tool long-term goals without starting foreground observation, desktop tools, note tools, the unified autonomy lifecycle or idle reflection. Preserve production scheduler/model/persistence semantics rather than creating a test-only runner.

## Modified files

- `autonomous_ai/cognitive_mode.py`
- `autonomous_ai/scheduler.py`
- `autonomous_ai/runtime.py`
- `autonomous_ai/__main__.py`
- `autonomous_ai/dashboard.py`
- `autonomous_ai/advancement.py`
- `autonomous_ai/dashboard_static/app.js`
- `tests/test_cognitive_mode.py`
- `tests/test_scheduler.py`
- `tests/test_runtime.py`
- `tests/test_goal_advancement_dashboard_ui.cjs`
- `README.md`
- `docs/project/LOCAL_ASSISTANT_RUNBOOK.md`
- `docs/project/INTERFACES.md`
- `docs/project/PRODUCT_STAGES.md`
- `docs/project/STATUS.md`
- `docs/handoffs/m34-cognitive-only-scheduler.md`

## Interface changes

- New CLI flag: `scheduler-run --cognitive-only`.
- New scheduler constructor flag: `zero_tool_only: bool = False`.
- New runtime observer: `DurableGoalMetadataObserver`.
- New additive planner constructor option: `allow_actions=False`, which exposes only done/wait Schema branches.
- Scheduler run state/events/results add closed `dispatch_scope`.
- Dashboard safe run/advancement projection accepts only `all_goals|zero_tool_only` and the UI labels the scope.

## Verification performed

```text
python -m unittest tests.test_cognitive_mode tests.test_scheduler tests.test_advancement tests.test_advancement_dashboard -v
python -m autonomous_ai scheduler-run --help
```

Initial result: 22/22 passed; help displayed the explicit cognitive-only contract. A further integrated CLI test used a fake local model and disposable real SQLite goal. It completed one zero-tool exploration goal through the real `main -> scheduler -> AgentRuntime` path. Construction sentinels proved `WindowsRuntimeObserver`, `WindowsSetValueTool`, `WorkspaceCreateNoteTool` and `PersistentReflectionEngine` were not instantiated; the request tool catalog was empty and the scheduler persisted `dispatch_scope=zero_tool_only`.

```text
python -m unittest tests.test_cognitive_mode tests.test_scheduler tests.test_runtime tests.test_advancement tests.test_advancement_dashboard tests.test_dashboard -q
$files = Get-ChildItem tests\*ui.cjs | ForEach-Object { $_.FullName }; node --test $files
```

The initial final group passed 93/93 affected Python checks in 34.710 seconds and all 21 current UI contracts in 375.990 milliseconds. Review then found that the generic planner Schema still advertised an action branch despite the empty tool catalog. `ModelRuntimePlanner(allow_actions=False)` now removes that branch, constrains the prompt to done/wait and validates a real boolean option. The integrated CLI assertion also verifies both remaining Schema branches require `action=null`.

```text
python -m unittest tests.test_cognitive_mode tests.test_scheduler tests.test_runtime tests.test_advancement tests.test_advancement_dashboard tests.test_dashboard -q
```

Final result after the no-action protocol change: 94/94 passed in 36.433 seconds. Python syntax checks passed. UI sources were unchanged after their 21/21 pass and were not rerun.

The controller verified PID 21008 was exactly the standalone Dashboard process, stopped only that PID and started the updated Dashboard as PID 21996. Real loopback HTTP returned 200 and served the cognitive-scope label. Because no scheduler was started, production remained `offline / lifecycle_lease_inactive`, `dispatch_scope=null`, zero runnable, with both lifecycle and scheduler inactive. No model request, goal transition, lease or other production write occurred.

## Known issues and limitations

- No production local-model request or goal advancement was performed.
- The explicit goal title and retrieved memories still enter the configured local model request; the mode is desktop-free, not data-free.
- An empty tool catalog prevents actual tool execution, but poorly structured model output may still fail a cycle rather than completing useful cognitive work.
- This foreground command is not a service, startup mechanism or full autonomous lifecycle.
- It does not itself create a safe zero-tool goal; the user must review and explicitly create/select one.

## Cross-module impact

Default scheduler/autonomy/assistant behavior is unchanged because the new scope defaults off. The scheduler selection filter runs before wake/reproposal transitions. Goal, runtime, memory and model persistence semantics remain unchanged.

## Decisions requiring approval

A real acceptance needs explicit authorization to create a named zero-tool production goal and send its title plus bounded goal metadata/retrieved memories to the configured local model. No desktop observation or tool access is required.

## Recommended next step

Prepare one exact harmless zero-tool goal with two or three cognitive cycles and a bounded wait. After user approval, create it through the normal confirmed goal flow, run one cognitive-only dispatch, inspect/checkpoint, restart the scheduler for the next dispatch, and verify no tool/desktop/reflection state was created.
