# Handoff: M24B volatile Dashboard-to-runtime bridge design

- Date: 2026-11-03 (Asia/Shanghai)
- Owner/module: Module 02 — runtime and persistence
- Status: delivered

## Goal and scope

Design a volatile, cross-process path by which an authenticated Dashboard can display and confirm an explicitly supplied M24B clipboard text value and deliver it to the autonomy runtime for one approved clipboard operation. This is documentation only. No clipboard was read or written; no implementation, API/interface, database, service, or other document was changed.

The architecture target is the final desktop assistant: Dashboard is the operator-facing confirmation surface, while the autonomy scheduler process owns active goals, budgets, action approval, one-shot execution, and uncertainty/recovery. A Dashboard-only executor may be useful as an explicitly temporary prototype, but it is not runtime integration and does not satisfy this target.

## Evidence and current process ownership

- `autonomy-run` creates one `PersistentAutonomyService` in the CLI process. It starts the supervisor, scheduler, model guardian, and reminder workers as threads. The scheduler worker owns `AgentRuntime` and `ActionApprovalService`; that service deliberately keeps exact proposed arguments in its process-local `_pending` map. A clipboard proposal's plaintext therefore belongs in this same scheduler process while a proposal is pending and after it is claimed, never in SQLite.
- `dashboard` is a separate CLI command and HTTP process (`serve_dashboard`). It binds loopback, constructs `DashboardService`, opens its own short-lived `SQLiteStore` contexts, and currently may create a separate `LocalConversationService`/`ModuleHost` for chat. The `ModuleHost` is private and in-process, and explicitly keeps Dashboard composition outside its production wiring; it is not a cross-process autonomy broker.
- Existing Dashboard authentication (loopback bind, control token, Host/Origin checks, bounded JSON, and `no-store` response patterns) protects browser-to-Dashboard requests. It does not authenticate Dashboard-to-autonomy IPC. The authenticated operator is acting through an untrusted browser context; request parameters must not themselves carry authority.
- `ActionApprovalService` currently allowlists only `desktop_set_value` and `workspace_create_note`. M24B is a distinct clipboard capability; neither that service nor its current projection is an accepted clipboard authorization seam. Its public interface, persistence contract, route and allowlists require a later explicit implementation approval.
- M24B contract requires exact content preview, a separate non-sensitive attestation, a fresh confirmation tied to content digest/counts and lifecycle/scheduler identity, one consumed action/budget unit, a durable prepared/executing marker before the native write, exact independent readback, and no replay after an ambiguous outcome. The approved core implementation decision is a narrow Python module using an injectable native API boundary; 05's preflight describes a candidate .NET stdin/stdout helper protocol, which conflicts with the implementation approval's exclusions on subprocesses and other files. The integration must treat 05's protocol as design evidence only and align to the approved Python adapter unless the controller later changes that decision.

## Options compared

| Option | Security/lifecycle properties | Fit for final runtime |
|---|---|---|
| **Same-user Windows named pipe** | Keeps Dashboard and scheduler separate. A local pipe can use an explicit DACL limited to the current user and a non-inheritable server handle; the server must additionally authenticate the *expected Dashboard process instance* (for example, verify the connecting client PID and its process token/user SID/session against the Dashboard instance launched by the trusted composition) and bind a fresh random challenge/nonce to one bounded request. Same-user ACL alone is insufficient because any same-user process could connect. Single-instance server, exact framing, size cap, one request/connection, no client-controlled pipe name, one active request, and bounded backpressure are required. It must be owned by the scheduler process and use lifecycle/scheduler lease checks at every authority boundary. Server absence, restart, or broken connection invalidates transient display/confirmation; there is no spool or retry queue. | **Recommended for the current two-process architecture**, conditional on a trusted launcher/identity relation that can authenticate the Dashboard process. It carries the actual volatile content to the runtime authority without merging deployment roles. |
| **Dashboard merged into autonomy host** | Removes cross-process IPC and can place confirmation state beside the scheduler. However, current `dashboard` is a separately launched HTTP server, `autonomy-run` is a CLI lifecycle command, and the private module host does not compose Dashboard into it. A merged host still has a browser trust boundary, concurrent HTTP handling, lifecycle shutdown and in-memory state concerns; it is not a small wiring change and must not make web request threads directly perform clipboard writes. | Architecturally viable only as a separately approved host/product migration. It changes lifecycle ownership/deployment and acceptance surface; not recommended as the M24B bridge slice. |
| **Operator-only Dashboard executor** | Dashboard receives content and can display confirmation, but has no scheduler-owned goal budget, approval claim, durable prepared marker, action binding or runtime uncertainty recovery. A separate Dashboard-local write path would duplicate authority and could write while autonomy is stopped or its lease is stale. | Reject as a representation of final integration. It may exist only as a clearly labeled, isolated prototype with no claim of runtime approval/budget semantics; it is not the recommended migration target. |

## Recommended design: scheduler-owned pipe broker

### Process and component ownership

