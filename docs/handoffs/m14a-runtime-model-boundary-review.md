# M14A-1 运行时与持久化接口评审

## 目标与范围

为 M14A-1 本地对话流提供一次只读运行时、模型串行化、生命周期和传输边界评审。本评审不实现代码，不修改 plan/proposal、公共 Model 契约、数据库 schema、事件语义或测试。

## 修改文件

- `docs/handoffs/m14a-runtime-model-boundary-review.md` — 本评审 handoff。

## 建议结论

**ACWRC（Accept with required contract changes；接口方向可接受，契约收敛后再授权实现）。** 单 Dashboard 进程内 RAM 会话、无正文持久化和私有 adapter 方向可行。现有 `SerializedModel` 不适用于这个数据流；单纯进程内门闩也不能裁决另一个进程中的 lifecycle pause/stop。必须先把生命周期线性化点、跨进程部署约束和本地 transport 契约写成可验证条款，再由 Module 08 复审。此建议不授权实现。

## 源码与既有审查事实

- `AGENTS.md` 要求只改获授权路径、依据当前工作树事实、完成文档后运行 `git diff --check`，并在 handoff 中列出范围、接口影响、验证、风险、跨模块影响和下一步。
- `docs/project/M14A_LOCAL_CONVERSATION_PLAN.md` 与 `docs/handoffs/m14a-local-conversation-proposal.md` 规定单进程 RAM 会话、纯文本、无对话正文/prompt/response 持久化、无云端/记忆/工具/目标/桌面调用，且明确 `Model` 没有物理取消能力。
- `docs/handoffs/m14a-local-conversation-security-review.md` 的 Round 1 结论为 **ACCEPT WITH REQUIRED CHANGES**。其中要求生命周期 admission/commit 原子化、非合作 adapter 超时后继续占有门闩、禁代理/拒重定向/验证 peer，并保持 session/HTTP 资源有界。该历史结论不被本文件覆盖。
- `contracts.Model.generate(ModelRequest) -> ModelResponse` 是同步调用，无 cancel token/句柄；修改该公共契约超出 M14A-1 边界。
- `SerializedModel.generate` 在 `models.py` 中以 SQLite `state` lease 和 `model.lease_acquired` / `model.lease_released` 事件跨进程串行化。lease 含随机 `owner`、`request_id`、取得/释放时间、过期时间；到期值按 `request.timeout_seconds + 30s` 设置，调用期间没有续租。底层调用若超过该窗口仍在执行，其他进程可把已过期 lease 视为可接管；原持有者的 finally 只在 owner 仍匹配时释放。其事件和状态不会复制 prompt 正文，但会留下可持久关联的请求/所有者元数据。`OpenAICompatibleModel` 使用 `urllib.request.urlopen` 通用 URL，没有此切片所需的固定 loopback、无代理、拒绝重定向或实际 peer 校验。
- `SQLiteStore.update_state` / `update_states_with_idempotent_event` 通过 SQLite 事务提交持久状态；autonomy 的 `PersistentAutonomyService` 维护 `autonomy:control`、`autonomy:run`、`autonomy:lease`。Dashboard 的 `request_autonomy_control_checked` 对 pause/resume/stop 做带版本前置条件的事务更新；CLI 生命周期控制也会写同一控制状态。Dashboard HTTP 使用 `ThreadingHTTPServer`，多个 handler 并发；现有 `log_message` 会格式化请求行，不可用于包含对话正文或令牌的查询串请求。
- Dashboard 与 `autonomy-run` 可由不同进程运行。autonomy worker 对 pause/stop 的传播是轮询式；单进程内锁本身看不到 CLI 对同一 SQLite 生命周期控制的更新。
- `tests/test_models.py` 有 lease 正常释放和已有 lease 时等待超时的 fixture；没有验证底层 generate 超过 lease 到期后的并发接管。`tests/test_autonomy.py` 覆盖持久控制/lease 和控制事务，`tests/test_dashboard.py` 覆盖现有 Dashboard lifecycle API；这些都不是 M14A gate 或模型传输的实现证据。

## 1. 模型串行化建议：不复用 `SerializedModel`

首版使用新 `LocalConversationService` 内一个专用、非重入 `threading.Lock`/等价 gate，禁止模型生成排队；gate owner 同时管理单一 RAM session 和正在执行的调用。明确部署契约：同一对话服务只允许一个 Dashboard 进程实例；其他 Dashboard 进程不得连接同一批准模型并承担会话流量。可在启动时使用 OS 单实例机制拒绝第二个 Dashboard，但这只约束 M14A Dashboard 实例，不能取代 lifecycle 状态校验。

