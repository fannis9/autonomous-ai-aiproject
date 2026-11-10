# M15-1：Modular Host Foundation 架构提案

状态：按控制器冻结决定修订；等待 00/01/02/08 与 Dashboard/conversation owner 复审。仅文档，不授权实现。
兼容目标：现有 CLI、SQLite schema/语义、安全权限和已通过测试行为保持不变。
M15-1 唯一内置项：`conversation`，一个 optional module；不把 autonomy、scheduler、supervisor、reflection 或其他现有服务登记为 modules。

## 1. 依据与当前实现边界

ADR 0001–0008 建立 Python/SQLite、owner 管理的 persistence/runtime、显式权限、固定 Dashboard 路由与统一 lifecycle。当前 `MODULES.md` 的编号是治理 ownership，不是代码 registry。审计确认：CLI (`__main__.py`) 以固定代码显式装配服务；`PersistentAutonomyService`、scheduler、supervisor、reflection 与 `SQLiteStore` 各自持有既有生命周期/持久化语义；不能因引入 host 就接管其 lease、state、checkpoint 或 event。`Settings` 含路径、endpoint、credential 等，不得整体注入模块。

Dashboard 当前 owns `LocalConversationService` 的构造/引用与 `close()` lifetime；conversation handler 只通过固定路由调用该服务；`serve_dashboard()` 和 `__main__.py` 负责显式 adapter injection。M14A implementation review Round 3 已 ACCEPT，范围限合成实现和其既有契约，不代表真实部署批准。M14A live browser smoke 仍单独开放；M15 wrapper 不替代该 smoke，也不重开/扩大 M14A 行为。

## 2. M15-1 分两步授权

### M15-1a：host core（需要独立实施授权）

新增私有 host/registry 核心和其测试；只在 test harness 中构造和运行，不连接 production CLI、Dashboard、conversation route 或现有 service lifecycle。静态 catalogue 只有下文所述一个 optional `conversation` spec，且它无 module-to-module dependencies。Host 自己不开放 HTTP、Dashboard、CLI module start/stop/invoke 或任意 dispatch API。Host 状态/生成代次只在进程 RAM。

### M15-1b：conversation wrapper 与显式 composition seam（另一次授权，须 1a 通过）

在 M15-1a 接受后，才单独授权 wrapper 与明确的 Dashboard composition wiring。Wrapper 仅适配 Dashboard composition 已创建/持有的 `LocalConversationService` 引用及 bounded health projection；不创建新线程、SQLite connection/DB、HTTP route、model adapter 或第二份 session。它不拥有该服务的生命周期。Dashboard composition owner 继续创建服务、挂载现有 conversation routes，并在 Dashboard close 时关闭服务。Host internal lifecycle 只能启动/停止 wrapper adapter 本身，不能代替 Dashboard 对 service 的 lifetime 控制。

## 3. 权威分离：ModuleManifest 与 BuiltinModuleSpec

`ModuleManifest` 是不可信、描述性的声明数据，不是代码加载、依赖、权限、配置或运行状态的权威来源。可信权威是受审源码中的固定 `BuiltinModuleSpec` catalogue。Manifest 必须 exact-match 其对应 spec 的固定描述；任何差异、未知字段、非规范 ID/version/字符串或 schema 错误均 fail closed。即使内置代码携带 manifest，也按输入数据校验，不能凭它扩大 catalogue。

### Descriptive `ModuleManifest`（提案类型）

```python
@dataclass(frozen=True)
class ModuleManifest:
    manifest_schema_version: int   # exact int 1; bool is invalid
    module_id: str                 # ^[a-z][a-z0-9_]{0,31}$
    module_version: str            # strict SemVer core MAJOR.MINOR.PATCH
    display_name: str              # printable ASCII, 1..64 bytes
    declared_dependencies: tuple[str, ...]  # conversation: ()
    declared_capabilities: tuple[str, ...]  # closed descriptive labels; conversation: ()
```

