# Original project resumed — 2026-11-02

The user explicitly selected the original aiproject after being asked to distinguish it from desktop-assistant. This repository is active independently again. Existing preservation snapshot remains unchanged; no work in the DSH/MaiBot project was modified or reassigned.

Changes: AGENTS.md, STATUS.md, PROJECT_CHARTER.md and the historical reference marker record resumption. The launcher now uses ProcessStartInfo with UseShellExecute=false/CreateNoWindow=true and argument-list passing (Windows argv quoting fallback for .NET Framework). Original Start-Process startup failed with an operation-cancelled error; direct model execution succeeded, and the revised launcher actually started Dashboard hidden and reused the matching model. No security settings/elevation changed.

Files: governance documents above, scripts/start_local_assistant.ps1, tests/test_local_launcher_static.ps1, this handoff. No Python API/schema or approval semantics changed.

Verification: launcher AST/static check, node tests/test_action_confirmation_ui.cjs, launcher CheckOnly and git diff --check passed. Live CheckOnly identified model 22756 and Dashboard 11788 on loopback 8080/8765. A browser test copied exact synthetic composer text to an editable goal, generated a signed 60-second preview, and showed unchecked confirmation/disabled submit. SQLite independently confirmed the preview goal was not created. The old action remains uncertain.

Live chat: after checking that no historical goals were runnable, the controller explicitly resumed the lifecycle and started autonomy-run with reflection and autonomous-readonly-goal creation disabled for this run. The UI reached ready, sent a synthetic connectivity message, received the requested local-model response, and returned to ready. This proves a real local model conversation, not task execution. Existing user-task actions still require approval. The old uncertain goal was not resumed.

Limits: M18I real WPF write/readback remains unaccepted; never replay the old uncertain action. Cold model start through the revised helper was not exercised because a directly started matching model was reused; Dashboard creation through the helper was exercised. The Windows PowerShell fallback quoting was not run in a separate PS5 process. Dashboard configuration flags describe its process environment and may differ from this run's explicit autonomy overrides; do not infer effective reflection activity from those flags alone. Unattended production deployment remains unproven.

Next: expand practical task capabilities and finish one fresh explicitly approved action with independent verification. Preserve separate ownership from desktop-assistant and avoid assigning the same module chat concurrently to both repositories.
