# M18G — Embedded-browser action confirmation

- Scope: fix the reported approval button appearing to do nothing. The old path depended on native window.prompt; embedded-browser suppression was suspected, not independently confirmed.
- Files: dashboard_static/app.js, dashboard_static/index.html, tests/test_dashboard.py, tests/test_action_confirmation_ui.cjs, this handoff.
- Change: approve/deny opens a persistent page form outside the auto-refreshed card list. An exact, manually entered phrase is required before submission. Opening/canceling the form sends no decision. In-flight submissions cannot be duplicated or canceled. The reviewed action binding is captured when the form opens; the server retains final freshness checks.
- Interface changes: none. Existing POST payload, authorization, durable receipts and same-request retry remain unchanged.
- Verification: node tests/test_action_confirmation_ui.cjs passed (open, mismatch, cancel, deny, binding, double submit); node --check autonomous_ai/dashboard_static/app.js passed; two focused Dashboard unittest cases passed (inline UI contract and HTTP security/binding/replay/deny); git diff --check passed.
- Live verification: reloaded the existing IAB tab and clicked Approve. The inline form, exact action phrase, empty focused textbox and disabled submit button were visibly present. No decision was submitted; the action remains pending.
- Limits: other existing controls still use native prompts. They are outside this fix. An older proposal can be rejected by server freshness checks.
- Next: user enters the action-specific phrase and submits; inspect receipt and independent execution verification. No additional architecture approval needed.