`ModuleManifest` 是 frozen dataclass、exact class、fixed fields only；M15-1a 不接收 dict/JSON/file manifest 输入。所有字符串和 tuple element 都必须是 ASCII canonical values。`module_id` full-match ASCII regex `^[a-z][a-z0-9_]{0,31}$`；`display_name` 为 printable ASCII `[\x20-\x7e]`、长度 1..64 bytes；`module_version` full-match strict SemVer core `MAJOR.MINOR.PATCH`，每段为 `0` 或无前导零的非零数字，总 UTF-8 长度 <=32 bytes；不允许 prerelease/build suffix。`manifest_schema_version` 必须 `type(value) is int` 且值为 1（`bool` 不接受）。tuple 必须为内建 `tuple`，元素必须为精确 `str` 并落在固定描述枚举中。未知/额外字段不能表示；子类拒绝。

Factory 返回 module object 后，在任何 `start/health/stop` 前要求 `type(actual.manifest) is ModuleManifest`，且逐字段、逐类型 exact equality 对应 spec 的 `expected_manifest`。不 normalize、casefold、coerce、反序列化或通过 JSON/string serialization 比较。Mismatch 立即 fail closed、撤销 binding，不执行该对象任何 lifecycle callback。Manifest 的 dependency/capability declarations 只是固定描述，不能定义 DAG edge 或 grant；M15-1 conversation `declared_dependencies=()`。

### Host-owned `BuiltinModuleSpec`（唯一权威）

```python
@dataclass(frozen=True)
class BuiltinModuleSpec:
    module_id: str                     # closed catalogue key
    expected_manifest: ModuleManifest  # exact-match expectation
    factory: BuiltinFactory            # source-coded object reference
    dependency_ids: tuple[str, ...]     # host-owned graph edges
    criticality: Literal["required", "optional"]
    service_bindings: tuple[ServiceBindingSpec, ...]  # host-issued narrow refs
    capability_grants: tuple[CapabilityGrantSpec, ...]
    config_source: FixedConfigSource    # static enum/source, never env/import path
    lifecycle_policy: LifecyclePolicy   # fixed timeout/retry/cleanup policy
```

M15-1 catalogue 是常量、固定顺序，且只有一个 `conversation` optional spec；它的 `dependency_ids=()`。Factory、DAG edges、criticality、service/capability grants、config source 和 lifecycle policy 只存在于受审 `BuiltinModuleSpec`/固定 catalogue。M15-1a 的 `service_bindings=()`、`capability_grants=()`、`config_source=none`；1b 如需真实 `LocalConversationService` reference，须另行授权更新 spec/composition seam。若实现发现必要 module dependency，则停下提 CR，不能改 manifest/spec 私自加边。

执行顺序固定为：先验证整个静态 catalogue/spec、固定 grant/service binding/config source、全部 expected manifest 字段与 schema、以及完整 DAG（包括所有模块间边）；全部通过后才允许调用任一 factory。再逐个 factory construct；返回对象 manifest exact-match 后才允许 start/health/stop。非法 catalogue/spec/grant/DAG 在 factory 前 fail closed，零 factory/模块 callback。

## 4. Fixed registry 与依赖 DAG

`BuiltinModuleRegistry` 只从固定源码 catalogue 建立，不扫描目录、不接收用户提供的 factory，不具备 production mutation/register API。M15-1 不装载任何其他既有 runtime/persistence service 为 module。Host 可以接收由现有 composition owner 显式提供的窄服务引用，但该服务不是由 registry 发现、重建、接管或另起生命周期。

`dependency_ids` 由 spec 独占决定。M15-1 `conversation` 无 module dependencies，故排序即固定的单节点。通用 host core 仍验证未来候选 graph：未知节点、重复 ID/edge、自环、循环、版本不兼容或重复 spec 在任一 start 前失败。不存在 optional dependency 的模糊降级：新增 edge 必须先经 owner/controller CR。

禁止任意路径/import/string 动态加载、entry point/目录扫描、第三方安装、远程 registry、下载/热更新/热加载、用户/环境/DB/HTTP/model 选择 module、self-registration。M15-1 不生成插件系统；未来不可信代码若要装载，须采用独立进程与受限 IPC/OS 权限另行安全审查。

## 5. Module、ModuleContext 与生命周期

```python
class Module(Protocol):
    manifest: ModuleManifest  # exact class; description only
    def start(self, context: ModuleContext) -> None: ...
    def stop(self, context: ModuleContext) -> None: ...
    def health(self, context: ModuleContext) -> ModuleHealth: ...

@dataclass(frozen=True)
class ModuleContext:
    module_id: str
    cancellation: CancellationToken
    services: ModuleServiceView  # only host-issued bindings in BuiltinModuleSpec
    clock: Clock
    logger: SanitizedLogger       # fixed codes/fields only
```

