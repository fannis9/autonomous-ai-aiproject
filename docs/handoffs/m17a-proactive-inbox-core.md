# M17A Proactive Inbox — Core Privacy and Interface Review

Date: 2026-11-02
Status: core implementation paused; safe candidate-body projection is not established.

## Scope and outcome

Reviewed repository rules, reflection/supervisor candidate shapes and persistence, Dashboard routes, candidate-list projection, tests, and the Dashboard control/privacy contract. No code, test, or public interface changes were made. The requested user-visible inbox is not safe to implement by returning existing candidate bodies with current validation.

The existing Dashboard snapshot intentionally omits candidate content. Its fixed candidate cards include only candidate ID/type/status/confidence/time/evidence count. `GET /api/snapshot` is the only current Dashboard API GET route outside the separate conversation module routes. The approved contract explicitly redacts candidate bodies and event payloads. A fixed single-candidate read route would be a new public Dashboard API and needs controller/08 approval before implementation.

## Candidate body provenance and current checks

- Reflection candidates persist model-generated `title` (goal) or `content` (memory), along with kind/category, confidence, event IDs, timestamps and status. They are retained only when confidence is at least 0.7 and `PersistentReflectionEngine._unsafe_text` does not match credential-like assignments, a common API-key pattern, email addresses, or phone-number-like strings. This is a narrow pattern filter, not a semantic privacy guarantee. It does not reliably identify names, addresses, financial or medical details, or novel identifiers.
- Supervisor candidates persist a model-generated goal title. Admission requires high significance, confidence at least 0.8, and the model's `sensitivity == "ordinary"`, followed by similar credential/email/phone pattern checks. The `ordinary` label is another model judgment and cannot certify that the title contains no private observation details.
- The reflection prompt asks the model not to propose personal identifiers or credentials, but prompt wording and strict JSON schema do not make output trusted. Candidate evidence IDs are validated against the supplied event batch; this establishes provenance, not safe display content.
- `tests/test_dashboard.py::test_snapshot_omits_candidate_payloads_and_raw_event_payloads` asserts that model response/candidate body text does not enter the snapshot. Existing tests cover candidate review/admission but do not establish that an individual candidate body is safe to display.

## Decision

**Do not add a candidate-body projection or route yet.** Current candidate text may quote or summarize private details from observations. The existing filters reduce common credential/PII leakage but cannot prove a safe projection, and the approved Dashboard schema currently requires candidate content to remain redacted. A length cap, plain-text rendering, escaping, and explicit “View suggestion” click prevent other classes of exposure but do not remove sensitive facts from the text.

The inbox can continue to surface the existing safe metadata. To show useful suggestion content, first choose and approve one of the following privacy contracts:

1. **Structured safe projection (recommended):** change candidate generation to persist a separate display projection built only from a small allowlisted task-template/category vocabulary and bounded enumerated fields. Do not copy free-form candidate title/content or evidence text into that projection. Reject/drop any candidate that cannot be represented without arbitrary observation-derived text. Owner 06 proposes the vocabulary and semantics; owner 08 verifies no free text, evidence payload, path, credential, or candidate-body echo can cross the projection boundary. Update the Dashboard contract and schema only after controller approval.
2. **Explicit original-text reveal:** a per-candidate user click could reveal a bounded plain-text body, with a clear notice that model-generated text may contain private observation details. This is a deliberate relaxation of the current candidate-redaction boundary, not a “safe projection.” It requires an explicit controller/08 privacy decision and must not be implemented under the existing safe-display claim.
3. **Redact-and-drop filter:** add broader deterministic patterns and reject candidates on suspicious content. This can reduce known-format leakage but remains defense in depth; semantic screening cannot prove the remaining text safe. Do not use it alone to authorize a “safe projection.”

## Proposed API contract, pending approval

If option 1 is approved, a narrow read-only interface could be:

- `GET /api/candidates/<candidate_id>/suggestion` with one fixed path shape and a strictly validated known candidate ID; no arbitrary query, search, list, field selection, database selection, or dynamic dispatch.
- Bind only to the existing loopback server. For this explicit reveal-style request, require the exact matching `Origin`/`Host` and the page control token as defense in depth; keep token out of URL, response, and logs. Do not add CORS or remote access.
- Return only a fixed JSON shape containing candidate ID/type and the separately generated allowlisted projection (bounded, plain text; e.g. at most 280 Unicode characters). Never return title/content, evidence IDs/text/event payloads, paths, model metadata/tracebacks, or secrets. Unknown/expired/non-reviewable IDs receive a generic not-found response.
- The operation is read-only: it must not change candidate status, create a goal/memory, approve/reject anything, append an event, schedule execution, or call models/tools. It must not imply approval.
- Keep request bodies absent for GET and enforce existing server request/header limits. Do not add any POST action for viewing.

The exact route, token requirement for GET, response schema, candidate types/statuses, length limit, and fixed projection vocabulary are public-contract decisions for 00/08; this proposal does not authorize them.

## Required 08 acceptance if the contract is approved

- Unknown, expired, rejected, approved, or otherwise ineligible candidates never disclose content; IDs are validated and route matching cannot fall through to arbitrary lookup.
- Wrong origin/host/token and malformed/oversized input fail closed; no CORS or remote binding is introduced.
- Projection is fixed-schema, bounded plain text, and contains no free-form candidate body, evidence ID/text, event payload, path, URL, token, traceback, or credential-like content.
- Repeated viewing leaves candidate state/version, goals, memories, events, and scheduler dispatches unchanged.
- Snapshot list behavior stays redacted; existing snapshot privacy tests remain true. Accessing a displayed suggestion is neither approval nor confirmation of an action.

## Task handoff

- **Files changed:** `docs/handoffs/m17a-proactive-inbox-core.md` only.
- **Interface changes:** none; proposed candidate-detail API is pending approval.
- **Verification:** read-only audit only; no tests were run, per the request to stop if safe projection cannot be established.
- **Known issue:** current free-form candidate text cannot be proven safe by existing checks.
- **Cross-module impact:** any structured projection changes candidate generation/persistence (06) and Dashboard API/UI (09), with privacy acceptance by 08. No source changes were made.
- **Decision required:** 00/08 choose structured safe projection vs. an explicitly relaxed user-reveal boundary; 09 owns UI after the contract is accepted.
- **Recommended next step:** approve option 1's allowlisted display vocabulary with 08, then assign a bounded candidate-projection schema task to 06 and a separate fixed-route/UI integration to 09.
