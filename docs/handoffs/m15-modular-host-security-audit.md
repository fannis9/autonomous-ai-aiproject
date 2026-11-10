# M15 固定内置模块宿主：Module 08 安全与集成威胁审计

## 审计结论

当前仓库没有通用模块宿主、production module manifest loader、任意动态 import 或第三方插件 API；M15 应视为待设计/待授权的宿主切片，不能按已有能力描述。首阶段只允许**固定、内置、随应用发布的模块集合**。模块目录、依赖顺序、启动工厂和能力集合必须由受审代码明确列出；manifest 只能提供经过 schema 校验的描述信息，不能决定导入路径、代码位置、依赖边、权限或配置来源。

在 M15-1 的 deny-by-default、安全隔离、状态/事件隐私、生命周期和 Dashboard 无旁路验收完成之前，不开放第三方插件、远程 registry、下载/升级代码、独立模块安装或用户可选 Python import path。当前 Python 进程内的模块是同一信任域：异常捕获不能阻止恶意/错误模块访问进程内存、文件、网络、SQLite 或任意 Python 对象；若未来要装载非内置/非同等受信代码，必须转为独立进程及受限 IPC/OS 权限边界，并另行威胁审查。

本审计只新增本文档，不改实现、公共接口、schema、配置或测试。仓库内原有脏改动与未跟踪文件保留。

## 范围、基线与已存在边界

检查了 `AGENTS.md`、项目模块/架构/接口/manifest 文档、相关 ADR、CLI bootstrap、contracts、store、runtime、Dashboard、模块候选存储与测试注入点。相关事实：

- `docs/project/MODULES.md` 把模块号作为治理 ownership 边界，明确依赖顺序不是引入直接依赖的许可；共享契约、持久 schema、权限边界及跨模块 API 需先提案并经 controller 批准。
- `autonomous_ai/__main__.py` 当前通过固定静态 imports 和具体工厂组合 runtime/services；未发现通用 production module discovery/import loader。`importlib.util.spec_from_file_location` 出现在模块 10 的 synthetic test-store harness，不是生产 loader。
- `autonomous_ai/contracts.py` 明确模型输出是不可信提案，工具合同本身不授予权限；`runtime.py` 由宿主/调用者持有工具注册与逐动作审批，不能由模型或模块自行授予。
- `SQLiteStore` 的 state/event 通用 JSON 存储不会自动做字段脱敏；`dashboard.py` 通过显式字段映射与状态枚举做安全视图，拒绝直接暴露任意 checkpoint/event payload。持久内容的隐私由写入方/领域代码负责，不是存储层默认保证。
- Dashboard ADR 0008 要求复用既有 manager/control function，不提供替代授权路径；保持 loopback、Host/Origin/token 与服务端 route checks，UI 隐藏不能作为权限控制。
- M14A-1 的接受边界仍是：本地纯文本对话、RAM-only transcript/receipt，不写 DB/event/log/status/telemetry/browser storage，不让模型输出变成动作；不得由新模块宿主扩展出通用对话日志或持久化正文。
- `AutonomyRunTestDependencies` 是 `main()` 的显式 Python 参数，仅用于 `autonomy-run` 合成测试；不是 CLI flag/env module selection，省略时 production path 保持既有默认行为。M15 不得把测试注入扩展成生产装载接口。

## 威胁与信任边界