选择此方案的原因：复用 `SerializedModel` 会新增与对话 request ID 可关联的持久状态和事件；lease 没有调用期间续租，不能证明长生成仍独占；这与本切片的 RAM-only 对话范围不匹配。即便调用 timeout 配为 45 秒，标准库 socket timeout 通常是空闲读超时，不等同于全请求墙钟硬截止，因此固定 `timeout + 30s` 也不能被视为底层调用一定退出的证明。首版接受单实例本地部署限制，不声称跨进程模型锁或 crash takeover。

可验证契约：并发第二个请求返回 `session_busy`，绝不排队；两个 Dashboard 实例竞争时只有一个能启动；M14A 运行中不新增 `model.lease_*` 状态/事件，也不持久化 turn/request ID；在单实例限制之外不作跨进程安全保证。

## 2. Lifecycle 权威与 admission/commit 线性化

权威状态 owner 建议明确为现有 `PersistentAutonomyService` 的持久生命周期：`autonomy:control`、`autonomy:run`、`autonomy:lease` 及各状态行的版本。DashboardService 只是控制命令的入口/投影；新的 `LocalConversationService` 不复制权威或提供另一套可独立 resume 的生命周期。只有控制为 `run`、run 属于当前活跃 owner/run、run 状态允许运行且 lease 未过期时才准入；数据库不可读、状态缺失/矛盾、owner/lease 不匹配、控制/状态版本变化均 fail closed。

推荐的最小私有协议如下，需在 plan/提案中写明并经 08 确认：

1. Gate 的非重入锁先保证每个 Dashboard 进程最多一个模型调用。生成 admission 时，在同一个 SQLite `BEGIN IMMEDIATE` 生命周期事务内读取并验证 control/run/lease，捕获 control 行版本作为 lifecycle intent epoch、run identity/status 和 lease owner/run identity，然后释放短事务并进入 adapter。不可捕获并在之后逐字比较所有 lifecycle 行版本：`PersistentAutonomyService` 会定期更新 run/lease heartbeat，正常续租不应令每个长生成都失效。事务只读 lifecycle 行，不写状态、不追加 event；它通过 SQLite 写者序列化点与现有 pause/stop 更新互斥。新生成不能在控制状态已暂停/停止或 lease 失效后获得 permit。
2. pause/stop 的既有 lifecycle 写入提交是其权威线性化点。Dashboard handler 在本地尽早通知 gate 设置 cancel Event；CLI/其他进程无需知道该内存 Event。服务还应以有界间隔观察 control 版本以尽快逻辑取消。通知只用于及时停止/丢弃，不作为安全裁决。
3. 模型返回后，在 transcript、成功 receipt 和 HTTP 正文可见前，重新取得同类短 SQLite 生命周期事务并验证 control intent epoch 仍匹配、run identity/status 仍允许运行、lease owner/run identity 仍匹配且 lease 当前未过期。heartbeat 只延长同一 owner 的 lease，不能使 permit 失效；control version 的变化（包括 pause 后又 resume）则必定使旧 permit 失效。其他状态变化或读取不确定时，丢弃模型输出并禁止成功 transcript/receipt。进入该事务/gate 后先暂存 RAM transcript，再尝试一次有界非流式 HTTP body write；成功才留下 transcript/成功 receipt 并释放事务/gate。写调用失败时撤回暂存的 RAM turn/receipt、关闭连接；所有 transcript GET 都必须经过同一 gate，不能观察到暂存状态。这样 pause/stop 写入只能在这段 response commit 之后线性化。事务不能执行任何对话数据写入。响应体保持小且有界；连接/写入限制需进入实现契约。
4. cancel、pause、stop、TTL/reset 对活动 permit 设置 cancel Event 并增加本地 permit generation；任何已经失效的 generation 都不能提交。stop/expiry 清空会话 RAM；pause 保留有界 history 但不允许 generation。恢复只由生命周期权威的有效 `run` 状态触发。数据库锁/读失败、无效事务、control intent epoch 变化、身份/status 检查失败、未知状态一律 suppress，不返回任何 assistant body。

事务边界的实现可留在新私有服务中，复用现有 SQLite 行与标准事务机制，不改 `SQLiteStore` 公共 API、schema 或 lifecycle event 格式。若实现无法把响应提交纳入一致的短临界区，或连接写出可能无限阻塞，则不得声称 pause/stop 与 HTTP 正文交付线性化；应停在提案/CR，而不能退回“模型返回后再普通读取一次状态”的竞态方案。

建议验收时在 admission、调用中、模型返回后、transcript/receipt commit 前、HTTP body write 时分别注入 pause/stop；校验 permit intent epoch 失效后没有成功记录/正文，反向顺序则 pause/stop 必须等已提交的短 response 临界区退出后才线性化。加入 CLI 另一进程控制同库的竞态测试，证明 SQLite 事务排序与 control epoch 是共同仲裁点；同时证明 run/lease heartbeat 正常续租不会令仍有效的生成错误取消。