M15-1 context 无 `Settings`、环境、filesystem root、raw `SQLiteStore`/connection、generic service locator、HTTP/model/tool/desktop factory、config namespace/env view、event publisher/subscriber 或另一个 module object。当前 host 不读取 env/config file、不写任何配置或持久状态。必要固定参数只能来自 BuiltinModuleSpec；运行时 service reference 只能来自 Dashboard composition 明确注入。

生命周期 enum 固定为：

- Host: `NEW`, `VALIDATING`, `RUNNING`, `DEGRADED`, `STOPPING`, `STOPPED`。
- Module: `NEW`, `CONSTRUCTING`, `CONSTRUCTED`, `STARTING`, `RUNNING`, `STOPPING`, `STOPPED`, `FAILED`, `QUARANTINED`。
- Callback: `NONE`, `FACTORY`, `START`, `HEALTH`, `STOP`。
- Error code: `NONE`, `CATALOGUE_INVALID`, `SPEC_INVALID`, `DEPENDENCY_INVALID`, `GRANT_INVALID`, `MANIFEST_MISMATCH`, `INVALID_TRANSITION`, `FACTORY_ERROR`, `FACTORY_TIMEOUT`, `START_ERROR`, `START_TIMEOUT`, `HEALTH_ERROR`, `HEALTH_TIMEOUT`, `HEALTH_UNAVAILABLE`, `STOP_ERROR`, `STOP_TIMEOUT`, `CLEANUP_ERROR`, `CLEANUP_TIMEOUT`。
- Cleanup outcome: `NOT_REQUIRED`, `NOT_ATTEMPTED`, `COMPLETED`, `FAILED`, `UNCONFIRMED`。

每次显式 `construct/start/health/stop` 操作都返回 `module_host.py` 内定义的 frozen `HostTransitionResult`：

```python
@dataclass(frozen=True)
class HostTransitionResult:
    module_id: str
    host_state: HostLifecycle
    module_state: ModuleLifecycle
    generation: int            # non-negative; starts at 0, construct attempt -> 1
    callback: CallbackKind
    error_code: HostErrorCode   # enum, includes NONE; never free-form
    binding_revoked: bool
    cleanup_outcome: CleanupOutcome
```

字段仅限上述集合；不含异常文本/repr/path/config/time/token/body/任意 counter。每 module 只在 RAM 保留一个私有 last-result 值；没有 observer injection、额外 status accessor、CLI/Dashboard output、log/event/DB exposure。M15-1a 无 production caller；未来 production consumption 另提 CR。Tests 直接检查 lifecycle operation 返回值。

Callback deadline 以 `time.monotonic()` 绝对 deadline 计，并在 daemon worker 执行。固定单次预算：factory 1.0s、start 5.0s、health 1.0s、stop 5.0s。每个 generation 每种 callback 最多调用一次，无 retry/restart。Host 等待至绝对 deadline；异常映射为上述固定 enum。Timeout 不会杀线程或释放仍可能使用的对象；立即 quarantine/revoke，禁止同一 generation 的任何并发/后续 callback。worker 迟到返回完全丢弃，不改 module/host state、不恢复 binding、不触发 cleanup callback。Host 自己持有并串行化所有状态变更；callback 只返回结果，不得直接写 host lifecycle state。Tests 可在 unittest 边界 patch module-private fixed factory/callback symbols模拟迟到/异常，但生产 API 不接受 observer、factory、registry 或 callback injection。

### 固定 transition/error/cleanup 表