| 威胁 | 典型失效路径 | 影响 | 必要控制 |
|---|---|---|---|
| Manifest 欺骗/混淆 | 名称、版本、依赖、digest、权限或状态字段与实际 import/factory 不一致；重复 ID、大小写/Unicode 归一化、未知字段、版本回退 | 误装未审模块、权限升高、依赖替换 | 内置目录为唯一权威；manifest schema exact、拒未知字段/重复 ID/非规范字符串；manifest 永不提供可执行路径、import string、权限授予、任意配置覆盖。构建/启动时校验实际静态目录与受审版本/代码摘要，任何不一致拒绝启动，不猜测修复 |
| 任意动态 import | 用户/模型/DB/manifest 输入进入 `importlib`、`__import__`、entry point 或文件路径 loader | 任意 Python 执行，绕过宿主授权 | production 无 dynamic import；固定 allowlist 的显式 factory map；路径、模块名、distribution、URL、zip/wheel 均不可由数据输入控制；未知模块一律 fail closed |
| 依赖环/隐藏依赖 | manifest 依赖链循环、运行时反向 lookup、service locator、跨模块共享全局对象 | 初始化死锁、部分对象暴露、授权绕过 | 受审依赖 DAG；启动前拓扑排序并拒绝环/缺项/重复；模块只拿明示的 interface/capability；不得获取任意 host container 或同级模块 registry |
| 启停竞态 | start 与 stop 并发、重复 start、迟到 callback、旧 generation 回写状态、依赖先停止而调用仍在 | 重启后旧任务修改状态、资源泄漏、越过 stop | host epoch/generation；状态机 `NEW→STARTING→RUNNING→STOPPING→STOPPED`（另有 `FAILED/QUARANTINED`）；所有写入校验 generation；stop 禁止新 admission，逆依赖顺序停止，幂等等待/取消；返回旧 handle 的调用拒绝 |
| 模块越权取服务 | 模块从全局 container/store、文件系统、环境变量、HTTP client 或同级对象直接拿未声明能力 | 越过最小权限，获得模型、工具、secret、DB 或网络能力 | 默认不注入服务；opaque object-capability 按身份校验，不用模块自报的字符串权限名做授权；能力按对象/操作/资源范围最小化，撤销与生命周期绑定；绝不给 `SQLiteStore`、credential bag、Dashboard token、通用 model、runtime/tool registry 全对象 |
| 事件/状态快照泄露 | 模块写入任意 event payload/state，Dashboard 泛化展示；异常/日志含正文或 token | prompt、个人数据、密钥及内部状态持久化或对外暴露 | 每模块固定 schema/version、字段 allowlist、字节/深度上限；拒未知字段；事件只允许类型化元数据；不依靠 denylist/redaction；snapshot/status 由 host 安全投影，任何未批准字段不显示。M14A 对话正文永远不得进入 state/event/snapshot/log |
| 故障拖垮宿主 | 插件死循环、阻塞、OOM、线程耗尽、异常退出、锁不释放、启动/停止回调挂起 | 所有模块/Dashboard/lifecycle 不可用 | M15-1 只装载受信 built-in；所有调用有时限/队列/内存/并发预算与取消语义；故障隔离和 readiness gate。Python 同进程无法可靠隔离死循环、内存破坏/进程退出或任意副作用；不能把 try/except 或 daemon thread 称为安全 sandbox。高风险/非受信实现必须独立进程沙箱 |
| Dashboard 替代授权 | 新宿主页直接启停模块、调用 capability、显示任意模块 state；只在前端隐藏按钮 | 越过 domain owner/CLI 权限合同 | Dashboard 仅呈现明确 allowlisted safe view；写操作调用 owning module 的已批准接口并在服务端重复校验当前 state、owner、precondition、request/replay；M15-1 不加通用 module invoke/route/command API；状态字段不产生能力 |
| 测试注入进生产 | test factory/fixture 由 env、manifest、CLI 参数、安装目录或请求数据选择 | 生产绕过真实 collaborator，或者攻击者任意构造对象 | 测试依赖只在显式测试 harness/API 传递，不能由 production config、env、HTTP/CLI 参数或 manifest 启用；生产入口明确拒绝 test mode 值；测试模块不得进入 installed package/production registry；检查打包清单与启动路径 |

## M15-1 必须冻结的规则

### 1. 固定目录、manifest 与依赖

1. module ID 使用闭合 ASCII 命名规则；目录由应用代码/受审版本固定，不通过 `pkgutil`、entry points、目录扫描、环境变量、数据库、Dashboard 或用户文件搜索模块。
2. 只接受宿主内置 catalogue 中的精确 ID/version/schema；manifest 不可信，即使签名也不能自行扩大 catalogue 或权限。启动前完成全量验证：必需字段齐全、未知字段拒绝、字段类型/长度/枚举合法、ID 唯一、版本固定、依赖存在、依赖 DAG 无环、能力声明属于宿主定义的枚举。
3. Manifest 的 `capabilities` 是**请求/文档声明**，不是授权。模块缺少声明、声明未知、声明比宿主策略更宽，均不装载；最终能力由宿主对 ID/version/环境/任务批准表计算，默认空集，并逐项注入实际 opaque capability 对象。
4. 只允许直接依赖受审基础接口；模块不能从宿主 service locator 动态查询同级模块。依赖方向必须保持图无环，新增边是跨模块契约变更，须 owner/controller 审查。
5. 固定模块集合的 hash/版本与运行的 binary/source release 对应；manifest 与代码来源不一致、签名/摘要/版本回退策略无法验证、或读取失败，宿主不得降级到“尽量加载”。

### 2. 权限与能力声明

- 默认拒绝所有 capability。声明、模块 ID、签名、UI 标志、用户安装状态、manifest 权限字符串、模型建议或历史授权都不能单独产生可调用权。
- capability 使用宿主创建的不可伪造对象引用，调用时由宿主验证对象身份、目标模块、operation、资源 scope、有效生命周期和 revoke 状态；不能只接受模块自带的 `{"permission":"..."}` 参数。
- 能力拆到最小动作：只读状态不等于读数据库；数据库 read 不等于任意 SQL；model call 不等于云访问；desktop observation 不等于 desktop write；write 仍受既有 runtime 每动作确认、预算、独立核验与 uncertain-stop 约束。
- secret、token、API key 不通过模块 metadata、event、异常、status、repr、debug log 或可枚举 registry 暴露。若 capability 需要 secret，由专用 host adapter 在调用时使用，不把 secret 值返回模块。
- capability 版本、grant scope、发放依据、撤销方式须有审计记录，但记录只包含受控 capability ID、operation、scope ID、模块版本和结果码，不含秘密、正文或原始 action value。
- module manifest 声明与 Dashboard `capabilities` 展示都只是无权威的状态描述；“可以”字段不能作为授权判断输入。

### 3. 生命周期、故障和停止门槛