The autonomy process that owns the current active scheduler lease hosts the sole pipe server/broker. It is created and stopped by the scheduler worker alongside the `AgentRuntime`/approval service, and receives a narrow service handle to a future dedicated clipboard approval coordinator. It must not be hosted by `DashboardService`, `ModuleHost`, the local conversation module, or a CLI process that does not own the active scheduler identity. The Dashboard process is the pipe client and remains only the UI/operator surface.

The trusted application launcher must establish the Dashboard instance identity that the autonomy host will accept, or the controller must approve another equivalent authenticated pairing mechanism. In this repository's current CLI shape the Dashboard and autonomy commands can be started independently, and no trusted parent/child relation is established. Until deployment/launch ownership is specified and tested, the pipe cannot safely infer trust from “same user” or loopback alone; fail closed and do not expose a bridge endpoint.

### Authentication and bounded protocol

Use a fixed, non-user-selectable local pipe name scoped to the current logon session and a restrictive current-user SID DACL. The server accepts one local client at a time, verifies the OS-reported client PID and token/session identity against the registered Dashboard process instance, and rejects remote clients, unexpected processes, elevated/different-session clients, duplicate instances, and all unpaired connections. Pipe ACL is defense in depth; it is not application authentication.

After peer validation, perform a fresh challenge-response: server generates a cryptographically random nonce; Dashboard returns it with the request. The server consumes the nonce once, binds it to the connection and Dashboard process instance, and closes the connection after the response. A replay on another connection or after restart must fail. Do not put plaintext, nonce, or any capability token in command-line arguments, environment, URL, database, logs, event payloads or generic snapshots.

Use a strict versioned length-prefixed UTF-8 JSON protocol with exact key sets and a hard maximum derived from the M24B 2,000-scalar / 8,000-byte content bound plus envelope overhead. Reject oversized frames before allocation, duplicate keys, invalid encoding, trailing frames, wrong version, duplicate request IDs, unknown fields and altered retry payloads. Permit one pending request per active runtime and bounded pipe buffers; apply backpressure by rejecting a second in-flight proposal with a fixed busy response. Never queue content on disk or in an unbounded memory queue. Responses contain only request/action IDs, fixed status/error, digest/counts, expiry, and the complete text only for the specifically authenticated transient review response authorized by the M24B UI contract. All HTTP and IPC responses are no-store; UI renders text as literal content and clears it on completion/invalidation.

### Volatile text, confirmation and authority binding

The browser POST sends one explicit text request to Dashboard over its existing authenticated same-origin route. Dashboard validates request shape and bounds, canonicalizes line endings exactly as the M24B contract defines, computes digest/counts, and forwards the canonical value once over the authenticated pipe. Dashboard may retain the value only in a short-lived request/display object long enough to render the exact review; it must not place it in session storage, local storage, IndexedDB, browser URL/history, logs or snapshots. The autonomy scheduler process becomes the authority owner and holds the exact canonical body only in a dedicated volatile pending-request object keyed by request/action ID; the body must not be copied into generic proposal projection, event/receipt, exception text, or store state.

The runtime returns a review object with full canonical text, counts/digest, operation, CRLF clipboard representation notice, global overwrite/local-observer warning and expiry. Dashboard displays it with `textContent`, requires a separate user non-sensitive attestation and an explicit fresh confirmation. On confirmation, it sends only the opaque request ID, exact digest/counts, confirmation action, and one-time challenge/nonce—not a replacement body. The runtime compares the IDs/digest/counts against its own pending body, rechecks active lifecycle and scheduler run/owner/parent leases, goal/action binding, expiry and budget, then atomically consumes the confirmation into the new M24B-specific approval/execution path. Browser confirmation is evidence of operator intent; it cannot mint runtime authority.

The body must remain available only in volatile runtime memory through the single approved native call/readback. The core clipboard module returns metadata only. Persist only contract-approved IDs, fixed status/error codes, digest/counts, attempt count and timestamps; never persist request text. A durable prepared/executing marker must be committed before entering the native mutation boundary, so restart recovery treats an unfinished attempt as uncertain and non-replayable even though the body is lost. Exact readback success may produce `verified`; an ambiguous post-boundary result is terminal `uncertain`.

### Lifecycle, timeouts, restart and no-replay

