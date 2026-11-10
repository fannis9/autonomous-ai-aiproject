# M19 controller approval — user task entry and local launcher

Approved by Module 00 on 2026-11-02. These are separate deliveries under the desktop-assistant goal; neither closes the outstanding M18 live execution gate.

## M19D — explicit user message to goal draft (09)

The conversation UI may offer a button on user-authored messages, and an explicit button alongside the composer, to populate the existing Goal creation form from that exact text. Assistant/model/remembered/candidate content cannot use this path. Clicking only prepares a RAM draft; no API write, goal creation, model call, action approval or desktop call occurs. Input must be nonempty and fit the existing 500-character title cap; do not silently truncate. Generate a safe unique goal ID, clear old request/preview confirmation, and visibly show user_task, 5 cycles, 1 tool call, priority 80, no deadline; allow editing and the existing signed preview and explicit creation confirmation. One tool call is only a budget; each desktop action still requires its own approval. Warn before overwriting an edited form. No local/session storage or new backend routes. Do not reinterpret ordinary chat consent as action approval.

09 owns Dashboard static UI and its focused tests. Controller owns INTERFACES.md updates. Hand off exact files, actual checks and remaining limitations.

## M19E — local launcher (12)

Add a repo-local PowerShell launcher and concise runbook to start or inspect the already installed local llama-server and Dashboard, with an explicit option for autonomy. Default to inspection or model/Dashboard only; never silently resume paused/stopped controls, register startup tasks, install services, alter system/network settings, expand listeners beyond loopback, add credentials or kill existing processes. Reuse known configuration via explicit params and existing environment defaults; validate exact paths, port collisions and model readiness with bounded waits. Current shared services must be observed/reused or reported, never restarted just because an observation times out. Start helpers hidden; display only safe startup metadata, never prompt/observation/model response bodies or API keys. A CheckOnly mode must launch nothing. Document foreground/approval handoff and graceful stop through existing CLI. Restrict file ownership to new launcher/runbook, focused launcher checks and its own handoff; no core Python or README edits.

Acceptance distinguishes static validation/mocked process checks from a real user launch. No actual OS startup deployment is approved by this document.