- Host 先验证目录与依赖图，然后按拓扑顺序逐个 prepare/start；模块未进入 `RUNNING/ready` 前不接收事件/任务。启动中任一 required module 失败，启动整体 abort 并逆序清理已启动模块。
- 模块状态转移由 host 所有；模块不能自行把自己标为 healthy/authorized，也不能通过陈旧 callback 覆盖新 generation。重复 start/stop 与 stop-before-start 要有确定、幂等结果。
- stop/host shutdown 一开始即关闭新调用 admission、撤销 capability、取消待办、标记 generation 过期；按逆依赖顺序有界 drain/stop，等待期满则 host 进入明确 `FAULTED/UNAVAILABLE`，不能报告成功停止。不得因为超时释放仍可能执行副作用的锁/permit 或启动替代 worker。
- required authority/security/persistence module fault → 整个 host fail closed，不提供可能绕过它的 Dashboard/CLI service。可选 display-only module fault 可隔离并保持 host degraded；只有经冻结的非关键名单、能力上限、资源上限及 health policy 明确允许，才能局部降级。
- 模块异常统一映射为固定、无敏感信息的错误码；原异常只可进入受控诊断边界，不得连同 cause/body/secret 输出给用户。worker timeout 不等价于线程被杀死；有外部副作用的未确认状态必须阻止重放。
- M15-1 的 built-in 同进程模块按可信代码审查，不作对抗性 sandbox 声明。需要执行任意或第三方模块时，先设计独立低权限子进程、固定 IPC schema、超时/资源限制、权限撤销、崩溃隔离、升级/回滚及跨平台威胁模型。

### 4. 事件、状态、快照与 M14A 隐私

- Host 接收事件时检查事件类型 allowlist、schema/version、字段长度/深度/数量与 source authority；模块不得自定义可持久 event type、state key、correlation data 或写入任意 JSON。event/state payload 默认禁止自由正文、credential、prompt/response、动作参数、原始观察与异常文本。
- 模块 state 用固定 per-module schema 与 migration version；启动/恢复时逐字段验证。拒绝未知字段，拒绝超界对象，拒绝模块提供的任意对象 `repr`/pickle。State snapshot 面向 UI 的安全投影必须单独 schema，不可把持久 state 原样序列化。
- Dashboard status 只显示明确 allowlist 的低敏元数据；未知字段、模块自定义 HTML、path、token、prompt、response、模型错误正文和 raw event payload 一律不展示。Dashboard route 必须通过 owning service API；没有通用模块 RPC 路由。
- **M14A 无正文规则继续生效：** local conversation 的输入、prompt、context、response、transcript、digest、session/request IDs 不通过模块宿主的 event bus、状态快照、日志、异常、模块健康信息、Dashboard snapshot、遥测或浏览器持久存储；只允许既有受限 conversation response 在 RAM 使用期内承载正文。模块宿主不得把 conversation service 声明为可观测/可持久化模块。

### 5. 测试注入与构建发布

- 生产装载表不能包含 `tests`、`tests.fixtures`、`synthetic_acceptance` 或 test collaborator factories。测试 harness 显式构造假的窄接口对象；不得通过生产 CLI/environment/manifest/Dashboard 开关选择工厂/模块。
- 对 release artifact 做 package inventory，确认没有测试 fixture、动态加载器、第三方扩展目录、未审模块源。CI 检查 import graph 与 manifest/catalogue 一致性，但静态检查不能替代运行时拒绝未知 ID 的测试。
- 任何 built-in module 增删、版本/依赖/capability/state schema 改动必须经受影响模块 owner + Module 01/02/08 与 controller 的窄 CR；不能由模块自更新。

## M15-1 验收矩阵（进入实现前冻结）

