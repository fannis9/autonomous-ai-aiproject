# M14A-1 Dashboard 本地对话流安全审查

## 审查结论

**ACCEPT WITH REQUIRED CHANGES**。当前方案的本地、单会话、无持久化对话正文、无运行时集成方向合理，且把模型传输、生命周期竞态、幂等收据和取消能力列为待决项。但这些待决项决定了真实的安全边界；在实施前必须按本审查收敛并写进契约和验收标准。当前版本不能作为实现授权或安全验收依据。

本审查只覆盖 M14A-1 本地对话流提案及其 Dashboard 接缝；不授权修改实现、接口 schema、模型通用配置或其他模块。

## 覆盖材料与基线

核对了 `AGENTS.md`、`docs/project/M14A_LOCAL_CONVERSATION_PLAN.md`、`docs/handoffs/m14a-local-conversation-proposal.md`、既有 Dashboard 安全/可观测性/生命周期/目标控制审查，以及 Dashboard、模型和契约相关实现与测试。既有审查的接受结论只适用于各自限定的控制接缝，不能视为本地对话流已获批准。

当前实现可作为实施约束的事实：

- Dashboard 使用 `ThreadingHTTPServer`，每个连接可能创建线程；当前处理器没有全局线程/连接上限或请求读取期限。访问日志会格式化请求行，可能包含 query string。
- Dashboard 当前动作 POST 已有 Origin/Host/token 检查和响应安全头；新增 transcript GET 不能假定现有 POST 校验自动覆盖它。页面模板把进程 token 放入 HTML。
- 当前 UI 采用 `textContent`、元素创建和替换节点的方式输出文本；当前代码中未发现 `innerHTML` 或浏览器持久化存储。此模式应成为对话 UI 的强制约束。
- `OpenAICompatibleModel` 通过通用 `urllib` 请求 URL；它没有为 M14A 提供 loopback 地址约束、代理禁用、重定向拒绝或对端身份校验。通用 `Model.generate` 是同步接口，没有物理取消协议。
- `SerializedModel` 会持久化 lease 元数据并写入 acquire/release 事件；它不会在这些事件中写入 prompt 正文，但 lease 到期时间按请求 timeout 加固定余量设定，未显示调用期间续租。
- 生命周期检查与模型调用/响应提交目前没有本地对话专属的原子 admission/commit gate。M14A 必须定义这一边界，不能只依赖“调用前检查一次”。

## 必须修改的契约

### 1. 定义浏览器授权与威胁模型

