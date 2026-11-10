# M17A POST Route Amendment

Date: 2026-11-02
Status: Controller-approved amendment to the M17A structured projection contract.

## Amendment

Replace the proposed `GET /api/candidates/<candidate_id>/suggestion` with the fixed read-only route `POST /api/candidates/suggestion` and exact JSON body `{"candidate_id":"<id>"}`. Require `Content-Type: application/json`, no query string, and a request body bounded to 1024 bytes or the stricter existing server cap. Reject missing, duplicate, wrong-type, malformed, or extra fields; reject transfer encoding and ambiguous, repeated, or noncanonical `Content-Length` according to the server's parser capabilities. Reject GET and all other methods.

Keep the existing frozen contract for exact Host, Origin, and X-Control-Token checks; loopback-only binding; exact successful response schema; candidate ID source forms and 29-character maximum; eligibility and expiry; generic errors; `Cache-Control: no-store`; and zero side effects. This POST only transports a lookup key. It is not an approval, acceptance, or other action, and it adds no M17B capability.

## Rationale and review supersession

Browser same-origin GET fetches do not reliably include `Origin`, and scripts cannot set the forbidden `Origin` header. The prior combination of mandatory Origin validation and GET could therefore prevent the intended Dashboard UI from making the request. A fixed JSON POST is same-origin checked by the browser and supports the required explicit Origin validation while keeping the lookup key out of the URL.

This amendment supersedes only the method, path, and request-body statements in the original M17A core privacy/interface review and the earlier M17A handoff. Their privacy boundary, exact origin/host/token defense, no-CORS/loopback requirements, generic failure behavior, and side-effect-free read requirements remain applicable. The contract documents in `docs/project/INTERFACES.md` and `m17a-structured-projection-contract.md` carry the amended route. This note does not edit or replace 08's review file.

## Scope and verification

Documentation only: `docs/project/INTERFACES.md`, `docs/handoffs/m17a-structured-projection-contract.md`, and this amendment note. No Python/JavaScript implementation changes and no tests. Verification is limited to `git diff --check`.