1. **Catalogue/manifest：** 已知模块可按固定顺序装载；未知 ID、拼写/大小写变体、重复 ID、未知字段、缺字段、错误类型、超长值、版本回退、hash/signature 错、代码/manifest 不匹配、权限声明未知/过宽均启动拒绝；没有文件/URL/entry-point discovery。
2. **导入边界：** 注入任意 `module_path`、`factory`、URL、wheel/zip、`__import__` 文本和 env var 不会触发 import；扫描 production source/build 对 `importlib`/`__import__`/entry points 的允许点做精确审查；已安装未知包不会被自动发现。
3. **依赖图：** 缺依赖、环、自环、重复边、版本不兼容、初始化顺序错误均在任何 side effect 前拒绝；依赖合法时按稳定拓扑次序启动、逆序停止。模块不得查询未声明 sibling 或 host service locator。
4. **Capability：** 空声明/未配置能力默认拒绝；伪造同名/复制字段 object、跨模块转交对象、scope 越界、过期 generation、已撤销对象、错误 operation 均拒绝；合法窄能力只能执行约定 operation。测试证明模型文字、manifest 字符串、Dashboard snapshot 与 user config 无法生成 capability。
5. **Lifecycle/races：** 并发 start/start、start/stop、stop/start、shutdown/callback、dependency fault、迟到 callback、重复 stop；所有状态 epoch 单调且旧 epoch 写入拒绝。Stop 必须先关 admission/revoke，再 bounded drain/逆序 stop；超时保持 faulted/unavailable，不假报 stopped、不释放可能运行中的 side-effect gate。
6. **故障隔离：** prepare/start/event/health/stop 抛错、阻塞、超时、资源上限、线程异常分别触发定义的 required-fail-closed 或 optional-degraded policy；无无限重试/重启风暴；日志/错误不含对象 repr、stack 内正文、secret。确认同进程故障无法提供任意代码 sandbox 的限制已写入产品/部署说明。
7. **事件与状态隐私：** 任意字段、超深/超大 JSON、未知 schema、正文/secret/prompt/response/action/raw observation、异常字符串写入均拒绝；restore snapshot 重复做 schema 验证；测试导出 DB/WAL/event/state/status/日志与 Dashboard 页面，确认无被禁止字段及 M14A 对话内容。
8. **Dashboard 无旁路：** 未知模块 route/method/API 一律拒绝；只显示 host 生成的安全投影；任何写操作需要现有 owner interface、current state/precondition、server-side authorization/replay/error rules；UI 删除按钮/伪造 capability 字段不得改变服务器结论。
9. **测试注入不进入生产：** CLI/env/config/manifest/HTTP 参数带 test selector、fixture module path 或 fake factory 都被生产入口拒绝；正常生产默认构建的是固定 built-in catalogue；打包清单不包含 fixture；synthetic harness 可显式注入但没有副作用能力。
10. **边界/回归：** 旧 runtime、M14A、Dashboard、lifecycle、privacy/security focused tests 保持通过；禁止模块 spy 为零；M14A plaintext 不落盘、不入日志、不入 snapshot；不存在通用模块加载路径的负向测试。

## 外部扩展开放门槛

下列事项全部完成并单独获得 controller/affected owners 批准前，明确禁止开放第三方插件、插件市场、远程 registry、远程代码更新、独立安装包、用户指定 import path 或模块自升级：

1. 明确攻击者能力、OS/账户隔离和插件不可信模型；证明隔离边界（推荐独立进程 sandbox），而非只靠签名、virtualenv、Python exception handling 或 capability manifest。
2. 固化并评审插件包格式、签名/信任根、版本/rollback、依赖锁定/supply-chain、漏洞响应、撤销、更新原子性与可审计来源；远端 registry 不能提供可执行任意 URI 或隐式更新。
3. 建立受限 IPC capability protocol，明确每操作 scope、用户授权、预算、速率、deadline、取消、幂等、secret handling 和 revoke；默认无网络/文件/进程/DB/tool 权限。
4. 证明 OS 级身份/权限、进程资源隔离、文件/网络隔离、崩溃恢复和 host 在插件挂死/崩溃时仍 fail closed；确认 Windows 与其他目标平台策略一致。
5. 完成独立安全审查、恶意包/混淆/签名回退/依赖投毒/IPC fuzzing/启动停止压力/数据泄漏测试，建立发布阻断和事故回滚流程。
6. 重新评估隐私、Dashboard、事件/state/schema、数据删除/升级/兼容策略；确认 M14A 无正文边界不被扩展能力削弱。

签名仅证明某个密钥批准了包，不能证明代码安全；manifest capability 仅声明需求，不能授予权限；审核通过也不代替运行时最小权限隔离。每项都需独立成立。

## 风险结论、跨模块影响与审批

- **当前风险等级：** 若把 M15-1 限于受审的固定内置代码，主要风险可由 catalogue、capability object、DAG、host 生命周期、safe state projection 和强制测试控制；若任意 Python 模块在宿主进程装载，影响为宿主进程完整权限，不能接受为安全插件系统。
- **关键跨模块 owner：** Module 01 冻结 module/capability/state contracts；02 决定 lifecycle/store/event 事务、stop/recovery 与状态 schema 边界；04/05/06/07 声明各自可被 host 注入的最小窄接口及禁止副作用；08 维护 adversarial/integration 验收与 fail-closed gates；Dashboard owner 维持无 alternate authorization path；00/controller 批准任何共享 contract、权限或扩展装载变化。
- **接口影响：** 本审计未提出已批准的生产 API/schema 变更。未来若 host 需要 module lifecycle/capability 接口，必须先在 `INTERFACES.md` 提窄 proposal，列出权限、错误、取消、版本、迁移、隐私与回滚，再经批准实施。
- **审批待定：** M15-1 模块 catalogue、required/optional 分组、具体 capability matrix、资源/停止期限、哪些状态字段可进 Dashboard、安全故障日志策略，以及后续是否/何时进入独立进程 plugin architecture。本文档不做这些治理决定，只列必需的冻结项。
- **推荐下一步：** Module 01/02/受影响模块 owner 先将 M15-1 的 catalogue、DAG、能力 grant、状态 schema、生命周期状态机及模块关键性矩阵写成方案；Module 08 根据本审计冻结测试矩阵；controller 再单独授权实现。第三方/远程/独立安装保持关闭。

## 修改、验证与保存摘要

