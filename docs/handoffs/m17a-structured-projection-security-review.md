# M17A Structured Projection Security Review

Date: 2026-11-02
Verdict: **ACCEPT WITH CONDITIONS** — contract only; implementation acceptance remains pending.

## Scope and decision

Reviewed only the `M17A structured candidate suggestion projection` section in `docs/project/INTERFACES.md` and `docs/handoffs/m17a-structured-projection-contract.md`. No implementation, tests, or other project security areas were reviewed.

The frozen contract has no direct free-text projection path: the success response has an exact seven-field shape, `display_text` and `suggestion_code` come from a closed four-entry mapping, and unsupported metadata combinations fail closed. Candidate title/content, evidence, event payloads, and observations are expressly excluded. IDs and timestamps are constrained, confidence is reduced to a three-value bucket, and `actionable` is always literal `false`. The snapshot candidate collections stay redacted.

The decision is conditional because the route and Dashboard implementation do not yet exist, and the contract alone cannot establish raw HTTP parser behavior, lookup-side effects, or whether the legacy snapshot remains redacted after the additive route is implemented. Do not treat this as implementation or deployment acceptance. No concrete exploitable free-text or privacy bypass is specified by the reviewed contract.

## Conditions for implementation acceptance

- Validate the source-specific ID form before lookup and bind it to the corresponding source and type. Validate exact `awaiting_review`, unexpired-at-lookup status, source type, and the supported kind/category as one closed combination. Return the same generic not-found response for malformed, missing, expired, ineligible, and malformed-metadata records; do not reveal which check failed.
- Select the display string solely from the fixed mapping. Do not read candidate title/content, evidence bodies or IDs, event payloads, observation text, or arbitrary metadata to build any response field. The response must contain only the seven named fields and their stated enums/bounds. Reject malformed confidence values, including non-finite values and boolean values masquerading as numbers; never return the raw confidence.
- Treat the byte limit as the serialized UTF-8 response-body limit (including Chinese display text), and verify the emitted response is at most 1024 bytes. Keep `Cache-Control: no-store`. Error responses must use fixed generic codes and must not include candidate IDs, storage details, exception text, or other request values.
- Apply route and header checks to the parsed request without accepting aliases: exact route shape, no query, exact loopback `Host` and `Origin` including listener port, exactly one process-random control token checked with constant-time comparison, and rejection of any `Transfer-Encoding`, nonzero `Content-Length`, or repeated `Content-Length`. Exercise duplicate/raw headers through the actual HTTP server/parser, not only a mocked handler. Ensure extra request headers are ignored or rejected without affecting projection, logging, or response content.
- Demonstrate the read has no writes, event appends, model/tool calls, scheduling, or candidate decisions. Confirm the existing snapshot still redacts candidate title/content and evidence after the new detail read is added.

## Minimum reverse-test matrix

These are required implementation checks, not tests run by this review.