| Operation/current state | Callback | Outcome | Module state / binding | Cleanup / error |
|---|---|---|---|---|
| `construct` / NEW，完整 catalogue/spec/DAG/grant 校验成功 | FACTORY once | factory returns object + manifest exact-match | CONSTRUCTED；binding 保持 spec 状态 | NOT_REQUIRED / NONE |
| `construct` / NEW | NONE | catalogue/spec/DAG/grant 验证失败（尚未调用 factory） | offending module FAILED；binding revoked | NOT_ATTEMPTED / 对应 `CATALOGUE_INVALID`/`SPEC_INVALID`/`DEPENDENCY_INVALID`/`GRANT_INVALID` |
| `construct` / NEW | FACTORY once | sync factory exception | FAILED；binding revoked | NOT_REQUIRED / FACTORY_ERROR |
| `construct` / NEW | FACTORY once | 1s timeout | QUARANTINED；binding revoked | UNCONFIRMED / FACTORY_TIMEOUT；late object discarded；不调用 stop |
| `construct` / NEW | FACTORY once | factory object manifest wrong exact class/value | FAILED；binding revoked | NOT_REQUIRED / MANIFEST_MISMATCH；不调用 start/health/stop |
| `start` / CONSTRUCTED | START once | returns within 5s | RUNNING；binding 保持 | NOT_REQUIRED / NONE |
| `start` / CONSTRUCTED | START once | sync exception | 先 revoke；清理结束后 FAILED | 调 STOP cleanup 一次；cleanup success: COMPLETED/START_ERROR；cleanup exception: FAILED/CLEANUP_ERROR；cleanup timeout: QUARANTINED/UNCONFIRMED/CLEANUP_TIMEOUT |
| `start` / CONSTRUCTED | START once | 5s timeout | QUARANTINED；binding revoked | UNCONFIRMED / START_TIMEOUT；禁止 health/stop；late return ignored |
| `health` / RUNNING | HEALTH once | returns `HEALTHY` within 1s | RUNNING；binding 保持 | NOT_REQUIRED / NONE |
| `health` / RUNNING | HEALTH once | returns non-healthy enum or sync exception | 先 revoke；清理结束后 FAILED | 调 STOP cleanup 一次；cleanup success: COMPLETED/HEALTH_UNAVAILABLE 或 HEALTH_ERROR；cleanup exception: FAILED/CLEANUP_ERROR；cleanup timeout: QUARANTINED/UNCONFIRMED/CLEANUP_TIMEOUT |
| `health` / RUNNING | HEALTH once | 1s timeout | QUARANTINED；binding revoked | UNCONFIRMED / HEALTH_TIMEOUT；不并发 stop；late return ignored |
| `stop` / RUNNING | STOP once | 先 revoke、置 STOPPING；returns within 5s | STOPPED | COMPLETED / NONE |
| `stop` / RUNNING | STOP once | exception | 先 revoke | FAILED / FAILED / STOP_ERROR |
| `stop` / RUNNING | STOP once | 5s timeout | 先 revoke | QUARANTINED / UNCONFIRMED / STOP_TIMEOUT；late return ignored |
| any other operation/state (including repeated start/stop, stop-before-start, health before RUNNING, concurrent operation, or operation after FAILED/QUARANTINED/STOPPED) | NONE | no-op | state unchanged; no binding regrant | NOT_ATTEMPTED / INVALID_TRANSITION |

Start/health exception路径的内部 STOP cleanup 计入该 generation 的唯一 STOP callback；之后显式 stop 是 `INVALID_TRANSITION`，绝不再次调用。`HostTransitionResult.callback` 记录显式请求的主操作（construct=factory、start、health 或 stop）；自动清理结果只体现在 error/cleanup enum 中。Factory 自身必须只构造 inert object，不开 thread/DB、做网络/UI/进程副作用；factory timeout 的迟到对象直接丢弃。

Host aggregate state：所有 optional module 均为健康 `RUNNING` 时 `RUNNING`；任一 module `FAILED` 或 `QUARANTINED` 时 `DEGRADED`；显式 host stop 开始时 `STOPPING`；该 host-level 操作只按 reverse DAG 对尚可停止的 module 各调用一次 stop，并可重复调用以检查/完成聚合关闭，不重复调用任何已尝试的 module callback。全部 module 已到 terminal state 且所有 callback worker 均已实际退出后，host-level 操作才可将 host 置为 `STOPPED`。若线程卡住，host 不报告 STOPPED。`STOPPED` 不自动等于 clean：只有所有需要的 cleanup outcome 均 `COMPLETED` 或 `NOT_REQUIRED` 才可称 clean；FAILED/UNCONFIRMED 必须保留为非 clean 结果。超时 worker 的迟到返回本身不能变更任何状态；随后显式 host stop 只可检查线程已退出并返回 aggregate result，不能再调用该 module callback。工作线程退出事件本身不触发 host/module 状态变更。

