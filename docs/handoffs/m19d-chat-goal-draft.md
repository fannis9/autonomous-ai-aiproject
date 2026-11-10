# M19D — user chat message to editable goal draft

- Scope: add a user-authored chat message action and a composer-side action that copy the exact text into the existing goal creation form.
- Files: `autonomous_ai/dashboard_static/app.js`, `autonomous_ai/dashboard_static/index.html`, `tests/test_action_confirmation_ui.cjs`, this handoff.
- Behavior: only `role === "user"` transcript messages get a draft button. The composer action reads only its current input. Blank and over-500-character text is rejected without truncation. Drafts use a generated UUID-based safe goal ID, `user_task`, priority 80, 5 cycles, 1 tool call, and no deadline. Request ID and any prior signed preview/confirmation are cleared. Edited forms require an explicit inline overwrite choice; cancel retains current values. The draft stays editable and existing preview plus explicit create confirmation are unchanged.
- Safety/interface: preparing a draft is RAM-only and performs no fetch, model request, creation, approval, or desktop call. The form repeats that tool budget is not authorization and every desktop action needs its own approval. No backend routes or interfaces changed. M18G inline approval and M18I outcome display code were preserved.
- Verification: `node --check autonomous_ai/dashboard_static/app.js`, `node tests/test_action_confirmation_ui.cjs` (M18G approval behavior plus exact draft text, limits, defaults, reset, and overwrite behavior), and `git diff --check` passed. No service was started and no desktop action was executed or approved.
- Limits: browser rendering was not exercised in a live dashboard session; no runtime or backend behavior changed.
- Next: integrate this static dashboard change and keep the existing signed preview and per-action approval gates in place.
