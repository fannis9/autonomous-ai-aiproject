# M15 Modular Host Foundation 提案交接

## 目标与范围

按 M15 Round 2 ACWRC 与控制器精确决定，收敛 manifest exact-class/exact-field 校验、固定 callback deadline/状态机、TransitionResult 和严格 M15-1a 文件 ceiling。本轮只修订三份 M15 提案文档，不实现代码。

## 已读取审计与基线

- `docs/handoffs/m15-runtime-persistence-boundary-audit.md`：保留 CLI、线程、SQLite store/schema/key、domain lease/checkpoint/event 的 owner；host 不接管持久化或 lifecycle。
- `docs/handoffs/m15-modular-host-security-audit.md`：manifest 不是装载/权限权威；catalogue/factory/dependency/grant 由受审代码固定；同进程不构成 sandbox。
- `docs/handoffs/m15-dashboard-conversation-module-audit.md`：Dashboard composition owns `LocalConversationService` 构造/引用/close；conversation routes 显式 allowlist，不能由模块控制。
- `AGENTS.md`、M15 plan/ADR/proposal、`MODULES.md`、`INTERFACES.md`、`STATUS.md`、ADR 0001–0008 与 package 结构。

## 修改文件

- `docs/project/M15_MODULAR_HOST_PLAN.md` — exact Manifest/spec contract、TransitionResult、固定状态表、deadline、late-return、验收与 1a/1b ceiling。
- `docs/adr/0009-modular-host-and-built-in-module-registry.md` — 同步 Round 2 契约和审查状态。
- `docs/handoffs/m15-modular-host-proposal.md` — 本交接与 ACWRC closure map。

三份审计 handoff 原样保留；其他原有 dirty/untracked work 均保留。没有改代码、`INTERFACES.md`、`STATUS.md`、`MODULES.md` 或审计原文。

## Round 2 ACWRC closure map

| 冻结决定 | 修订位置 | 可验证契约 |
|---|---|---|
| A. No dict/JSON/file input; exact frozen Manifest | Plan §3 | 精确字段；ASCII canonical values；schema exact int 1；ID regex；printable ASCII name 1..64；strict core SemVer <=32；unknown/extra/subclass/type-confusion reject |
| A. Host spec is authority | Plan §3–4 | catalogue/spec/DAG/grant validation completes before any factory; actual manifest exact type and field/type equality before start/health/stop; no normalization/coercion/serialization compare |
| B. Transition result only | Plan §5 | Every explicit construct/start/health/stop returns frozen fixed-field result; one RAM last result/module; no observer injection/accessor/CLI/Dashboard/log/event/DB output |
| C. Fixed callback budgets and no retry | Plan §5, §12 | factory 1s, start 5s, health 1s, stop 5s; absolute monotonic wait; daemon worker; one invocation per callback/generation; late return ignored |
| D. Callback timeout/error state machine | Plan §5, §12 | Factory/start/health timeout -> quarantine + revoke + unconfirmed; start/health sync error -> revoke + one stop cleanup; stop revokes first; exact cleanup outcomes and fixed error enums |
| D. Invalid/repeated transitions | Plan §5, §12 | Repeated start/stop, stop-before-start, invalid health and concurrent/terminal operation -> unchanged state, `callback=NONE`, `INVALID_TRANSITION`, `NOT_ATTEMPTED`; no callback |
| E. Aggregate host state | Plan §5, §12 | All optional module normal => RUNNING; failure/quarantine => DEGRADED; explicit repeatable host-level stop finalizes STOPPED only when terminal and workers actually exited; worker exit alone changes no state; cleanup failure/unconfirmed is never called clean |
| F. 1a ceiling/no 1b leakage | Plan §2、§10–12 | 1a only `module_host.py`, `test_module_host.py`, handoff; no production entrypoint; 1b real binding/revoke/health/construction seam explicitly deferred |

## 冻结范围重申