M15-1 的 `conversation` optional module start/health failure 只把 host 置 DEGRADED、撤销 host injected binding 并执行上表允许的一次 cleanup；不关闭现有 Dashboard 非 conversation routes。M15-1a 无真实 service binding；1b 的 LocalConversationService construction/reference、binding/revoke、bounded health 与 construction failure 行为全部 deferred，不在 1a 偷做。未来 wrapper 不拥有 thread/DB/route/service lifetime。

## 6. Config、service/capability grant

M15-1 host 不接收/读取环境变量、配置文件或 CLI module selector，也不提供一般 config namespace。`BuiltinModuleSpec.config_source` 固定为 `none` 或经审查的 composition-owned typed reference；M15-1 conversation 的描述配置不携带 endpoint/secret，adapter 与已有 Dashboard composition 配置保持原 owner。

Capability declaration 仅是描述；授权只存在于 host-owned spec 中，并通过按 module identity 绑定的窄 service object 实例化。默认 grant 空集。字符串 `capability`、manifest、module ID、health/capability snapshot 或用户选择都不能授予权限。现有 service 仍执行自己的 authz、lifecycle、confirmation、budget 与 validation。

Conversation wrapper 只适配已有 `LocalConversationService` 引用/构造 seam 和 bounded health；不得调用 start/stop/invoke 动作 API，不拿 raw store 或全局 Settings，不读 `messages()`/transcript 来造 module status。Health 仅固定粗枚举 `ready|busy|waiting_for_lifecycle|degraded|disabled|unknown`，不含 session/request ID、generation counters、selector/endpoint、prompt/response、异常文字；不得增加额外高频 SQLite lifecycle poll。其具体取样复用/接入方式在 M15-1b 单独审查。

## 7. 无 event bus、无持久 host state

此前提案讨论的 in-process event bus/订阅发布协议在 M15-1 完全删除并延期；当前 Module/Manifest/Context/spec 不定义 event fields、event publisher/subscriber、queue、overflow 或 delivery contract。Host 不读取/写入现有 SQLite event journal，不增加 schema/table/state/event/key/config/env。既有领域服务照旧拥有其 persistence 与事件语义，host 不包办、不转发、不改写。

Module generation、lifecycle status、health projection、adapter binding 与错误 enum 仅进程内；Dashboard service/process shutdown 清除这些 host-local values。对话正文继续遵循 M14A RAM-only 边界，绝不写日志、异常、state、events、snapshot、telemetry 或浏览器持久存储。

## 8. Dashboard 与 API 边界

M15-1a 不改 Dashboard snapshot、route、UI 或 CLI composition，不添加模块列表/模块状态 GET，不添加 module start/stop/invoke/call/control API，不修改 `/api/action` 或 M14A conversation routes。Host 的 lifecycle 方法是内部 composition/test protocol，不是外部控制 API。

Dashboard composition owner 继续控制 `LocalConversationService` 的构造、HTTP 路由引用与 shutdown lifetime。M15-1b 可在明确批准的 composition seam 中建立 wrapper 引用，但不让 host 接管 conversation route/service lifetime。Dashboard read-only module list/status projection 推迟至 M15-2，并需要单独 CR（snapshot contract、隐私字段、版本兼容、读取频率、UI 和 file ceiling）。Module status 在 M15-1 不通过网络/浏览器暴露。

## 9. Version compatibility

- Manifest schema、host API、module version 使用固定版本字段；固定 catalogue pin module version 与 expected descriptive manifest。未知 schema、非精确描述匹配、unsupported host API major/version range fail closed。
- 只有 BuiltinModuleSpec 决定兼容范围、dependency version、factory 和 grants；manifest 宣告与 spec 不同即拒绝。
- M15-1 不做 runtime update/version negotiation、不安装依赖、不迁移 durable data。新增字段/API/模块必须经版本化 CR 与 affected-owner/08 review。
- 现有 CLI args/exit/stdout/stderr、SQLite schema v3/key/event/version/lease meaning、Dashboard routes/snapshot、权限与兼容测试保持不变。

## 10. 分阶段迁移与回滚