- 目标：M15 固定内置模块宿主的 Module 08 安全/集成威胁审计。
- 本轮唯一新增文件：`docs/handoffs/m15-modular-host-security-audit.md`。
- 未改实现、测试、接口、schema、配置、项目计划或既有 handoff；工作区其余既有改动保留。
- 测试：未运行；本轮为文档审计，没有代码行为变化。
- 验证：执行 `git diff --check`；另检查本未跟踪 handoff 无尾随空白，并检查授权路径范围。Git 报告若干预先存在文件 LF→CRLF 提示，不是 whitespace error。
- 已知限制：这是对当前仓库边界及 M15 未来宿主风险的设计审计，不是模块宿主实现安全证明、sandbox 认证或第三方代码审查。

**可保存摘要：** 当前没有通用 production module loader；M15-1 只可做固定 built-in catalogue。manifest 是不可信描述，永不指定 import 路径/依赖/权限；宿主依据精确 allowlist 注入默认空集、窄范围、可撤销的 opaque capability。依赖必须为无环 DAG；启动/停止使用 epoch、逆序 bounded drain，关键故障 fail closed；事件/state/snapshot 按 schema allowlist，M14A 对话正文不得进入任何持久或观测面；Dashboard 不得成为替代授权路径；测试注入不得被生产配置/环境/manifest 选择。在完成独立 OS 隔离、IPC 权限、签名/升级/撤销、恶意包测试与独立审查并另获批准前，不开放第三方插件、远程 registry 或独立安装。

## Round 2：修订 M15-1 提案复审（2026-11-01）

### 结论

**ACWRC（Accept with required contract clarifications）**。控制器冻结的核心安全/集成边界已在修订后的 plan、proposal 与 Proposed ADR 0009 中明确落实；没有看到对既有 owner 权限、M14A 无正文边界或 Dashboard 授权路径的放宽。为避免把尚未定值的生命周期与比较语义带入实现，M15-1a 实施授权前还必须冻结三项细节：manifest exact-match 的 canonical comparison、仅供测试的状态读取方式、callback deadline 超时后的精确状态迁移/有界 failure snapshot 字段。当前 ACWRC 不授权实现；完成下列澄清后可基于方案另行作接受判断/控制器授权。

### 复审材料与范围

核对 `docs/project/M15_MODULAR_HOST_PLAN.md`、`docs/handoffs/m15-modular-host-proposal.md`、`docs/adr/0009-modular-host-and-built-in-module-registry.md`，并回看本 handoff Round 1、`m15-runtime-persistence-boundary-audit.md` 与 `m15-dashboard-conversation-module-audit.md`。本轮只追加本文档；未改 plan、ADR、实现、测试、接口或公共 schema。

### 控制器冻结项核验

| 冻结项 | 结果 | 依据与边界 |
|---|---|---|
| M15-1 唯一固定模块为 `conversation` | **已落实** | plan §1–4/§12、proposal §2/§7、ADR 0009：唯一 optional spec、`dependency_ids=()`；不把 autonomy/scheduler/supervisor/reflection 登记为 module。 |
| `BuiltinModuleSpec` 为装载与授权权威 | **已落实** | spec 独占 factory object reference、DAG edges、criticality、service/capability grants、config source、lifecycle policy；registry 是固定源码 catalogue，无 mutation/register API。 |
| manifest 仅描述且 exact-match | **原则已落实；比较细节待冻结** | Manifest 不得指定 factory/依赖/grant/config/import/运行状态，差异/未知字段/schema 错误 fail closed；proposal §待决问题仍保留 canonical serialization/equality 规则与 tamper test 做法，故 1a 前需定“逐字段 exact equality”或一个无歧义 canonical encoding，并固定规范化拒绝规则，不能依赖松散 dict equality/隐式 Unicode normalization。 |
| 无动态 import/install/remote registry | **已落实** | plan §4、proposal §22、ADR §禁止项：无路径/import string、entry-point/目录扫描、第三方安装、remote registry、下载/热更/热加载、自注册、用户/env/DB/HTTP/model 选择。 |
| 无 event bus | **已落实** | proposal 冻结项删除并延期；plan §7 明确没有 publisher/subscriber/queue/delivery contract。 |
| 无 Dashboard API、snapshot 或 CLI control | **已落实** | plan §8/§12：1a 不接 Dashboard/CLI，不增 module list/status/start/stop/invoke route；M15-2 read-only catalog 需另立 CR。既有 conversation routes 由 Dashboard composition owner 继续持有。 |
| 无 persistence/state/event/schema/env config | **已落实** | plan §5/§7/§9、ADR §无持久化：host 状态/generation 仅 RAM，1a 不触 SQLite/store/env/config，不改 CLI/DB schema/event/key semantics。 |
| capability strings 零授权 | **已落实** | plan §6：字符串声明、manifest、module ID、health/capability snapshot 与用户选择都不授予权限；grant 仅由 host spec 绑定，并仅用窄 typed service reference；既有 service 自己仍做 authz/lifecycle/confirmation/budget。 |
| M15-1a 不接生产入口 | **已落实** | plan §2/§10–11 与 proposal §授权 ceiling：只新增私有 `module_host.py`、`test_module_host.py`、handoff；只在 test harness 构造，不接 CLI/Dashboard/conversation route/service lifecycle，不触 SQLite/env。1a 通过后才可单独申请 1b。 |
| 测试注入不可由生产选择 | **原则已落实；可观察口待收敛** | proposal/plan 禁止生产 env/CLI/config/manifest/HTTP 选 factory，fixture 不进 production loader；但 plan §14 与 proposal 待决项仍写“1a test-only status accessor 边界”。需将 accessor 限为私有测试接口或测试端注入的 observer，确保 package/CLI/Dashboard 未暴露、production code 不读取 test selector。 |
| bounded lifecycle/failure snapshot | **状态/失败语义原则已落实；timeout 收敛待冻结** | 固定生命周期 enum、host-only generation/status、optional conversation start/health failure→module `FAILED` + host `DEGRADED`、撤 binding、bounded idempotent stop、异常转固定错误码、stop 逆序/bounded/idempotent、超时不得伪称 clean stop 均已写明；无持久/日志/UI snapshot。仍需冻结 start/health/stop budgets（30s/1s/5s 目前是建议值）和 timeout 的具体 terminal status、残余回调如何被 generation 隔离、有限 failure snapshot 的精确字段/长度/枚举以及是否仅 test observer 可见。 |

