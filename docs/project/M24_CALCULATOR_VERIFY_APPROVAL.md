# M24 Calculator displayed-result verification — preflight approval

Date: 2026-11-03
Controller decision: **read-only technical preflight and contract review approved; implementation and live result read not yet approved**

## Product purpose

Advance Stage 2's requirement for a small set of real-application tasks with independent outcome verification. The proposed bounded task checks whether the value already displayed by the foreground official Windows Calculator equals one short integer explicitly supplied by the user. It verifies the displayed value only; it does not prove Calculator's arithmetic, provide general screen understanding or authorize any desktop write.

## Approved work now

1. Module 05 may inspect installed Calculator identity metadata, existing project code and static UI Automation evidence. It must not launch, activate, switch to, click, type in or otherwise alter Calculator during this preflight. If the intended window is not already foreground, no live result read is allowed.
2. Module 01 may define the fixed request, confirmation, volatile comparison, safe persistence, state and error contracts.
3. Module 08 may perform a privacy/security/integration precheck and define the minimum test matrix.
4. Each module writes only its own M24 handoff. No Python, PowerShell, database, Dashboard or shared interface change is authorized by this preflight.

## Proposed fixed boundary for later review

- One explicit user request supplies one expected plain decimal integer.
- A fresh per-action confirmation binds the expected-value digest/length, purpose, exact foreground fingerprint and fixed Calculator result selector.
- The action never launches, activates, focuses, clicks, types, submits or changes Calculator.
- The helper searches only the exact foreground root for one visible, enabled, non-password `AutomationId=CalculatorResults` element after verifying Calculator process/package identity.
- Expected and observed plaintext stay volatile. Durable state contains only IDs, fixed statuses/error codes, fingerprints, digests, lengths and timestamps.
- The foreground fingerprint is checked immediately before and after the single read. Missing, duplicate, changed, unsupported or malformed evidence fails closed as `could_not_verify`.
- A restart, expired confirmation or uncertain helper outcome requires a new user request and confirmation; nothing is replayed.
- This read-only capability must remain separate from desktop write authority and must not consume or imply a desktop write/tool permission.

## Explicitly not approved yet

- Any live Calculator result read.
- Any new action/tool allowlist entry or modification to `INTERFACES.md`.
- Any runtime, helper, Dashboard, persistence or approval code.
- Window activation, application launch, input injection, screenshots, broad UI tree capture, background polling or automatic retry.
- Reuse, replay or resolution of historical action `1855f293-1b7f-4d04-99da-b38454e80b20`.

## Implementation decision gate

The controller will decide whether to authorize implementation only after receiving:

1. `docs/handoffs/m24-calculator-preflight.md` from 05;
2. `docs/handoffs/m24-calculator-contract.md` from 01;
3. `docs/handoffs/m24-calculator-security-review.md` from 08.

The decision must resolve host identity evidence, the exact selector/read pattern, fixed schemas and closed errors, no-raw-value persistence, confirmation consumption, frontend wording and focused tests. A successful later live check will still prove only one bounded Calculator build/scenario and will not by itself complete Stage 2.
