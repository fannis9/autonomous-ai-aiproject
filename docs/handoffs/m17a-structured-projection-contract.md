# M17A Structured Candidate Suggestion Projection Contract

Date: 2026-11-02
Status: Controller approved contract; implementation not authorized by this handoff.

## Decision

The approved M17A option is a structured safe projection. This is a docs-only contract update. Snapshot candidate cards remain redacted. The new read may return only fixed display text selected from safe, validated candidate metadata. It must not display or derive text from model-generated candidate titles/content, evidence, events, or observations.

## Fixed vocabulary

| Code | Exact display text | Source mapping |
|---|---|---|
| `GOAL_REVIEW` | 有一项目标建议供你复核。 | Reflection candidate type `goal`; kind `exploration` or `system_maintenance` |
| `MEMORY_REVIEW` | 有一条记忆建议供你复核。 | Reflection candidate type `memory`; category `semantic` or `self_state` |
| `MEMORY_ORGANIZE` | 有一条记忆建议值得整理。 | Reflection candidate type `memory`; category `prospective` |
| `SUPERVISOR_FOLLOW_UP` | 有一项跟进建议供你复核。 | Supervisor source; kind `exploration` |

Code selection is deterministic and closed. No free-form field is accepted or returned. An unsupported or malformed metadata combination fails closed.

## Eligibility and successful response

Only exact `awaiting_review` records that have not expired at lookup time qualify. Reflection `auto_budget_exhausted` is excluded: despite its inclusion in the existing reflection listing/review code, it records an automatic-admission budget outcome rather than ordinary pending review. Expired, approved, rejected, unknown, unsupported, or malformed candidates receive the same generic not-found response.

The successful JSON object contains exactly `candidate_id`, `candidate_type`, `suggestion_code`, `display_text`, `created_at`, `confidence_bucket`, and `actionable`. Source types are `goal`, `memory`, and `supervisor`. IDs are ASCII and at most 29 characters, validated against the source form (`goal-` or `mem-` plus 24 lowercase hex digits, or 24 lowercase hex digits for supervisor). `created_at` is valid ISO-8601 UTC and 1–40 ASCII characters. Confidence must be finite in [0,1] and is bucketed low `[0,.8)`, medium `[.8,.9)`, high `[.9,1]`. `actionable` is always literal `false`.

## Route and security boundary

The only route is `POST /api/candidates/suggestion`, with no query string and exact JSON body `{"candidate_id":"<id>"}`. Require exactly one `candidate_id` string matching the source-specific form: reflection memory `mem-[0-9a-f]{24}`, reflection goal `goal-[0-9a-f]{24}`, or supervisor candidate `[0-9a-f]{24}`; maximum ID length is 29 ASCII characters. Reject missing, duplicate, wrong-type, malformed, or extra body fields. Require exactly one `Content-Type: application/json`; reject transfer encoding and ambiguous, repeated, or noncanonical content length, and cap request body at 1024 bytes (or the stricter existing server limit). GET and all other methods are rejected. It is served only on the existing `127.0.0.1` loopback listener. Require one exact `Host: 127.0.0.1:<port>`, one exact `Origin: http://127.0.0.1:<port>`, and one `X-Control-Token` equal to the page's process-random token using constant-time comparison. No `localhost` alias, URL token, CORS, or remote access. Success is `application/json`, at most 1024 UTF-8 bytes, with `Cache-Control: no-store`. Unknown, malformed, expired, and ineligible candidates return generic `404 not_found`; failed auth returns generic `403 control_request_rejected`.

The read is side-effect free: no candidate/state writes, event appends, goal or memory mutations, scheduling, model or tool calls, or approve/reject/accept behavior. It does not read or return evidence bodies/IDs, candidate title/content, event payloads, paths, model metadata, tracebacks, or secrets. No M17B accept/approve operation is included; any decision action needs a separate approved contract.

The body-bearing POST is solely a lookup transport, not an action. This supersedes the earlier GET route proposal in the M17A core review; its read-only and privacy requirements remain effective except where this method/path/body amendment replaces them. The rationale and explicit security-review supersession note are recorded in `m17a-post-route-amendment.md`.

## Scope and verification

Changed only `docs/project/INTERFACES.md` and this handoff. No Python/JavaScript implementation changes and no tests were run. Verification is limited to `git diff --check`. The contract defines a future implementation boundary; it is not evidence that the route or UI exists.

## Correction note — candidate ID length

The source-specific `goal-` form is 5 ASCII characters plus 24 lowercase hexadecimal characters, so it is 29 characters. The overall candidate ID cap and successful response field bound above are corrected to 29; the memory and supervisor ID forms are unchanged.
