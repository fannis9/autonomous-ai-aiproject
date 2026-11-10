# Desktop assistant delivery roadmap — 2026-11-02

The target remains a persistent local-first desktop assistant with continuous memory, conversation, useful computer actions, explicit long-term goals, controlled proactive behavior and validated learning. The approximate percentages in chat are not measured acceptance results.

| User capability | Current evidence / limit | Next delivery and evidence needed |
|---|---|---|
| See what the assistant is doing and stop it | Dashboard health, goals, approvals, leases and safe action outcomes implemented; M18I focused integration passed 115 tests. Actual process readiness differs from stored status. | Local launcher/runbook, useful diagnostics; actual use through one startup flow. |
| Give a task in ordinary language | Local conversation exists, but text alone does not create an executable goal. | M19D user explicitly turns their own text into an editable goal draft, then previews/confirms through existing goal creation. Assistant output cannot authorize a task. |
| Complete a harmless desktop task | One UIA Edit value operation exists. Latest real Dashboard-approved action ended uncertain, not verified. M18I foreground wait is implemented and independently reviewed at code level. | Fresh fixture, fresh explicit action approval, exactly one write, independent readback and durable verified status. No replay of the uncertain action. |
| Do useful work beyond one input field | Additional actions are not wired into runtime. | After the live gate, select and integrate the next independently verifiable action, with an exact target and action-specific approval. Prioritize note/file workflows and supported applications based on actual user tasks. |
| Remember and use relevant history | Source-linked categorized memory and bounded retrieval exist; keyword search, small real corpus and limited live evidence. | Real user-correctable task history and retrieval use, followed by semantic retrieval when measured failures justify it. Do not treat inferred preferences as authoritative facts. |
| Suggest useful next steps without being disruptive | Bounded reflection, candidates and suggestion-to-goal mapping exist. Quality/attention/feedback lifecycle is incomplete. | Implement explicit snooze/reject and attention settings from the reviewed M19 interaction proposal; evaluate useful-versus-annoying suggestions on user-approved examples. |
| Stay available across sessions | Lifecycle/leases/recovery and selected synthetic soak evidence exist. Windows logon and production deployment remain incomplete. | Repo-local launch first; separately authorized actual logon/backup/recovery deployment later. |
| Improve its behavior without drifting | Declarative skill candidates, evaluation, approval and rollback exist; automatic skill discovery and principle evolution do not. | Connect verified experience to reviewable skill candidates and independent evaluation; preserve existing runtime permissions. |

## Sequencing and ownership

M18I live acceptance remains open without blocking independent M19 usability work. 09 owns M19D chat-to-goal UI; 12 owns M19E local launch/runbook; 00 integrates and records evidence. 02/05/08 own the runtime/desktop/independent review of the live action gate. 03/04/06/07/10/11 retain their registered module boundaries.

Do not mark the project complete when one milestone passes. Completion requires evidence across these user capabilities, relevant live environments and recovery behavior. A fixed test count, single fixture, planning percentage or approval receipt alone cannot establish that outcome.