1. **文档冻结**：本提案经 00/01/02/08 与 Dashboard/conversation owners 审核；决定 catalogue/spec、lifecycle、grant 与两步文件 ceiling。
2. **M15-1a host core**（单独授权）：只新增 host core 与 tests；host 不接 production entrypoint；测试一个 optional conversation spec 和 invalid DAG/manifest cases，不启动真实 Dashboard/LocalConversationService，不写持久数据。旧 CLI/服务完全走旧构造路径。
3. **1a review gate**：验证静态 catalogue、Manifest/spec exact match、零事件/DB/env、生命周期失败/cleanup、CLI/SQLite 不变后由 08/controller 接受；未接受不得做 1b。
4. **M15-1b conversation wrapper/composition seam**（单独授权）：用固定 spec 适配 Dashboard composition 已创建的 LocalConversationService；不造新 thread/DB/route/adapter/session；Dashboard 继续拥有服务、route 和 shutdown。可选 module start fail 时 degraded/撤 binding/cleanup wrapper，Dashboard 非 conversation routes 继续。
5. **M15-1b compatibility/live checks**：运行授权的合成回归；M14A live browser smoke 单独开放/记录，不以合成 wrapper 验收代替。M15-1b 不对外展示 module catalog。
6. **M15-2**：若需 Dashboard read-only module list，先单独提交 CR 批准 snapshot/API/UI contract。更广泛迁移 autonomy/scheduler 等服务也各自单独提案，不登记为 M15-1 模块。

M15-1a/1b 都不写 host/module 持久状态，故无 schema migration。回滚 1a 是删除未接生产的 host core；回滚 1b 是移除 composition wrapper 并恢复现有显式构造路径，不改 M14A `LocalConversationService`、route 或生命周期 owner，不重放生成/动作。不能在模块失败时清除既有 durable checkpoints/leases。

## 11. 后续实现文件 ceiling（两步授权）

### M15-1a：host core only

- 新增 `autonomous_ai/module_host.py`：Manifest/spec types、单个固定 catalogue、validation/DAG、内部 Module lifecycle 和 process-only status；无 production entrypoint wiring。
- 新增 `tests/test_module_host.py`。
- 新增 `docs/handoffs/m15-modular-host-implementation.md`。

### M15-1b：wrapper/composition only（1a 接受后另行授权）

- 新增 `autonomous_ai/builtin_modules/__init__.py` 与 `conversation.py`（若审查认为无需 package 目录，可用同一文件 ceiling 内的单一 wrapper 文件替代，须事前固定）。
- 只在明确批准的 seam 修改 `autonomous_ai/dashboard.py` 和/或 `autonomous_ai/__main__.py`，以引用 composition-owned `LocalConversationService` 和装配 wrapper；不改 routes、snapshot、UI、service lifetime 或通用 CLI 行为。
- 新增 `tests/test_module_conversation_adapter.py` 和经批准的 focused regression additions。
- 新增 `docs/handoffs/m15-modular-host-conversation-wrapper.md`。

不得改 `contracts.py`、`store.py`、schema/migration/event semantics、`config.py`/env loading、`INTERFACES.md`/`STATUS.md`/`MODULES.md`、Dashboard snapshot/schema/UI/route、M14A core service/transport、依赖或任意既有模块核心。M15-2 Dashboard read-only list 和任何越出 ceiling 的需要另提 CR。

## 12. 后续实现验收要求