## 3. 同步非合作 adapter 超时

`Future.cancel()`、等待者 timeout 和 `threading.Event` 都不能终止已阻塞的同步 Python 调用。执行模型调用的 worker 必须持有非重入 gate，gate 只能在 adapter 调用真实返回/抛错且 worker 的 finally 确认退出后释放。HTTP handler 到达 45 秒 deadline 时只设置逻辑取消、丢弃响应并把服务状态置为 `unavailable`；只要 worker 线程仍活着，所有后续生成都返回固定 unavailable/busy 错误。不要让 handler 的 timeout 分支或 executor 的等待超时清除 active 标记。

adapter 返回后 worker 检查 cancel Event、本地 permit generation 和生命周期事务版本；若任何一项失效，丢弃结果，不写 transcript/成功 receipt。worker 的真实退出回调才清除 active owner；只有在 lifecycle 当前仍有效且状态不是 stopped/paused 时服务才恢复 ready。永久卡死则该进程保持 unavailable 到进程退出。验收应使用忽略取消且阻塞的 fake adapter，超时后第二次调用不得进入 adapter，真实释放屏障后才可重新准入。

## 4. 持久化与公共契约

对话服务无需任何 SQLite row/event 写入。会话、prompt、用户/模型文本、request digest/receipt、计数器与状态只留在有限 RAM 中；不要借用 `SerializedModel` lease，不追加通用事件或 monitoring 字段。读取现有 lifecycle 状态用于 fail-closed admission/revalidation 不等于持久化对话数据；不得把对话 ID、文本、digest、adapter 错误或模型响应写入任何 store/event/log。

`contracts.Model`、`ModelRequest`、`ModelResponse`、`SQLiteStore` 及其 schema/event contract 可以保持完全不变。私有 `ApprovedLocalConversationAdapter` 可由新的 `autonomous_ai/local_conversation.py` 定义。如果现有 `__main__` 无法将获批的专用 adapter 注入 Dashboard 而不把通用 `Settings.model_url` 视作本地批准，也不修改公共 Model/settings 语义；应停止并另提 CR。现有 autonomy lifecycle control 仍按其已有语义写 control/event；本切片只读取/以事务序列化它，不产生对话相关写入。

## 5. 本地网络 transport 建议

现有 `urllib.request.urlopen` 不能单凭其默认 opener 证明目标满足安全要求：其默认环境会参与代理配置，且标准 opener 会处理 HTTP redirect；当前实现没有验证已连接 socket 的 peer。不要复用 `OpenAICompatibleModel` 或改变该公共类以满足一个切片。

若依赖标准库，最小私有实现建议用 `http.client.HTTPConnection`/`HTTPSConnection` 直接连接经过 allowlist 批准的字面 `127.0.0.1` 或 `::1`、固定端口和固定路径；不使用 URL opener，不读代理环境变量，不解析 hostname。连接后、发送 prompt 前检查 `conn.sock.getpeername()` 并要求地址等于批准的 loopback 字面地址。HTTPConnection 不会自动跟随 3xx；明确拒绝所有 3xx 和其他非成功状态。限制响应头/响应 body 字节数，分块读 body，并基于绝对单调时钟 deadline 逐次收紧 socket timeout，避免把空闲 timeout 当完整墙钟限制。JSON 解析后要求精确响应形状并立即抽取有界纯文本；异常转为固定内部错误、不保存原异常正文。

标准库 transport 只能证明连接到了本机 loopback 地址，不能证明该端口上的进程身份或该服务不记录 prompt。若威胁模型包含同用户恶意进程，则需要 OS 进程身份校验或带外认证；仅 loopback 不足，本评审不授权增加依赖/认证协议。部署契约须固定批准端口/model ID、明确本地服务日志与崩溃采集的信任责任、禁用云 fallback，并验收 HTTP/SOCKS 环境代理、3xx、公网/hostname 拒绝、错误 peer、伪造 loopback 服务、慢速/超大 body、连接失败和云端零调用。响应体严格有界；没有通过验收前 adapter 状态为 unavailable。

## 可验证契约与后续实现文件边界

后续实现需单独授权，建议沿用 plan 已列 ceiling：

- `autonomous_ai/local_conversation.py`：私有 RAM 会话、非重入 gate、permit/cancel/version 校验、私有批准 adapter 与 loopback transport。
- `autonomous_ai/dashboard.py`：限于新增同源授权 API 路由、lifecycle admission/commit 接缝、固定错误/访问日志及有界响应；不能读取/写入对话以外数据。
- `autonomous_ai/dashboard_static/index.html`、`app.js` 与经确认的实际样式文件：纯文本 UI。Dashboard 当前静态路由同时提供 `/styles.css` 与 `/style.css`，实现前必须核对 HTML 实际引用，只改被引用的一份。
- `autonomous_ai/__main__.py`：仅在必须且无需改变 Settings/Model 公共语义时做显式 adapter 注入，否则提 CR。
- `tests/test_local_conversation.py`、`tests/test_dashboard.py`：获批后增加 gate/transport/lifecycle/leak/race 验收。
- `docs/handoffs/m14a-local-conversation-implementation.md`：实现交接。