### M15-1a 实施前必须补齐的最小契约

1. **Manifest 比较：** pin canonical schema/version；采用字段级严格比较或规范化字节比较，禁止未知 key、重复描述、非 canonical ASCII ID/version、隐式 Unicode/大小写折叠；任何误差在第一条 module callback 前 fail closed。
2. **测试状态观察：** 选定只有 test harness 可持有的 observer/snapshot 接口；固定字段只包含 module ID、host/module lifecycle enum、generation、fixed error code、是否 binding revoked 与资源/cleanup outcome enum。不得包含任意异常文本、对象 repr、路径、配置、token、正文；生产 CLI/env/HTTP/Dashboard 永不选择或输出该 observer。若不需要 accessor，则明确测试通过 fake callback/记录器断言，不提供 accessor。
3. **Bounded callback 与 timeout：** 冻结 start/health/stop 的单调 deadline 值、每次 callback 可否执行一次及是否禁止自动 retry、timeout 后 host/module 状态与可调用性、generation revoke 顺序、stop 是否继续尝试以及返回错误码。Python 同进程 callback 不可安全 kill；deadline 到达只能报告未确认/failed/degraded，不能假设工作已终止、释放仍需保护的资源或报告 clean stop。
4. **可选故障快照：** host RAM 内部只保留固定结构、固定 enum、严格数量/长度 cap 的 last failure record；禁止 traceback/cause/module-provided text；不是 event/state/dashboard snapshot，不持久化。若 controller 决定无 failure record，则明确只记录 fixed error code 与 lifecycle state。

### M15-1a 必须覆盖的最小测试矩阵

以下是 1a 最小准入矩阵；通过这些 tests 仍只证明 host core fixtures，不证明 Dashboard wrapper、真实服务或 sandbox：

1. **固定 catalogue 与 zero-side-effect validation：** 唯一 `conversation` optional spec、无依赖、工厂对象来自源代码；重复/未知 spec、manifest 任何字段篡改、未知字段/schema/version、ID 非规范、unknown dependency、duplicate edge、self-edge、cycle、版本不兼容、非法 grant/config binding 全部在任何 start/health/stop callback 前拒绝。
2. **No dynamic loading/production selection：** unknown module ID、路径/import string、entry point、URL/wheel、环境变量、CLI/HTTP 值无法触发 import/register/factory；production source/package inventory 不含动态 loader/fixture；1a 的调用位置只有显式 test harness，既有 `__main__` 和 Dashboard smoke 仍走原构造图。
3. **Capability deny-by-default：** 空 grant 不可访问任何 service；manifest capability string、相同字符串、伪造同名对象、复制字段、过期/revoked generation 不能调用；只允许 spec 明确授予的窄 fake binding，跨 module/scope/op 复用被拒。M15-1a 的 conversation spec 不产生新权限。
4. **Lifecycle 顺序与竞态：** validation 完成后稳定拓扑 start、逆序 stop；重复 start/stop 与 stop-before-start 定义确定；并发 start/start、start/stop、stop/start、callback late return、shutdown generation race 不产生双实例、旧 epoch 覆盖或恢复已撤销 binding。
5. **Failure/rollback：** 在构造、start、health、stop 每个阶段分别注入异常、超时和部分完成；optional module fail→host degraded/revoked binding/有界 cleanup；stop cleanup 失败不假报 stopped；不自动 retry/restart、不调用第二 factory、不关闭/接管 Dashboard-owned service；当前 M15-1a 不 connected production，所以既有 Dashboard/CLI 行为零变化。
6. **Resource/deadline：** fake callback 正常在 deadline 前返回、deadline 边界完成、超过 deadline 后迟到返回/永久阻塞模型；结果不会通过旧 generation 恢复 `RUNNING`、重新发放 binding 或产生二次 stop。测试线程若无法安全 join，应有界结束 harness 本身，且明确不宣称杀死 callback。
7. **State/privacy:** RAM snapshot 仅固定 enum/IDs/error codes/bounded counters，未知字段/过长值/异常文本/traceback/cause/token/path/secret/prompt/response/transcript/session/request IDs 不能进入其表示。Host 构造/生命周期对 SQLite 文件/WAL、events/state/env/config、stdout/stderr/logs 没有写入/读取副作用；M14A 私有数据保持原边界。
8. **Failure snapshot 不对外：** snapshot/accessor 仅能经明确测试依赖访问；不存在 host HTTP route、Dashboard field、CLI command、public module API；伪造 client capability/enabled/status 不改变任何现有授权/控制结果。
9. **Compatibility/regression:** 现有 CLI 参数/输出、Dashboard routes/snapshot、SQLite schema/key/lease/event ordering 保持不变；运行 M15-1a focused 和批准的 M14A/Dashboard/security/lifecycle regressions；M15-1a 无 event bus、无生产 composition wiring。