- 明确本服务是同一用户本机浏览器的便利边界，不提供操作系统用户认证，也不能抵御同一用户权限下恶意本地进程。当前 token 注入 HTML 可被能读取页面内容的本地进程取得；若产品威胁模型要求抵御此类进程，单靠 loopback、Host、Origin 和页面 token 不够，必须改用有进程/用户身份保障的本地通道或 OS 访问控制。
- transcript GET 必须进行授权；不得因 GET 是“只读”而公开对话正文。精确定义允许的 Host/端口、token 比对、query 拒绝、异常 Origin 处理和跨源请求处理，并禁止 CORS 放行及跨源 OPTIONS。
- 浏览器同源 GET 通常不会发送 `Origin`。Fetch Standard 说明 Origin 的发送取决于请求模式/方法；因此要求所有 GET 都必须带允许的 Origin，会使预期的同源 transcript 读取失败。契约应规定：若 Origin 存在则必须精确匹配允许来源；缺失 Origin 时只允许精确 Host、有效 token、禁止跨源 CORS 的受控同源读取，并用目标浏览器验收验证。参考：[Fetch Standard](https://fetch.spec.whatwg.org/)。
- 本地 token 明确是 CSRF/来源边界的一部分，不是用户身份认证。所有敏感 API（包括状态/对话读取）都需逐路由定义授权要求；不得把未保护的 `/api/snapshot` 模式扩展到对话正文。

### 2. 把生命周期许可、取消和响应提交串成原子边界

- 指定唯一权威生命周期来源及其 owner。开始生成前必须在同一同步边界下确认允许状态并取得 generation permit；pause/stop 必须关闭新 admission、通知正在运行的生成取消，并使后续响应提交失效。未知、过期或无法读取状态时 fail closed。
- 模型返回后、写 transcript/receipt 和返回 HTTP 响应前，须在同一边界复核许可仍有效。定义暂停/停止与“模型刚返回”竞争时哪个事件线性化优先；禁止已 pause/stop 的生成结果进入 transcript 或客户端响应。
- 明确 cancel 的幂等性、状态迁移、等待期限和超时后的服务状态。客户端断连、会话过期、reset、pause、stop 都应明确是否触发取消，以及响应正文是否会被丢弃。
- 验收并发竞态：pause/stop 分别发生在 admission 前、模型调用中、模型返回后、transcript 提交前；断言没有越权新调用、没有迟到输出、状态和 receipt 一致。

### 3. 规定模型 adapter 的强制网络边界

- 只接受配置内明确批准的字面 IPv4 `127.0.0.1` 或 IPv6 `::1` 地址、固定端口/路径和已批准模型标识；拒绝 hostname、DNS 解析地址、公共/私网非 loopback 地址、未识别端点以及云回退。仅检查 URL 字符串不等于验证 socket 对端。
- 禁用环境代理；禁止重定向（包括从 loopback 到其他地址，以及无法验证的 loopback 重定向）；连接后验证实际 peer 是 loopback。对 DNS rebinding/替代地址必须拒绝。若无法用现有客户端证明这些性质，应使用专用 transport，而不是复用通用 `OpenAICompatibleModel` 的默认 opener。
- 说明 loopback 服务本身的身份如何可信。任意本地进程都可能在获批端口提供兼容接口；若不做进程身份或带外认证，威胁模型必须明确排除同用户恶意进程，并禁止将“仅 loopback”描述成端点认证。
- 固定 connect/read/全请求墙钟期限、最大响应字节数和解析深度；失败映射成稳定、无正文的错误码，不把 URL、响应体、异常详情或认证材料传给 UI/日志。
- 验收应覆盖 HTTP/SOCKS 环境代理、重定向、公网目标、hostname/DNS rebinding、伪造 loopback 服务、超大/慢速响应、连接错误与云回退；证明模型服务端也不会保留或记录 prompt/response，或者明确该端服务日志属于信任边界和部署前置条件。

### 4. 收紧取消与并发门闩语义

- 由于 `Model.generate` 当前是同步且不支持物理取消，`threading.Event` 只能表示逻辑取消，不能终止阻塞中的模型调用。硬期限不能只让等待方停止等待后就释放门闩。
- 门闩必须保持到底层调用确实退出或 transport 已被物理终止/隔离；期限到达但调用仍活跃时，不得启动第二个生成。可以将服务置为 unavailable，直到调用退出。若使用可杀进程 transport，应证明杀死/隔离成功后才释放许可。
- 说明“45 秒期限”是完整请求墙钟上限，且覆盖连接、读、解析和取消；仅使用 socket inactivity timeout 不足以证明全程墙钟上限。
- 验收使用不响应取消的假 adapter：超时后尝试第二个请求，确认第二次不会进入模型；adapter 退出后才恢复。还要验证取消后不追加历史、不保留成功 receipt、不产生迟到客户端正文。

### 5. 收敛 session、receipt、reset 和资源上限

- 选择明确且有限的会话总生成次数/寿命，使 transcript 窗口和 request-id tombstone 保留策略一致。当前“receipt 最多 12 个”与“transcript 最近 12 对”不足以定义长期会话中的旧 ID 行为：若旧 ID 被丢弃，重试可变成新生成。明确同 ID/同 digest、同 ID/异 digest、pending 重试、已完成重试、transcript 淘汰后、reset 后、过期后和重启后的每种结果码与副作用。
- Reset 不应清空可被反复利用的 rolling generation 限流窗口。限流预算应覆盖 reset，或者 reset 自身有独立严格预算；如需新配额，使用不可由客户端廉价循环重置的服务级窗口。写明会话最多生成数，避免 `EXHAUSTED` 没有可验证阈值。
- 设定处理器/连接并发上限、header/body 读取 deadline、最大 header 数/长度、拒绝慢速发送者，并限制响应大小。现有 ThreadingHTTPServer 会按连接创建线程，单请求正文限制和单生成门闩不能防止连接耗尽。
- 明确 idle TTL 从何时刷新（不要由轮询 GET 延长），到期时如何取消生成及清除状态；明确定义启动后重启时 token/session 轮换和旧 ID 失效。给每个限制提供边界值及超限响应。
- 验收：慢 header/body 连接洪泛、并发连接洪泛、reset 限流绕过、重复旧 request ID、transcript 淘汰后重试、过期时生成中、会话重启及 token/session 轮换。

### 6. 审核所有正文与标识泄漏面

- 现有 Dashboard `log_message` 会记录请求行；即使 handler 不读取 query，调用方仍可能把正文、token 或 ID 放进 query 并落入 stderr。对新 API 拒绝 query，且使用不含 path/query/body/token/request-id 的固定访问日志，或关闭该路由访问日志。不得依赖客户端“不这样做”。
- 模型端可能自行记录 prompt/response。必须把服务端日志/调试模式/崩溃报告的禁正文策略列为部署契约，或明确列为该数据流的外部持久化风险；不能仅承诺应用自己的日志不记正文。
- 对话正文只在定义的进程内存窗口存在；不要声称安全擦除。Python 字符串、崩溃转储、系统分页文件可能形成额外持久副本，应说明其在威胁模型中的处理。数据库、事件、遥测、状态快照、错误响应、异常 traceback、临时文件和浏览器缓存都不得包含正文或 prompt。
- 保持纯文本渲染：只用 `textContent`/文本节点，不用 `innerHTML`、Markdown 渲染、链接预览或自动 URL 化。测试用户输入和模型输出中的 script、HTML、属性载荷、Markdown 链接及 `javascript:`/`data:` 内容均作为惰性文本显示；响应含 `Cache-Control: no-store` 等现有安全头。
- 明确 `SerializedModel` lease/event 的 request ID、owner、模型名和时间仍是可持久关联元数据。不得把它称为“完全无持久痕迹”。若 M14A 使用它，必须由 Module 02/08 明确批准这些元数据，并证明 lease 在底层生成存续期间不会过期或被其他进程接管；否则使用专用 in-process gate，并记载跨进程部署约束。

### 7. 保持禁止集成边界可验证

- 对话模块只能调用批准的本地 adapter，不得调用 runtime、认知、memory、experience、relationship assertion、goal、tool、desktop、云模型或其他自动化路径。模型输出永远是显示文本，不得解释为动作/命令。
- 验收用调用 spy/依赖边界证明上述路径零调用；验证只有显式批准的 loopback endpoint 可达且失效时 fail closed。API 路由允许列表必须在服务端实施，不能只依赖 UI 隐藏控件。

## 验收门槛（实现前写入方案）

以下项目至少应纳入 M14A 验收用例，测试实现时再运行；本次文档审查未运行测试：

1. GET/POST 各路由的 Origin 缺失/匹配/不匹配、Host 错误、token 错误、query、OPTIONS/CORS、浏览器同源读取。
2. 网络 transport 的代理、重定向、DNS/peer、伪造本地服务、超时和响应体上限。
3. 生命周期与取消竞态、非合作 adapter 下的门闩持有、reset/TTL/断连行为。
4. 速率限制、reset 绕过、session 总次数、receipt 生命周期、旧 ID replay 和并发/慢连接资源上限。
5. XSS 惰性文本、服务器/模型端日志、错误输出、数据库/event/status/browser storage 无正文检查。
6. 所有被禁止模块的零调用，以及 adapter 不可用时无云回退。

## 变更与验收记录

- 结论：**ACCEPT WITH REQUIRED CHANGES**；所列契约项完成后需按 Module 08 流程复审，届时才可给无阻塞接受结论。
- 本轮允许文件：仅新增本 handoff。没有修改代码、方案、测试或既有审查文件。
- 接口变更：无；本审查提出的契约选择需先经模块 owner 决定，再在获授权的方案修订中落文档。
- 验证：运行 `git diff --check`；未运行测试（本轮为文档审查且明确不运行实现测试）。工作区已有其他文件的换行风格警告与本文件无关。
- 已知限制：本地进程身份、模型服务日志、生命周期权威来源和 SerializedModel lease 元数据的可接受性尚未由方案确定；这些都是接受前置条件。
- 跨模块影响：需要 Module 02 对 SerializedModel lease/event 持久元数据和模型 transport 边界给意见；需要 Dashboard/lifecycle owner 定义原子 admission/cancel/commit 协议；不应改变其他模块的数据契约。
- 待决选择：本机恶意进程是否在威胁模型内；本地模型进程如何认证；同源 GET 缺失 Origin 的允许规则；会话总生成上限与 reset 配额；同步模型调用超时后的服务恢复策略；SerializedModel 是否可用于此数据流。
- 推荐下一步：由 M14A owner 将以上要求写入 `M14A_LOCAL_CONVERSATION_PLAN.md` 和 proposal 的决策项/验收门槛，取得 Module 02、Dashboard/lifecycle owner 对接缝的明确答复，再提交 Module 08 复审。实现仍需单独授权。

## 审计历史

- Round 1（2026-11-01）：本 handoff 首次记录。审查结论 **ACCEPT WITH REQUIRED CHANGES**。后续复审应在此节追加轮次、涉及的文档/实现版本、结论及未关闭 blocker；不要覆盖本轮记录。

## Round 2：修订契约复核（2026-11-01）

### 结论

**ACWRC（Accept with required contract changes）**。Round 1 的大多数边界已有明确、可验收的文本；但限额和路由授权仍有内部矛盾，不能无条件接受当前版本。下列契约修订完成并复核后，Module 08 的 ACCEPT 只表示控制器可另行授权实现，不表示功能已经实现或验收通过。

### 审查材料与范围

逐项复核 `docs/project/M14A_LOCAL_CONVERSATION_PLAN.md`、`docs/handoffs/m14a-local-conversation-proposal.md` 与 `docs/handoffs/m14a-runtime-model-boundary-review.md`，并对照本 handoff Round 1 的 blocker。只更新本 handoff，保留 Round 1 原文；不修改 plan、proposal、代码、测试或公共接口。

### Round 1 blocker 状态

| 项目 | Round 2 结果 | 依据与剩余动作 |
|---|---|---|
| 威胁模型、GET Origin/Host/token | **大体关闭；POST 规则需统一** | plan §1 明确 token 不是身份认证并排除同用户恶意进程；§4 为 transcript/status GET 定义 exact Host、token、Origin 存在时精确匹配、缺失时受控允许、拒 query/OPTIONS/CORS。可是 POST 总规则同样允许缺失 Origin，而 `/turn` 表格又写“推荐强制 exact Origin”，缺失时还需复审。删除“推荐/如果缺失”分支，明确 POST 对目标浏览器的唯一规则；建议对 turn/cancel/reset 强制 exact Origin，并在 §4 总规则和各路由行一致写明。保留同源 GET 无 Origin 的 Host+token 规则及浏览器验收。 |
| Autonomy lifecycle admission/commit/pause-stop 共同线性化 | **契约已覆盖，实现待证明** | plan §6 定义 control/run/lease 唯一权威、`BEGIN IMMEDIATE` admission、control epoch、100ms 观察、commit 复核、与 pause/stop 写事务共同排序、heartbeat 同 owner 延租例外、未知状态 fail closed。response body write 被纳入 <=5s 临界区，transcript GET 不可见暂存值。实现必须证明实际 socket write 是总时限受控且在同一事务/gate 临界区内；不能只靠 inactivity timeout。若无法做到，按 plan 提 CR，不降级为普通复核。 |
| 不复用 `SerializedModel` | **关闭** | plan §2/§10 明确不复用，不写 M14A lease/event/state；单 Dashboard 对话进程约束已写明。这对应 Module 02 建议。 |
| 非合作 adapter gate | **契约已关闭** | plan §6 定义真实调用退出前持续持 gate；45s 到期后 unavailable、不启动第二调用，永久阻塞需重启。实现验收仍需非合作 adapter fixture。 |
| 私有 `http.client` loopback transport | **契约已关闭；实现证明门槛保留** | plan §3 固定 literal loopback、端口/path/model allowlist、发 prompt 前 peer 检查、无代理/DNS/redirect/API key/retry/cloud fallback、全程 45s deadline、头/body/JSON 限额。验收也覆盖 HTTP/SOCKS env、重定向、错误 peer、伪 loopback、慢/大响应。不得把 peer check 说成进程认证。stdlib 头解析和 socket timeout 的实现必须证明能执行 16 KiB/64-header、完整墙钟 deadline；做不到则提 CR 或保持 adapter unavailable。 |
| Session 12 success、失败/取消 tombstone、reset/rate/TTL/旧 ID | **未关闭：确定的数字冲突** | plan §2 说最多 12 个 receipt/tombstone；§3 限额表说“精确 12 个，覆盖全部成功和已取消 ID”；§5 又规定 12 个成功 + 24 个非成功、总计 36。三处互相矛盾。将 §2 和表格统一为总上限 36（12 completed + 24 failed/cancelled/timeout tombstones），或者重新选择一个始终容纳 session 最多 12 次成功及所有失败/取消 ID 的总上限；写明 tombstone 达上限拒绝新 request ID、具体错误码，并保持已占用 ID 在 reset/TTL/restart 前不淘汰。还需统一 §5/§11 验收与 proposal closure map 对“失败/timeout replay”返回码及是否占用 tombstone 的定义。其他政策（12 成功后 EXHAUSTED、6/60s 跨 reset、3 reset/10min 跨 session、GET 不刷新 TTL、旧 session/id 永远 expired）已明确。 |
| 16 handler、slowloris、header/body 与日志 | **契约已覆盖；实现证明门槛保留** | plan §3/§7 给出最多 16 活跃连接、17 立即拒绝、request/header/body deadline 与大小、固定无标识日志且解析失败也不回显原始内容。实现需在创建线程前限流，并用全程 deadline 抵抗逐字节慢发；普通 socket inactivity timeout 不等同于整个 5s 窗口。固定日志/无 query 必须在 HTTP parse 失败路径也成立。 |
| 正文、模型端日志、pagefile/crash dump | **边界已覆盖** | plan §1/§8 明确应用禁止持久面，模型端不记录正文是部署信任前置条件，pagefile/crash dump 不承诺擦除且部署处理。验收应只证明应用可控面；不能以应用日志测试冒充模型服务内部日志的证明。 |
| 纯文本/XSS | **契约已覆盖** | plan §8 指定只用 `textContent`/文本节点，禁 `innerHTML`、Markdown/linkification/storage/cache；§11 有用户与模型输出 XSS fixture 验收。 |
| 禁用模块零调用、无云 fallback | **契约已覆盖** | plan §1/§11 明列 runtime、cognition、goal、tool、memory、experience、relationship、desktop、cloud 的零调用 spy 验收，且输出不进入动作路径；transport 条款禁止云 fallback。 |

### 新发现的容量一致性问题

除 receipt 12/36 冲突外，plan §3 的有效正文上限不能同时满足其 prompt/transcript/HTTP response 上限：

- 用户文本允许 UTF-8 8 KiB；模型输出 4,000 Unicode scalar 值可占最多 16 KiB UTF-8。因此一个问答对最大约 24 KiB，12 对可达约 288 KiB（还未计 JSON 编码开销），但 transcript GET 被限制为 128 KiB。
- 最近 4 对的 prompt 可达约 96 KiB，再加当前用户最多 8 KiB，超过 32 KiB prompt 上限。

修订 plan 时需选择一致策略：增加 GET/prompt 的字节 ceiling，或增加更小的 per-session/per-message aggregate ceiling，并规定超限时拒绝哪个新 turn/如何保持既有 transcript 可读。不要静默截断用户或模型文本。同步更新 status/turn 的错误码、proposal closure map 和验收矩阵，使所有允许的成功 session 都能由受限 GET 完整读取，并使任何送入 adapter 的 prompt 都满足 32 KiB 上限。

### 文件 ceiling 与 CR 判断

从模块边界看，现有 ceiling（新增 `autonomous_ai/local_conversation.py`，限改 Dashboard server/handler 与指定 UI/bootstrap/tests/handoff）足以容纳私有 session、transport、HTTP 接入及测试；当前没有理由先行改变公共 `Model`、`SQLiteStore`、schema/event 或 lifecycle API，因此**本轮不要求立即立 CR**。

但当前 `SQLiteStore` 只暴露单 key state 读取/内部事务，底层 sqlite connection 默认绑定创建线程。M14A 的 HTTP handler 并发线程不能直接跨线程使用 `store._connection`，多个 `get_state` 也不构成跨 control/run/lease 的原子快照。实现需在允许的私有 service 文件内打开/管理一个指向同一持久 DB 的 worker-safe SQLite connection，并用同一 `BEGIN IMMEDIATE` 事务读取所需状态、hold-through-bounded-write；不得写 lifecycle 或 conversation rows/events。对独立 `:memory:` 数据库必须 fail closed 或定义获批的同库方案。若为实现该事务/连接必须改 `store.py`、schema、公共 lifecycle/store interface 或新增 ceiling 之外文件/依赖，先提 CR 并停止越界实现。另需在实现评审证明访问日志、16-slot admission、严格总时限读写和 http.client 头限额可按现有文件 ceiling 完成。

### Round 2 变更记录与后续

- 保留 Round 1 全文及结论；本节只追加 Round 2 记录。
- 本轮修改路径：仅 `docs/handoffs/m14a-local-conversation-security-review.md`。
- 接口变化：无；本轮未改 plan/proposal、代码、测试或 schema。
- 验证：按请求运行 `git diff --check`；未运行实现测试。新文件为既有未跟踪 handoff，Git 默认的 `git diff --check` 不涵盖它，故另对本文件检查行尾空白；验证结果见任务回复。
- 已知 blocker：统一 POST Origin 规则；统一 12/36 receipt 数值与失败/取消/超时 ID 语义；令 prompt/transcript 上限与消息最大值一致。
- 实现阶段条件：持久 SQLite 必须使用同库私有连接作原子状态快照/响应临界区；证明 HTTP adapter 的 deadline/size/连接上限确实是墙钟限制。失败时依上文提 CR。
- 跨模块影响：实现需读取 autonomy control/run/lease，但不改变其 owner/API；Module 02 boundary review 的“不复用 SerializedModel/不改变公共 store 契约”仍有效。
- 决策需批准：控制器须决定上述三组契约修订；若实现要求公共 store/lifecycle 变化，另行批准 CR；实现仍需独立授权。
- 推荐下一步：由 M14A owner 修正 plan 与 proposal 中路由规则、receipt 数值/语义和聚合字节预算，补齐对应验收条款，再提交 Module 08 复审。获得 ACCEPT 后仍须由控制器另行授权实现。

Round 2 可保存摘要：多数 Round 1 安全边界已有明确约束，但 plan 的 12/36 receipts、POST Origin 强制性、prompt/transcript 聚合容量互相不一致，故结论 ACWRC。现有文件 ceiling 看来足够，无需预先改公共接口；SQLite 同库 worker-safe 私有事务连接与总时限 HTTP 实现必须在获授权实现评审中证明，否则提 CR。ACCEPT 只授权控制器考虑另行批准实现，不代表实现已存在或验证通过。

## Round 3：最终契约复审（2026-11-01）

### 结论

**ACWRC（Accept with required contract clarification）**。Round 3 指定的 receipt 上限和 Origin 规则已在 plan/proposal 全文对齐；逐消息原文与 JSON 转义上限也已明确。Transcript GET 的已声明最坏值低于硬上限。不过，32 KiB prompt 必须明确按最终传给 adapter 的 JSON UTF-8 字节计算；turn 成功响应的 20 KiB 上限及 GET envelope 计算也需有固定 schema/string bounds，当前的模型 ID 长度没有明确上限。补齐这些尺寸定义后才可给 ACCEPT。ACCEPT 仅表示契约可交控制器另行授权实现，不表示代码/测试已完成或通过。

### 指定项逐项核对

1. **Receipt/tombstone：已关闭。** 修订后的 plan §2、§3 限额表、§5、§11、closure map 和 proposal 均写明总上限 36 = 最多 12 个成功 ID + 最多 24 个非成功 ID（取消/失败/超时/占位）；第 25 个非成功或第 37 个总 ID 返回 `service_unavailable`，不淘汰/复用既有 ID。pending 占非成功槽，成功后转为成功槽。全篇搜索未发现旧的“最多 12 个总 receipt”说法。
2. **Origin：已关闭。** plan §4 总规则与 route table、§11 验收、proposal closure map 一致：turn/cancel/reset 三个 POST 必须携带 exact allowed Origin，缺失/`null`/重复/不匹配均拒绝；只有 `/api/conversation` 与 `/api/conversation/status` 两个 GET 可在 Origin 缺失时按 exact Host+token+无 query 的受控规则接受；若 Origin 存在仍精确匹配。OPTIONS/CORS 仍拒绝。
3. **消息原文/JSON 转义与响应预算：部分关闭，仍有 blocker。** 每条 user/assistant 消息均同时受 scalar、原文 UTF-8 <=8 KiB、JSON-escaped UTF-8 <=5 KiB 限制；同时约束是可行的，5 KiB escaped 限额会拒绝部分仍符合 8 KiB 原文上限的字符串，方案已把它作为更紧的额外门槛。Turn 入站 JSON body 的 10,240 bytes 可容纳一个 <=5 KiB 转义字符串加固定 UUID/schema 字段。

   - **GET transcript 算式成立（按文档给出的结构假设）：** 24 × 5,120 = 122,880 bytes；结构 24 × 128 = 3,072 bytes；envelope <=1,024 bytes；合计 <=126,976 bytes，小于 256 KiB = 262,144 bytes。实际序列化后再检查 256 KiB 的 fail-closed 规则也已写明。但该推导依赖 transcript response 确实只有这 24 条受限消息和有界固定 envelope；需固定 response schema，并给其中字符串字段（尤其 model ID）明确最大编码长度，确保 1,024-byte envelope 假设可复核。
   - **Slack 数字需更正：** 262,144 - 126,976 = 135,168 bytes = 132 KiB；proposal 声称“余量超过 135 KiB”不准确。应改成准确值或删除余量描述。上限比较本身仍成立。
   - **Prompt 的序列化测量点不够精确：** plan §5 规定最多 4 对历史 + 当前 user，计算 system/role/separator/current 后 UTF-8 <=32 KiB，并从最近完整对倒序加入；每个文本值另有 <=5 KiB JSON-escaped 限额。但 4 对 + 当前 user 最多 9 个消息值，逐值上限相加可达 9 × 5,120 = 46,080 bytes（还未计 JSON keys/roles/separators）。如果 32 KiB 指消息拼接的原文/展示 prompt，实际发往 `http.client` 的 JSON body 仍可能超过 32 KiB。修订条款应规定以确定的 `ensure_ascii=False` 序列化结果计算最终 adapter request UTF-8 body（至少完整 messages/system/roles/分隔符；最好连模型 ID 与固定参数一起计入），加入最近完整问答对时按该实际字节数复算，超过则只丢弃该对和更旧历史，current user 必须完整保留。明确固定 system prompt 和模型 ID 长度上限，以证明当前消息总能放入 32 KiB。
   - **Turn success <=20 KiB 的最坏 envelope 尚无可复核预算：** assistant JSON-escaped 文本最多 5,120 bytes，其他字段显然可保持远低于 15 KiB，但 `approved-id`/`model_id` 没有明示最大字节数，成功 response 的完整 JSON schema 也未纳入 worst-case 算式。明确固定成功响应 schema、model ID 上限（建议 <=128 UTF-8 bytes）及所有数值字段范围，再规定以相同确定 serializer 计算整份 response <=20 KiB，否则 fail closed。Latency 受 45s deadline、turn index 受 12 次成功限制，需将这些边界作为算式假设。

### Round 1 及 Module 02 边界复核

对照当前 plan/proposal 与 Module 02 `m14a-runtime-model-boundary-review.md`，Round 3 改动未破坏既有边界：

- 威胁模型排除同 Windows 用户恶意进程；token 不是身份认证。GET transcript/status 仍受 Host/token 保护。
- `autonomy:control/run/lease` 是唯一生命周期权威；admission、control epoch、返回发布前复核和 pause/stop 与有界 HTTP response write 的共同排序仍明确。实现须证明实际 write 的总时限和临界区边界，失败时按既定条款提 CR。
- 明确不复用 `SerializedModel`，不写 M14A state/event/lease；同步非合作 adapter 未退出前 gate 不释放，超时后 unavailable。
- 私有 stdlib `http.client` 仍限制 literal loopback、proxy/redirect/DNS/API key/cloud fallback、peer、全请求 deadline、header/body/JSON 大小；loopback peer 不冒充进程身份认证。
- 16 handler 上限、慢 header/body 的 5s 读限、固定无标识日志和 query 拒绝保持；实现须在创建线程前限流、执行整体墙钟期限，并覆盖 parse 失败日志路径。
- 正文仍限 RAM；应用日志/事件/文件/traceback/遥测/status/browser cache 不得含正文；模型端无正文日志是部署前置，pagefile/crash dump 不承诺安全擦除。
- UI 仍只用 textContent/文本节点，无 HTML/Markdown/linkification/storage；禁止模块的零调用 spy 和无云 fallback 验收仍在。

### 文件 ceiling 与公共 CR

现有 plan §10 ceiling 仍足以容纳私有对话服务、Dashboard handler/UI、bootstrap 注入、tests 和 handoff；Round 3 的收据与尺寸规则不要求改公共 `Model`、`SQLiteStore`、schema、事件或 lifecycle API。**本轮不需要公共 CR。** 实施仍须按 Round 2 条件在允许的私有服务中使用同一持久数据库的 worker-safe SQLite connection 来建立共同事务快照/响应临界区，不得跨线程直接复用默认 thread-bound `store._connection`；`:memory:` 独立连接须 fail closed 或另行获批。若实现证明要求改公共接口、`store.py`/schema、依赖或 ceiling 外文件，则停止并单独提 CR。

### Round 3 记录

- 保留 Round 1 与 Round 2 全文及历史结论；本节仅追加。
- 本轮只修改 `docs/handoffs/m14a-local-conversation-security-review.md`。
- 当前 verdict：**ACWRC**；待精确化最终 adapter prompt body 32 KiB 的计量方式、GET envelope/schema 假设、turn response worst-case 算式，并更正 135 KiB slack 数字后复审。
- 本轮未更改 plan/proposal/代码/测试或接口；未运行实现测试。
- 按请求运行 `git diff --check`；因 handoff 是未跟踪文件，另对该文件执行 no-index whitespace check 与行尾空白扫描。结果见任务回复。工作区其他既有修改未纳入本轮。
- 已知风险/跨模块影响：上述内容仅是契约尺寸精化；没有新的跨模块依赖。Module 02 的 no-SerializedModel、只读 lifecycle transaction 和 file ceiling 约束仍适用。
- 待决选择：M14A owner 固定 transcript/turn response schema 与 approved model ID 长度；控制器在尺寸条款闭环后决定是否另行授权实现。
- 推荐下一步：只修订 plan/proposal 的 prompt wire-size 计量、GET/turn response worst-case budget 与 132 KiB slack 描述，再由 Module 08 复核。契约 ACCEPT 后仍需独立 controller implementation authorization。

Round 3 可保存摘要：36 = 12 success + 24 non-success、cap 后拒绝且不淘汰，以及“仅两个 GET 可缺失 Origin、所有 POST exact Origin”均已全文对齐。每条消息的 raw/escaped 双限合理，GET 声明的 126,976-byte 最坏值低于 256 KiB；但 slack 实为 132 KiB。Prompt 32 KiB 未明确按最终 JSON adapter payload 计量，response envelope/model ID 长度也欠缺可复核界限，因此结论 ACWRC。现有 file ceiling 足够，不需公共 CR；ACCEPT 仍只代表控制器可另行授权实现，不代表已实现或测试通过。

## Round 4：最终契约复审（2026-11-01）

### 结论

**ACCEPT**。Round 4 指定的 wire-size、prompt 选择器/公开 model ID、GET/turn schema 与 response ceiling 已在修订后的 plan/proposal 中具体化且数值一致；此前 Round 1/2 的安全约束仍成立，既定文件 ceiling 足以实现私有方案，无需公共 CR。此 ACCEPT 只表示 Module 08 认为当前契约可交控制器另行授权实现；它不表示代码已实现、测试已通过或部署已批准。

### Round 4 逐项核对

- **Adapter request JSON：关闭。** plan §5 明确 32 KiB 是私有 adapter 实际发送的完整 HTTP request JSON，经 `ensure_ascii=False` 和 UTF-8 编码后的总长度，包含 system prompt、私有 selector、messages/role/content、max_tokens、固定字段及标点；body 必须序列化并测量 <=32,768 bytes 后才发送。固定 system prompt <=4,096 UTF-8 bytes，selector <=512 UTF-8 bytes，固定其余字段/framing <=2,048 bytes。
- **旧历史选择：关闭。** 先完整保留当前 user，再按最近到最旧顺序加入最多四个完整问答对；每加入一对都重新序列化最终 request JSON。超限只移除最旧完整对并重试，不截断消息；若无历史仍超限，返回 `invalid_request` 且 adapter 调用为零。
- **Selector / public model ID：关闭。** 私有 transport selector 上限 512 UTF-8 bytes，不出现在 UI、HTTP、status、log 或 error。public `model_id` 固定为 `[A-Za-z0-9._-]` ASCII allowlist，最多 64 bytes，供允许的公开字段使用。
- **GET response schema / 上限：关闭。** plan §4 固定 success schema 仅含 `session_id/status/turn_count/remaining_turns/messages`；messages 最多 24 条，text JSON-escaped <=5,120 bytes，每条固定结构 <=128 bytes，envelope <=1,024 bytes。最坏值 `24×5,120 + 24×128 + 1,024 = 126,976 bytes`，低于 256 KiB = 262,144 bytes。实现对实际完整 JSON 序列化 body 再做 <=256 KiB 硬检查，超限 fail closed，不截断/流式输出。
- **Turn success schema / 上限：关闭。** public ID <=64 ASCII bytes，assistant escaped text <=5,120 bytes；固定其余字段、键与 envelope <=2,048 bytes，最坏 `5,120 + 2,048 = 7,168 bytes`，低于 20 KiB。turn index 由最多 12 次成功限制，latency 由 45 秒总请求 deadline 限定；整个序列化 response 仍执行硬上限检查。
- **两类文本预算：关闭。** 用户/助手文本同时受 scalar、原文 UTF-8 <=8 KiB、JSON-escaped UTF-8 <=5 KiB 约束；5 KiB 是更紧的附加条件。Turn 入站 body <=10,240 bytes，固定 schema 字段加一个最多 5 KiB 转义字符串可满足该界限。实现应按同一明确 serializer 计算，而非估算原文字节。

### 既有安全边界复核

当前 plan/proposal 与 Round 1–3 handoff、Module 02 boundary review 一致，未发现本轮修订破坏此前要求：

- receipt/tombstone 总计最多 36（12 成功 + 24 非成功）；第 25 个非成功或第 37 个 ID 起拒绝新 ID，不淘汰、不复用。Session 12 次成功后 exhausted；reset/生成预算跨 reset 规则、TTL 不由 GET 延长、旧 session/ID 失效保持明确。
- 三个 conversation POST 必须 exact Origin；仅 transcript/status 两个 GET 可缺 Origin，且仍校验 exact Host/token/no query；OPTIONS/CORS 拒绝。威胁模型仍排除同一 Windows 用户恶意本机进程，token 不被描述为身份认证。
- Autonomy control/run/lease 仍是唯一 lifecycle authority；admission 与 response commit 共同排序、pause/stop 竞态复核、bounded response write 和失败时 fail closed/提 CR 保持。实现须证明 socket 写入确实受总时限约束。
- 不复用 `SerializedModel`；无 M14A 持久 state/event/lease。同步非合作 adapter 真实退出前保持 gate，deadline 后 unavailable，不重叠启动。
- 私有 `http.client` literal loopback transport 保持 proxy/DNS/redirect/API key/cloud fallback 禁止、peer 校验、总 deadline、header/body/JSON 限额；peer 检查只证明地址，不证明进程身份。模型端日志与 crash collection 仍是部署前置。
- HTTP 仍要求最多 16 活跃连接/handler、慢连接 request/header/body 限额、query 拒绝及无标识固定日志；正文不入应用持久面，pagefile/crash dump 不承诺安全擦除；UI 只用 `textContent`，无 HTML/Markdown/linkification/storage；禁止模块零调用与无云回退验收仍在。

### 实施范围与接口

plan §10 ceiling 中的 `local_conversation.py` 可承担私有模型 request serializer、selector allowlist、消息选择/大小检查、RAM receipts 与 gate；`dashboard.py` 可承担 route/schema/response limits，指定 UI/bootstrap/tests/handoff 文件已列出。无需修改公共 `Model`、Settings、SQLiteStore、schema/event 或 lifecycle API，故**无公共 CR**。生命周期事务仍须通过私有 service 对同一持久数据库建立 worker-safe connection/transaction；不得从 Dashboard handler 线程直接复用默认 thread-bound `store._connection`。若实现后来需要修改 `store.py`、公共接口/schema/依赖或越出文件 ceiling，应停止并另提 CR。

### Round 4 记录

- 保留 Round 1、Round 2、Round 3 全文及结论；本节仅追加。
- 本轮仅更新 `docs/handoffs/m14a-local-conversation-security-review.md`；无接口、代码、方案或测试改动。
- 验证：执行 `git diff --check`，并对该未跟踪 handoff 另做 no-index whitespace check 与行尾空白扫描；未运行实现测试。
- 已知问题：无剩余契约 blocker。仍需在单独获授权的实现任务中证明序列化字节硬限、SQLite 事务/response-write 线性化、transport/HTTP deadline 与全部 acceptance cases；该证明不改变本轮文档审查性质。
- 跨模块影响：读取 autonomy lifecycle 状态；不改生命周期 owner/API 或 Module 02 public model/store 边界。
- 待 controller 决定：是否另行授权实现及部署；本审查不授予该权限。
- 推荐下一步：控制器可基于本 ACCEPT 独立决定是否发出实现授权；若授权，按 plan §10 file ceiling 实施并执行 §11 验收后再做实现/部署审查。

Round 4 可保存摘要：最终 request JSON 的 32 KiB 按真实序列化 UTF-8 总字节计算；旧完整问答对按需移除、当前 user 不截断；私有 selector <=512 bytes、public model ID <=64 ASCII；GET/turn 固定 schema 的最坏值分别为 126,976 和 7,168 bytes，实际序列化后硬检查。36 receipts、POST Origin 规则和此前 lifecycle/transport/cancel/resource/privacy/XSS/禁用集成约束均保持一致。结论 ACCEPT，仅说明控制器可另行授权实现；代码、测试和部署未因此获批或验证。无需公共 CR，仍受既定文件 ceiling 约束。