- Pipe listener starts only while the autonomy host owns a fresh lifecycle lease and the scheduler is accepting work. Pause/stop, lease loss, owner change or scheduler shutdown closes admission and invalidates pending review objects. Before execution, each operation revalidates both lifecycle and scheduler identity/snapshot and consumes exactly one goal tool-call budget as the M24B contract specifies.
- Give each proposal, review, and confirmation a short monotonic/UTC expiry bounded by policy; bind it to one runtime run, scheduler run/owner/parent and request/action/goal IDs. The exact duration is an implementation decision for 01/02/controller review; expiry may never be extended by retrying the same request.
- A connect/peer-auth/protocol/busy timeout before any durable prepared marker is a fixed pre-execution failure and guarantees zero clipboard calls. Once confirmation is consumed and the prepared marker is committed, any timeout, pipe disconnect, cancellation, crash, restart, helper/native ambiguity, or lost response is `uncertain`, even if the Dashboard never receives the result. No pipe retry, reconnection replay, request reconstruction from digest, old-body recovery, second native attempt, or automatic restoration is allowed. A new attempt requires a new request ID, preview, attestation and confirmation.
- Dashboard reload, browser close, route invalidation, tab teardown, duplicate submit, or lost response clears its volatile body/display and cannot cause automatic resubmission. If the runtime remains alive it may finish its one in-flight attempt, but the result is obtained only through a content-free safe status lookup by opaque ID; if unavailable, show a fixed unknown/uncertain state and require manual inspection/new request.
- Runtime restart drops all pending bodies/nonces. Durable `prepared` without a durable exact verified receipt is reconciled as terminal `uncertain`; it is never redelivered when the pipe reappears. Pending review that had no prepared marker is expired/unexecutable and requires a fresh request. Dashboard restart likewise destroys its transient display state.
- The bridge must not retain pipe messages for later delivery, replay buffered messages after reconnect, or make a best-effort retry after ambiguous send/receive. The client may query metadata-only status by ID, but that query cannot execute or resume the action.

## Cross-module implementation and migration boundary

This document changes no interface. A future implementation proposal must explicitly authorize and coordinate:

- **02 runtime/approval:** a new M24B-specific approval/budget/claim path owned by the scheduler process, durable pre-write marker and restart reconciliation, lifecycle guards, safe metadata receipts, and named-pipe broker lifecycle.
- **08 Dashboard/security:** exact POST schema, transient review surface, literal rendering/clear behavior, CSRF/origin/token/framing/cache behavior, safe status result and browser reload/late-response handling.
- **05 clipboard core:** use the approved Python `autonomous_ai/clipboard.py` injectable adapter and keep native text in the runtime process; resolve the 05 preflight's .NET stdin/stdout suggestion against the later implementation approval before any helper packaging decision.
- **01 contract / controller:** settle endpoint pairing ownership, nonce protocol, expiry, client PID/token validation support, and receipt/status lookup policy. No shared interface or allowlist changes follow from this design alone.

The preferred migration path retains separate Dashboard and autonomy processes and adds a versioned, opt-in same-user pipe only after a trusted launcher can register/verify the Dashboard process instance. If the project later adopts a single combined host, the broker boundary can be implemented as an in-process interface with the same request IDs, one-shot state transitions, lifecycle guards and metadata-only receipts; the Dashboard must still not call the clipboard core or bypass runtime budgets. An operator-only Dashboard executor is not a migration stage to claim as completed runtime integration.

## Modified files

- `docs/handoffs/m24b-volatile-bridge-design.md` only.

## Interface changes

None. Pipe protocol and lifecycle hooks described above are proposals only and are not approved interfaces or implementation authorization.

## Verification performed

- Read root `AGENTS.md`, M24B implementation approval, M24B design/preflight approval, and the M24B contract, Windows helper preflight and security review handoffs.
- Inspected current `__main__.py`, `autonomy.py`, `dashboard.py`, `action_approval.py`, `module_host.py`, `runtime.py`, and project interface/architecture notes to establish process and state ownership.
- No tests run; no service started/stopped; no clipboard API accessed; no code/interface/database changes made.
- `git diff --check -- docs/handoffs/m24b-volatile-bridge-design.md`: passed. Reviewed the complete new handoff diff and confirmed the only changed path is this authorized file.

## Known issues and limitations

- Current CLI starts Dashboard and autonomy as independent commands; no trusted launcher pairing currently proves which same-user process is the approved Dashboard client. A named pipe with a same-user ACL alone is insufficient. This is an explicit deployment/authentication gate, not an implementation detail to assume away.
- The current action approval path does not support clipboard and must not be widened ad hoc. The approved clipboard core is not yet wired to runtime.
- The preflight's .NET helper proposal conflicts with the subsequent core implementation approval's Python in-process native adapter/exclusions. The bridge design intentionally does not settle or implement that conflict.
- The host/runtime architecture and live Dashboard acceptance remain prototype/open; this design does not claim an end-to-end capability.

## Cross-module impact

Future work affects 01 contract, 02 runtime/approval, 05 clipboard core, 08 Dashboard/security and controller deployment/launcher ownership. This design itself changes none of them.

## Decisions requiring approval

- Approve a trusted Dashboard/autonomy launcher pairing and OS-backed client-process/token/session validation model for the pipe, or select a separately reviewed equivalent.
- Confirm short review/confirmation expiry and safe metadata-only status lookup behavior.
- Separately authorize the coordinated implementation slice and later live clipboard acceptance; this handoff authorizes neither.

## Recommended next step

Have 01 and 08 review the runtime-owned pipe authority, browser/runtime plaintext lifetimes and restart/no-replay rules. Have the controller resolve Dashboard process pairing and the Python-vs-.NET helper implementation conflict, then issue a bounded coordinated integration approval before code or real clipboard work.