| Area | 06 core minimum | 09 Dashboard / HTTP minimum |
|---|---|---|
| Fixed route | Accept only `GET /api/candidates/<id>/suggestion`; reject wrong method, extra/missing path segments, trailing variants, encoded separators, and any query string. No list/search/field-selection route. | Send requests through the real loopback server; verify route matching is exact and does not fall through to another handler. |
| ID, source, status, expiry, type | Cover each valid ID form and all four allowed mappings. Cross product source/ID family with candidate type, supported and unsupported kind/category, exact `awaiting_review`, every terminal/unknown status including `auto_budget_exhausted`, missing/malformed metadata, and expiry before/at/after lookup time. All invalid cases produce the same not-found result. | Verify not-found status/body is generic and indistinguishable across missing, malformed, expired, and ineligible candidates; no identifier or source details leak. |
| Host, Origin, token | Unit-check exact configured host/origin/token policy and rejection for missing, mismatched, repeated values; no aliases or URL token. | Raw HTTP requests for wrong/missing/duplicate Host, Origin, or token; wrong port, `localhost`, scheme mismatch, remote interface, and URL token. Check auth errors are generic `403 control_request_rejected` and token comparison uses constant-time comparison. |
| Body and framing | No request data is consumed to select or construct the projection. | Raw requests with a body, `Transfer-Encoding` (including chunked), nonzero `Content-Length`, repeated `Content-Length` (same and conflicting), and ambiguous framing must be rejected; verify a zero length is handled consistently. |
| Fixed fields, enums, byte cap | Assert exact success key set and types; reject unsupported candidate type, suggestion code, category/kind, confidence, timestamp, and extra fields. Assert `actionable is False`, no raw confidence, and exact code-to-text mapping. Include Unicode JSON serialization and assert UTF-8 body length <=1024. | Parse actual success JSON and assert exact keys, fixed text, enum values, content type, no-store header, and byte ceiling. Assert errors contain no candidate/storage/exception/request text. |
| Read-only and no dispatch | Snapshot relevant persisted state before/after; assert no write, event append, scheduling, candidate mutation, model call, tool call, or approve/reject/accept call. | Exercise the actual Dashboard detail route and assert no write/event/model/tool side effects; no UI action or hidden decision action is triggered. |
| Snapshot remains redacted | Preserve the existing snapshot projection contract and its redaction assertions. | After detail lookup, fetch `/api/snapshot` and assert candidate title/content, evidence, event payloads, and observations remain absent/redacted; the detail read must not enrich or cache snapshot rows. |

## Verification and handoff

- Goal/scope: security and privacy review of the frozen M17A structured projection contract only.
- Modified files: only `docs/handoffs/m17a-structured-projection-security-review.md`.
- Interface changes: none.
- Verification: documentation review only; no tests run, as requested. `git diff --check` and final scope/diff review are required before handoff.
- Known issues: the route is not implemented, so all implementation conditions and reverse tests remain outstanding.
- Cross-module impact: none assessed or implied beyond the contract's explicit 06 core / 09 Dashboard boundary.
- Decisions needing approval: none for this review; the controller's existing approval applies to the contract, not implementation.
- Recommended next step: implement the approved projection within the frozen boundary, then run the reverse-test matrix above before accepting 06 core or 09 Dashboard.

## POST amendment addendum

Date: 2026-11-02
Amendment verdict: **ACCEPT WITH CONDITIONS**.

Reviewed `docs/handoffs/m17a-post-route-amendment.md` and the updated M17A section in `docs/project/INTERFACES.md`. The prior **ACCEPT WITH CONDITIONS** remains valid: changing transport to `POST /api/candidates/suggestion` with a fixed JSON lookup key does not alter the safe projection, generic failure, authorization, or no-side-effect boundaries. It resolves the browser GET/Origin constraint and keeps the ID out of the URL. No new free-text projection or privacy bypass is introduced by this change.

The earlier raw-HTTP matrix's GET/path-specific cases are superseded. For 09 Dashboard, exercise the actual server with POST only: reject GET and other methods, query strings, wrong path variants, missing/duplicate/wrong-type/extra JSON properties (including duplicate `candidate_id` keys), malformed JSON, wrong or repeated `Content-Type`, body over 1024 bytes, and transfer-encoding or ambiguous/repeated/noncanonical/mismatched `Content-Length` framing. Verify exact JSON object shape and ID form before lookup, while retaining exact Host/Origin/token checks, loopback-only binding, generic errors, response byte cap, and no-store behavior. Duplicate JSON keys and raw framing must be tested through the real parser so parser normalization cannot bypass the contract. For 06 core, assert the parsed input contains only one string `candidate_id` and that lookup still has zero writes, events, model/tool calls, scheduling, or decision actions.

Conditions remain implementation-only: no code or tests were changed or run for this addendum. Verification was limited to the two specified documents and the prior review; implementation acceptance remains pending.