- Catalogue 运行时仅有固定 `conversation` 一个 optional spec；无 autonomy/scheduler registrations。Catalogue/spec/DAG/grant/config 校验完成前 factory 调用数为零。
- Manifest 接受 exact frozen `ModuleManifest` class 和固定字段；schema version exact int 1；ID regex、ASCII display、strict SemVer core、tuple 元素、unknown/extra/subclass 和 bool/int 混淆均按 §3 精确拒绝。Module 实例 `type(manifest) is ModuleManifest` 后逐字段/类型 exact equality；不 normalize/coerce/serialize compare。
- Manifest/spec mismatch、duplicate ID、unknown/duplicate edge、self-edge、cycle、grant/config source 错误均在 factory 之前拒绝；actual factory object manifest mismatch 发生在 factory 后，但在任何 start/health/stop 前拒绝，且不调用任何 lifecycle callback。
- M15-1a 只有 `module_host.py`、`tests/test_module_host.py`、handoff；不接生产 CLI/Dashboard/service，不读 env/config/store，不写 DB/event/state/schema，不提供 observer injection/status accessor/network/API 控制。对每个 construct/start/health/stop 检查返回 frozen `HostTransitionResult` 的精确字段、enum、固定 last-result RAM policy 和无日志/CLI/UI泄漏。
- Factory/start/health/stop 各自 1.0s/5.0s/1.0s/5.0s absolute monotonic deadline，callback 在 daemon worker；逐种 callback 每 generation 最多一次，零重试。用屏障控制超时和 late return，确认 late return 不改变任何 state/binding、不触发 cleanup/后续 callback。
- 表驱动覆盖 §5 所有合法/非法转换：factory timeout/error/mismatch，start error 后 cleanup success/error/timeout，start timeout quarantine，health healthy/nonhealthy/error/timeout，stop success/error/timeout，重复 start/stop、stop-before-start、health-before-running、并发操作和 terminal-state 操作。invalid transitions 均 `callback=NONE,error=INVALID_TRANSITION,cleanup=NOT_ATTEMPTED`，不产生第二次 callback。
- Optional conversation 的 FAILED/QUARANTINED 使 host DEGRADED、binding revoke；start/health exception 只运行一次 bounded stop cleanup；Dashboard 其他 routes 在 1b 中仍可用。1b 的真实 service binding/revoke/health/construction failure 全部另行审查，不进入 1a。
- Host aggregate RUNNING/DEGRADED/STOPPING/STOPPED 与 callback worker 实际 liveness 一致；有 callback 仍活跃不能宣称 stopped；cleanup 失败/不确定不能称 clean。Host-level stop 逆 spec DAG、bounded、幂等；模块级 stop 仍遵守每 generation 最多一次 callback。
- M15-1b wrapper 只引用 Dashboard composition-owned `LocalConversationService`；不得创建线程/DB/route/额外 session 或接管 service lifetime。Dashboard composition close 对原 service 负责一次。
- Event bus/queue/subscription fields absent；Dashboard snapshot/route/UI、CLI、SQLite schema/semantics 无变化。Generation/status 只在进程内；M14A live browser smoke 单独开放并报告。

## 13. 审计与冻结决定 closure map

| 输入/决定 | 本版落实处 |
|---|---|
| Runtime/persistence audit：保留现有 owner/thread/store/lease/checkpoints；不泛化 context | §1、§5–7、§12 |
| Security audit：manifest 不能决定 import/deps/grants/config；host-owned allowlist 与 exact match | §3–4 |
| Dashboard/conversation audit：Dashboard owns service/route/lifetime；不加模块路由 | §2、§5、§8、§10–11 |
| Controller：M14A impl Round 3 ACCEPT，仅合成实现；不是部署验收 | §1、§10、§12 |
| Controller：registry 只有 optional conversation；不登记 autonomy/scheduler | §2–4、§12 |
| Controller：删去/延期 event bus | §5、§7–8、§12 |
| Controller：BuiltinModuleSpec 是 factory/DAG/criticality/grant/config authority | §3–6 |
| Controller：conversation wrapper 不拥有 thread/DB/route/service lifetime | §2、§5、§8、§10–12 |
| Controller：不改 Dashboard snapshot/API；读列表延期 M15-2 CR | §8、§11–12 |
| Controller：host state process-only，无 persistence/event/schema/env config | §5、§7、§9–12 |
| Controller：optional start failure isolate；stop reverse/bounded/idempotent | §5、§10、§12 |
| Controller：两步实施授权 | §2、§10–11 |

## 14. 待决问题与下一步

Round 2 ACWRC 已按控制器决定关闭并落成 §3–5、§11–13。仍待实现前确认的范围只包括：

- 00/01/02/08 对 exact class/field/value validation、固定 catalogue 和逐项 lifecycle matrix 的最终复审。
- 1b 真实 service binding 的最窄 typed reference、revoke 时序、bounded health 来源/cadence、DashboardService 或 `__main__` composition seam；全部明确 deferred，不是 1a blocker 可以自行解决的授权。
- M14A live browser smoke 的 owner、环境与验收时间；与 M15-1a/1b 合成验收分开。
- 在另行实施授权中确认 unittest patch 的固定 test-only seam，不得添加 production registry/factory/observer injection API。

下一步由 00/01/02/08 对 Round 2 ACWRC closure 复审；随后控制器单独授权 M15-1a，审查通过后再单独授权 M15-1b。未经分别授权，不改代码。