- M15-1 static catalogue 只有 `conversation` 一个 optional spec；dependency list empty。Autonomy/scheduler 等现有服务不是 modules。
- No in-process event bus, queue, subscription/publication fields, host persistence, DB/event/schema/config-env access, Dashboard snapshot/route/status API, or module start/stop/invoke network surface.
- `BuiltinModuleSpec` owns factory/DAG/criticality/grants/config source; descriptive manifest is never authority.
- M14A implementation review Round 3 ACCEPT 只代表合成实现范围，不代表部署；live browser smoke 单独开放。
- 1b wrapper only adapts Dashboard composition-owned `LocalConversationService` reference/bounded health and cannot own thread/DB/route/service lifetime.

## 接口变化

无代码或当前公共接口变化。`ModuleManifest`、`BuiltinModuleSpec`、`Module`、`ModuleContext`、`HostTransitionResult` 都仍是提案类型，不登记进 `INTERFACES.md`。M15-1a 无生产调用入口；后续 production consumption 需另提 CR/授权。M15-1b 的真实 service binding/revoke/health/construct failure 行为仍 deferred。

## 已知风险与限制

- Daemon worker timeout 不会杀死阻塞线程。超时后 module quarantine、撤销 binding、禁止后续/并发 callback；worker 迟到返回被丢弃且不改状态。永久阻塞可能令 host 保持 DEGRADED，不能声称安全隔离。
- `HostTransitionResult` 不含时间戳、异常文字、路径、配置、token、正文或运行期 counters；只在 operation return 给 direct caller，并在 host RAM 内每 module 留一份 last result。没有额外 accessor/observer。
- 1a factory 必须构造 inert object，不启 thread/DB/network/UI/process。实际 LocalConversationService reference 与其 bounded health 只在 1b 另审。
- M14A live browser smoke 和部署 acceptance 不属于 M15 合成 host tests。

## 实际验证

- 运行 `git diff --check`；未运行实现测试。
- 对三份文档做尾随空白扫描并核对仅改动授权的三条路径。原 worktree 中其他修改/未跟踪文件未整理或覆盖。

## 待决问题（不阻塞文本冻结）

1. 00/01/02/08 对 exact manifest/callback/result/error matrix 的最终复审。
2. M15-1b service binding 的最窄类型、revoke 时序、bounded health source/cadence 与 DashboardService/`__main__` composition seam；均不得回填 1a。
3. M14A live browser smoke 的 owner、环境和 acceptance 时间。
4. M15-1a test-only unittest patch 固定 module-private symbols 的实现细节，不得引入生产 injection API。

## 下一步与文件 ceiling

先由 00/01/02/08 复审 Round 2 closure；控制器随后单独授权 1a。1a 唯一 ceiling：`autonomous_ai/module_host.py`、`tests/test_module_host.py`、1a handoff。1a 接受后，1b 另行授权 wrapper、adapter tests、明确批准的 composition seam 和 handoff；不得移交 service lifetime或改变 Dashboard route/snapshot。M15-2 Dashboard read-only module listing 仍需单独 CR。不得改 shared contracts、store/schema/events/config/env、现有 core modules 或工程目录文件，除非另行批准。

## 审计历史与可保存摘要

三份 M15 审计文档原样保留；本 Round 2 修订不覆盖其事实或建议。M14A implementation Round 3 ACCEPT 只适用于合成实现，不代表 live browser/deployment acceptance。

Round 2 M15 ACWRC 已在 plan 中收敛：manifest 是 exact frozen class，`module_id` 为 `^[a-z][a-z0-9_]{0,31}$`，display name 是 printable ASCII 1..64，version 是无前导零 SemVer core <=32 bytes，schema 固定 exact int 1；factory 返回的 manifest 必须 exact type/field/type match。所有 catalogue/spec/DAG/grant 检查先于 factory。操作返回仅含固定枚举/ID/generation/cleanup 的 HostTransitionResult；无 observer/status accessor。Factory/start/health/stop callback deadline 分别 1/5/1/5 秒，在 daemon worker 运行，每 generation 每 callback 一次，无 retry；timeout quarantine/revoke，late result 忽略。Start/health exception 最多一次 bounded stop cleanup；invalid transition 不调用 callback。Host 仅 RAM 状态。M15-1a 只有 host core + tests + handoff，不接生产入口；1b 真实 conversation binding 与 health 明确 deferred。