不改 `contracts.py`、`models.py`、`store.py`、数据库 schema/migration、事件格式、`docs/project/INTERFACES.md`、autonomy/scheduler/supervisor 公共契约、其它模块或计划文档。若 shared transaction 方案需要改公共 store/lifecycle API、写任何对话数据或事件，先提 CR。还需保留 Round 1 的处理器连接上限、header/body deadline、慢连接、reset 配额、request tombstone 生命周期、TTL 和 query/log 拒绝等验收要求；本次评审不重新豁免这些 blocker。

## 接口变化

本次没有接口、实现或测试变化。建议只新增 module-private 类型/实现；不改公共 Model 或 store/lifecycle interface。跨进程生命周期线性化协议属于 M14A 私有实现契约，但必须确认可用既有 SQLite 事务/状态版本实现，不得假定单进程内存 gate 能代替它。

## 实际验证

- 已读取 `AGENTS.md`、M14A plan/proposal、08 Round 1 security review、`contracts.Model` / `ModelRequest` / `ModelResponse`、`SerializedModel` 和 SQLiteStore 事务/event/lease 实现、autonomy lifecycle 与 CLI、Dashboard HTTP/control 实现，以及 `tests/test_models.py`、`tests/test_autonomy.py`、`tests/test_dashboard.py` 的相关覆盖。
- 本次按只读评审完成源码核对，没有运行测试；只要求文档检查 `git diff --check`。
- 最终验证结果见本任务回复。

## 已知问题与风险

- 事务 hold-through-response-write 必须证明是短且有界的，否则会阻塞控制更新；若无法设置有界连接 write 和精确提交点，此方案需重新评审。
- 同一用户的本机恶意进程可伪造 loopback 模型服务，也可能取得 dashboard 页面 token；当前设计只能在排除同用户恶意进程的威胁模型下成立。
- 同步 adapter 永久卡住时无法在同一进程安全释放 gate；进程须保持 unavailable 或退出，不能伪装成超时后可恢复。
- 本次没有实现 M14A，因此这些是接口建议，不是已验证功能或安全声明。

## 跨模块影响与待批准决策

- Module 02：确认复用现有 lifecycle 状态和事务作为只读/互斥边界可行，不改 store 公共 API；确认不复用 `SerializedModel`。
- Dashboard/lifecycle owner：确认 control 行版本作为 intent epoch、run identity/status 与 lease owner/有效期校验，以及 Dashboard 与 CLI 的既有事务共同排序；确认 run/lease heartbeat 不造成误取消、hold-through-write 的时间上限、连接关闭/断开策略和本地 pause 通知。
- Module 08 / controller：接受本 handoff 的 ACWRC 建议、确认同用户进程威胁边界、批准 loopback 服务身份假设与 implementation path ceiling，或要求另提跨模块 CR。
- 02/04 与部署 owner：明确批准的 literal loopback 地址/端口/model ID、本地 endpoint 日志约束及标准库 transport 验收环境。

## 推荐下一步

由 M14A owner 把第 1–5 节确定的决策及余留 Round 1 HTTP/session 资源门槛写入 plan/proposal 的另一个获批文档任务；拿到 Module 02、Dashboard/lifecycle owner 和 Module 08 的明确意见后再申请 M14A 实现。实现授权继续限制在上文列出的文件 ceiling；公共 store/Model/lifecycle 接口变化必须单独 CR。

## 可保存摘要

建议 **ACWRC**。不复用会写 request/owner 关联元数据、且 lease 到期可能早于真实同步调用退出的 `SerializedModel`；首版用一个 Dashboard 进程内 RAM 非重入 gate，并明确禁止第二个 Dashboard 实例。跨进程 pause/stop 权威仍是 `PersistentAutonomyService` 的 control/run/lease 状态；以现有 SQLite 生命周期事务和状态版本在 admission/commit 处共同排序，不写对话行/event，并在模型返回后到有界 HTTP body 提交前再验证 permit。同步调用超时只逻辑取消、保持 unavailable 到 worker 真正退出。对本地传输使用私有 stdlib http.client 直连批准 loopback 字面地址，禁用代理路径、拒绝 3xx、连接后校验 peer、限制响应与全程 deadline；不能认证本机服务进程，需在威胁模型明确排除同用户恶意进程。公共 `Model` 和 main store/schema 可保持不变；无法在私有边界达成这些契约时另立 CR，不授权当前实现。