### 接口、影响与下一步

- 本轮无已批准接口/schema/config/权限变更。M15-1a 要求维持新增私有文件 ceiling；若 manifest/status observer 需要新公共接口或要接现有 production service，应停止并另提 CR。
- 跨模块：01 冻结 manifest/host contract；02 确认不改变生命周期/store owner；Dashboard/conversation owner确认 wrapper 不进入 1a；08 评审 error/status matrix 与测试；00 单独决定是否授权 1a。
- 未运行测试；本轮仅做文档复审。只追加本文档。验证执行 `git diff --check`，并对该未跟踪 handoff 做行尾空白检查；预先存在 workspace changes 未整理。
- 下一步：先按上面三项澄清补齐 proposal/plan，再由 controller 另行确定 M15-1a 授权和文件 ceiling。M15-1b、Dashboard catalog、生产接线仍不由 1a 自动获批；外部插件/远程 registry/独立安装继续禁止。

**Round 2 可保存摘要：** 修订方案已经冻结 fixed one-item `conversation` catalogue、spec 权威、manifest 仅 exact-match 描述、无 dynamic import/install/remote registry/event bus/persistence/Dashboard API、capability strings 零授权、1a 不接生产、测试注入不可由生产选择。Optional failure/degraded、reverse bounded stop、RAM-only lifecycle/failure status 与 M14A 无正文规则均保持。结论 **ACWRC**：canonical manifest comparison、test-only status observer、callback budgets/timeout 后 status 与有限 failure snapshot schema 尚明确留待决定，需在 M15-1a 实施授权前冻结。上述 9 组为最小验收矩阵；本轮只更新本文档，未运行 tests。

## Round 3：M15-1a 契约最终复审（2026-11-01）

### 结论

**ACCEPT — 仅接受 M15-1a 文档契约。** Round 2 的三项条件现已在最新 plan/proposal/ADR 中具体冻结。该结论只覆盖“固定内置 host core、仅 test harness 使用”的 M15-1a 文档设计是否足够明确、可实施和可验收；不授权代码实施，也不接受 M15-1b conversation wrapper、生产/CLI composition、Dashboard 接线、部署、第三方插件、远程 registry 或独立安装。

### Round 2 三项逐条核验

| Round 2 条件 | 结果 | 当前冻结依据 |
|---|---|---|
| canonical manifest comparison | **关闭** | plan §3、proposal closure map、ADR 0009：只接受 exact frozen `ModuleManifest` class；不接收 dict/JSON/file，不接受 subclass/unknown/extra field；ID/display/version/tuple/schema 均有 ASCII/canonical/exact-type 约束。Factory 返回对象须 `type(actual.manifest) is ModuleManifest` 并按字段、类型 exact equality 比较 expected manifest；禁止 normalize/casefold/coerce/反序列化/serialization comparison。所有 static catalogue/spec/DAG/grant 校验发生在任何 factory 之前；实际对象 mismatch 在任何 start/health/stop 前拒绝。比较语义没有留给 serializer 或实现者自行选择。 |
| 无 observer injection，固定 `HostTransitionResult` | **关闭** | plan §5/§12、ADR §Lifecycle：无 observer injection/额外 status accessor/CLI/Dashboard/log/event/DB output。每个显式 `construct/start/health/stop` 操作直接返回 frozen `HostTransitionResult`，字段严格为 module ID、host/module enum、nonnegative generation、callback enum、fixed error enum、`binding_revoked` 和 cleanup enum；每模块 RAM 只保留一份 last result。Tests 直接检查 operation return。单测可 patch 固定 module-private symbols，不添加 production factory/registry/callback injection API。 |
| callback budgets、timeout terminal states、late return isolation、failure fields | **关闭** | plan §5 transition table/§12、proposal closure map、ADR §Lifecycle 固定 factory/start/health/stop deadline 为 1/5/1/5 秒，使用 monotonic absolute deadline 与 daemon worker；每 generation 每 callback 最多一次、无 retry。Factory/start/health timeout quarantine + revoke + `UNCONFIRMED` 并禁止并发/后续 callback；start/health 同步异常最多一次 stop cleanup；stop 先 revoke。Late return 丢弃，不修改状态/恢复 binding/触发 cleanup；worker exit 本身不改 state。固定了所有 lifecycle/error/cleanup enums 与 `HostTransitionResult` 字段，不允许 exception/cause/repr/path/config/time/token/body/arbitrary counters。Host-level stop 只在全部模块 terminal 且 callback workers 实际退出后才能报 `STOPPED`；cleanup failure/unconfirmed 不是 clean stop。 |

