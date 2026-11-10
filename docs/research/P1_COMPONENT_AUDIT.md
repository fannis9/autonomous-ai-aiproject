# P1 Component Audit

Reviewed: 2026-10-28. Scope: the project TODO candidates for persistent agent memory, UI automation, and checkpoint orchestration. This is an upstream-source audit, not an installation test of every project. No third-party runtime dependency is adopted by this project as a result.

## Decision summary

Keep the existing Python + SQLite architecture. The current product needs append-only evidence, goal state, restart recovery, a narrow Windows UIA action, and offline/local inference. Adding a second memory engine, vector database, graph database, or agent framework now would duplicate core behavior and increase operational and security surface before a measured need exists.

| Candidate | License / maintenance signal | Windows and local model | Dependencies, data and permissions | Decision |
|---|---|---|---|---|
| [Letta](https://github.com/letta-ai/letta-code) | Active source is `letta-code`; project identifies Apache-2.0 in its repository. | Windows desktop support and local backend; model inference can be separately configured. | Full agent harness, server/runtime, channels and tool execution are much broader than this system. Local backend keeps agent state local. | Defer as an alternative runtime; borrow stateful-agent concepts only if our own runtime becomes insufficient. |
| [agentmemory](https://github.com/rohitg00/agentmemory) | Apache-2.0; active release and changelog activity. | Windows 10/11 is documented, but native Windows requires manually installing its pinned `iii-engine`; local embeddings are available after a model download. | Node >=20 plus a background engine; data defaults outside the repository under `%APPDATA%\\agentmemory`. Optional hooks capture coding prompts/tool output, so transcripts and secrets require privacy controls. Product name is ambiguous; this row refers only to `rohitg00/agentmemory`, not Agent Memory or agentmemory.cc. | Defer; consider a separately isolated cross-agent coding-session-memory integration if that becomes a user requirement. |
| [Mem0](https://github.com/mem0ai/mem0) | Apache-2.0 OSS project; active Python/Node releases. | Local Ollama providers are supported. | Configurable history DB and vector store; typical setup includes provider adapters and a vector backend (Qdrant by default in common examples). OSS and hosted platform capabilities differ. More moving parts than keyword/SQLite memory. | Defer; re-evaluate only if measured retrieval quality fails the current bounded keyword baseline. |
| [Graphiti](https://github.com/getzep/graphiti) | Apache-2.0; active versioned releases. | Python >=3.10; OpenAI-compatible local endpoints including llama.cpp are documented. | Temporal graph with source provenance; normal deployments use Neo4j/FalkorDB/another graph backend. Database backup/export and operations become backend-specific; Kuzu is marked deprecated upstream. | Defer; borrow provenance and temporal-conflict ideas, retain SQLite until graph queries are a demonstrated need. |
| [Cognee](https://github.com/topoteretes/cognee) | Apache-2.0; active releases. | Windows is declared, but current package metadata requires Python `>=3.10,<3.15`; this workspace's Python 3.15 is outside the declared range. Local model paths may download embedding/entity models. | Large ingestion/graph pipeline and dependency set; file intake and service exposure need explicit source restrictions. | Defer; current interpreter incompatibility and extra pipeline/storage outweigh present value. |
| [Cua Driver](https://github.com/trycua/cua) | Repository states Cua Driver/SDK are MIT; Cua Spaces components have separate license terms. | Windows driver uses UI Automation and offers CLI, MCP and SDK interfaces. | Broad app/browser inspection and interaction surface; documentation emphasizes snapshot-before-action and preserving the user's frontmost window. It is an automation driver, not a local model. | Borrow snapshot-before-action and deterministic evaluation patterns; do not replace the project's bounded UIA `ValuePattern` adapter. |
| [Browser Use](https://github.com/browser-use/browser-use) | MIT for the open-source library; active project. | Local browser and Ollama are supported; Windows desktop distribution exists. | Browser profile reuse can expose existing cookies and authenticated sessions; hosted browser/provider costs are separate from local inference. | Defer until browser automation is in scope; current P5 handles native foreground UIA only. |
| [UI-TARS Desktop](https://github.com/bytedance/UI-TARS-desktop) | Apache-2.0 in the UI-TARS project. | Desktop project supports local-device operation and local/remote vision models across Windows/macOS/browser environments. | Screenshot plus mouse/keyboard interaction is broader than accessible-control UIA; Electron/model deployment adds dependencies and permissions. | Reference for future visual fallback only; do not adopt before accessibility coverage is measured. |
| [LangGraph](https://github.com/langchain-ai/langgraph) | MIT; maintained framework and standalone checkpoint packages. | Python support and SQLite checkpointer available. | SQLite saver adds packages including `aiosqlite`; framework checkpoint serialization must be restricted for untrusted DBs (`LANGGRAPH_STRICT_MSGPACK=true` or allow-listed modules). Our runtime already persists bounded goals, event IDs, and action recovery states. | Defer as runtime replacement; borrow checkpoint semantics if concurrency/graph orchestration outgrows the current loop. |

## Compatibility evidence and limitations

- This workspace uses Python 3.15; Cognee's checked-in package metadata excludes it at review time. Re-check upstream metadata before revisiting.
- Local model support and Windows support were checked in upstream repository documentation or package metadata linked above. They are not endorsements of compatibility with this exact machine.
- Licenses and release/maintenance signals can change. Re-check the linked upstream license and release pages before copying code or adding a dependency.
- P5 currently has measured WPF behavior. The separate UIA compatibility sweep records the actual additional control/app results; this source audit does not claim broad compatibility.

## Data portability check

- **Letta:** Current Letta Code documentation says memory import/export and transcript export remain available, while whole-agent AgentFile import/export commands were removed from Letta Code. Local state is stored in a configurable directory; a portable export is not the same as a crash-consistent backup.
- **agentmemory:** Upstream documents browsing, editing, forgetting, and exporting memories. Its store is outside the repo by default; backup must include the configured data directory and engine state.
- **Mem0:** `get_all()` can enumerate memories when a namespace filter is supplied; upstream discussion notes a full raw backup requires backing up configured vector/history stores. Export is therefore scoped or backend-level, not one universal unscoped dump.
- **Graphiti:** Graph state is held by the selected graph backend, so backup/restore follows that backend; no single portable SQLite export was established in this audit.
- **Cognee:** Provider choices affect the storage path; a portable export/restore flow was not verified during this audit. Confirm the exact backend migration before adopting.
- **Cua Driver, Browser Use, and UI-TARS Desktop:** These are interaction systems rather than the project's canonical memory store. Their session recordings, browser profile data, screenshots, and local model artifacts have separate retention/backup concerns; none is a replacement for the project's event archive.
- **LangGraph:** SQLite checkpoints are inspectable/backupable as SQLite data, but deserialization security configuration remains material; checkpoint serialization is not a neutral interchange format.

Portability claims are based on the linked project docs and source, not a hands-on import/export round trip. Our SQLite event and state database remains the canonical auditable record.

## Focused runtime refresh — 2026-10-29

A second, narrower GitHub review covered persistent execution and Windows computer-use projects before adding autonomous goal dispatch. No dependency was added.

| Project/source | Pattern worth borrowing | Decision here |
|---|---|---|
| [OpenHands SDK state](https://github.com/OpenHands/software-agent-sdk/blob/main/openhands-sdk/openhands/sdk/conversation/state.py) | Separate persisted base state, append-only events, bounded iterations, agent-specific durable state, and hooks around tool use. | Keep our event/state split and one-cycle checkpoint; do not import the broader workspace/server runtime. |
| [LangGraph human-in-the-loop](https://github.com/langchain-ai/docs/blob/main/src/oss/langchain/human-in-the-loop.mdx) | Persist before an interrupt and identify each approval-gated call so resume does not accidentally execute it twice. | Keep `awaiting_confirmation` as a durable goal state and never auto-resume it from the scheduler. |
| [Browser Use agent service](https://github.com/browser-use/browser-use/blob/main/browser_use/agent/service.py) | External stop callback, injectable agent state, bounded failures/history, and domain restrictions when secrets are present. | Add an external runtime stop callback now; retain our smaller desktop allowlist and no-secret persistence rule. |
| [AutoGen team lifecycle](https://github.com/microsoft/autogen/blob/main/python/packages/autogen-agentchat/src/autogen_agentchat/teams/_group_chat/_base_group_chat.py) | Explicit pause/resume and save/load ownership rather than treating termination as pause. | Keep pause sticky and separate from stop/cancel; scheduler restart restores state but does not undo suspension. |
| [agent-windows](https://github.com/XiaofengdiZhu/agent-windows) | Serialize GUI mutations because UIA/COM and global input race; use snapshot diffs and deterministic state checks. | Keep one scheduler owner and one action at a time; consider snapshot-diff observation only after measured need. |
| [ai-desktop](https://github.com/MichaelDKulka/ai-desktop) | Fresh observation after every action, action logging, and a physical corner failsafe. | We already require independent read-back and event logs; a hardware-style global failsafe is a future requirement before broader mouse/keyboard control. |

The main conclusion is unchanged: borrow lifecycle and safety patterns, but avoid replacing a working standard-library core with a large agent framework before a measured limitation exists.

## Idle reflection refresh — 2026-10-29

Letta's current sleeptime implementation supports explicit `step-count` and compaction-event triggers rather than running reflection continuously. Its reflection contract separates memory upkeep from procedural skill creation, and its context guidance keeps permissions/hooks in the deterministic harness instead of relying on remembered model instructions. We adopted those boundaries as an event-count-triggered local reflection pass, while retaining SQLite evidence IDs and review gates. OpenHands' explicit treatment of `IDLE` as non-terminal supports keeping an idle scheduler alive for bounded maintenance rather than equating “no current task” with shutdown.

## Unified lifecycle refresh — 2026-10-29

AutoGen's team implementation treats pause, resume, save/load, reset, and stop as explicit lifecycle operations; OpenHands separates live idle states from terminal states. We borrowed that control-plane separation without adopting either framework: `PersistentAutonomyService` owns only the top-level lease, worker lifetime, and durable commands, while the existing supervisor and scheduler retain their independent policies and checkpoints. Letta's harness boundary reinforced keeping permissions outside the model and outside lifecycle startup. A separate SQLite model-call lease serializes requests to the single local llama.cpp/GPU service; it does not add a distributed queue or hidden multi-agent runtime.

## Sources

- [Letta active repository and local/desktop overview](https://github.com/letta-ai/letta-code)
- [Letta local storage and memory/transcript export notes](https://github.com/letta-ai/letta-docs-md/blob/main/self-hosting/index.md)
- [Letta Code AgentFile export deprecation and remaining export support](https://github.com/letta-ai/letta-code)
- [agentmemory Windows, storage, hooks and license](https://github.com/rohitg00/agentmemory)
- [Mem0 repository](https://github.com/mem0ai/mem0), [provider configuration](https://github.com/mem0ai/mem0/blob/main/LLM.md), [scoped retrieval/history API](https://github.com/mem0ai/mem0/blob/main/skills/mem0/references/sdk-guide.md)
- [Graphiti repository and local compatible endpoints](https://github.com/getzep/graphiti), [Python dependencies](https://github.com/getzep/graphiti/blob/main/pyproject.toml)
- [Cognee package metadata](https://github.com/topoteretes/cognee/blob/main/pyproject.toml)
- [Cua Driver repository/license](https://github.com/trycua/cua), [Windows driver behavior](https://github.com/trycua/cua/blob/main/libs/cua-driver/rust/Skills/cua-driver/WINDOWS.md)
- [Browser Use repository](https://github.com/browser-use/browser-use)
- [UI-TARS repository](https://github.com/bytedance/UI-TARS-desktop)
- [LangGraph SQLite checkpoint package/security notes](https://github.com/langchain-ai/langgraph/blob/main/libs/checkpoint-sqlite/README.md)
- [OpenHands SDK conversation state](https://github.com/OpenHands/software-agent-sdk/blob/main/openhands-sdk/openhands/sdk/conversation/state.py)
- [Browser Use external stop and injected state](https://github.com/browser-use/browser-use/blob/main/browser_use/agent/service.py)
- [AutoGen team pause/resume/save/load lifecycle](https://github.com/microsoft/autogen/blob/main/python/packages/autogen-agentchat/src/autogen_agentchat/teams/_group_chat/_base_group_chat.py)
- [agent-windows serialized Windows automation runtime](https://github.com/XiaofengdiZhu/agent-windows)
- [ai-desktop observation/action/failsafe guidance](https://github.com/MichaelDKulka/ai-desktop)
- [Letta sleeptime trigger configuration](https://github.com/letta-ai/lettabot/blob/main/docs/configuration.md)
- [Letta reflection contract](https://github.com/letta-ai/letta-code/blob/main/src/agent/subagents/builtin/reflection.md)
- [Letta memory/skills/harness separation](https://github.com/letta-ai/letta-code/blob/main/src/agent/prompts/letta.md)
- [OpenHands IDLE and terminal-state semantics](https://github.com/OpenHands/software-agent-sdk/blob/main/openhands-sdk/openhands/sdk/conversation/state.py)