### M15-1a 仍冻结的边界与最小测试矩阵

契约仍限定：唯一 optional `conversation` spec、无 module dependencies，1a grants/service bindings/config source 为空；`BuiltinModuleSpec` 决定 factory/DAG/criticality/grants/config/lifecycle，manifest 仅描述。没有 dynamic import/install/remote registry、event bus、persistence/env/config、Dashboard snapshot/API 或 production entrypoint。M14A 对话正文仍遵守 RAM-only/no logs/events/state/snapshot rule。1b 的真实 service reference/revoke/health/construction behavior 完全 deferred。

实施验收至少需要以下矩阵：

1. **Catalogue/manifest preflight：** 合法唯一 spec 可验证；unknown/duplicate spec、manifest field/value/type/schema/subclass/tuple mismatch、grant/config/source mismatch、unknown/duplicate/self dependency edge、cycle/version incompatibility 在任何 factory/callback 前 fail closed，spy 计数为零；actual factory object's manifest mismatch 后也不得执行 lifecycle callback。
2. **固定结果与无泄漏：** 每个显式合法/非法 operation 核对精确 `HostTransitionResult` class/字段/enum/generation/error/cleanup；last result 每 module 一份 RAM；未知字段、异常文本/cause/repr、路径、config、token、prompt/response/body 不进入结果或任何 output；确认没有 observer/status accessor/CLI/Dashboard/log/event/DB surface。
3. **生命周期 transition table：** 表驱动覆盖 factory success/error/timeout/manifest mismatch；start success/error 后 cleanup success/error/timeout/start timeout；health healthy/nonhealthy/error/timeout；stop success/error/timeout；invalid/repeated/concurrent/terminal state operations 均返回 `callback=NONE, INVALID_TRANSITION, NOT_ATTEMPTED` 且不再调用 callback。
4. **Timeout/late callback：** 用屏障覆盖每类 callback deadline 前完成、恰在 timeout 附近完成、timeout 后迟到返回和永久阻塞；timeout 立即 quarantine/revoke、结果为 UNCONFIRMED；late return 不更新 state、不重绑、不清除 quarantine、不触发 retry/cleanup/第二 callback。永久阻塞不能使 host 谎报 stopped/clean。
5. **Failure/cleanup/aggregate stop：** start/health exception 仅一次 bounded stop cleanup，核对所有 cleanup outcome 与错误 enum；stop 先撤 binding；按 reverse DAG/最多一次 callback 清理；host 只有在所有 workers 退出后进入 STOPPED；FAILED/UNCONFIRMED 不可伪装 clean。重复 host-level stop 可检查实际 worker exit 但不可再次调用 module callback。
6. **无生产接线、无副作用与回归：** M15-1a 仅测试中实例化；不触及 CLI、Dashboard、LocalConversationService、SQLite/WAL/event/state/schema、env/config/network/UI/process；固定 production composition 与现有 CLI/Dashboard/M14A/lifecycle/security regressions 保持原样；检查 release/package 不包含测试 fixture 或动态 loader。

**M15-1a 文件 ceiling：** 仅新增 `autonomous_ai/module_host.py`、`tests/test_module_host.py`、`docs/handoffs/m15-modular-host-implementation.md`。超出任何一个路径、需要 production entrypoint、公共接口/配置/数据库/API 改动，均须暂停并另提 CR/授权。M15-1b 后续 wrapper、Dashboard/CLI composition seam 和 M15-2 read-only catalog 各自需要独立复审与授权。

### 修改记录、验证与后续

- 本轮仅追加 `docs/handoffs/m15-modular-host-security-audit.md`；保留 Round 1/2 与历史结论。Round 2 ACWRC 作为历史保留，本 ACCEPT 是当前对 M15-1a 文档契约的最终判断。
- 无接口/schema/config/权限变化；没有接受任何生产行为或新增 capability。
- 未运行测试：本轮是文档契约审查，M15 host 尚无实现。本轮执行 `git diff --check`，另对本未跟踪 handoff 检查尾随空白；工作区其余预存改动未整理。
- 下一步：控制器可另行决定是否授权 M15-1a implementation，严格限上述 file ceiling，并按六组最小矩阵验收。M15-1a implementation review 通过后才能另外申请 1b；该 ACCEPT 不替代 1b 或生产接线审查。

**Round 3 可保存摘要：** **ACCEPT，仅限 M15-1a 文档契约。** Exact manifest 规则已锁定为 exact frozen class + field/type equality，无 dict/JSON/file、无 normalization；无 observer injection，显式 operation 只返回固定字段 `HostTransitionResult`；factory/start/health/stop budgets 为 1/5/1/5 秒，timeout/quarantine/revoke、late-return 隔离、cleanup 与 aggregate terminal states 均有固定表和 enum。测试注入只通过 unittest patch module-private symbols。建议 1a file ceiling 是 `module_host.py`、`test_module_host.py`、implementation handoff 三项。不含实现授权、1b、生产/Dashboard 接线、部署或任何插件/远程安装。本轮只追加本文档、未运行测试，`git diff --check` 通过。
