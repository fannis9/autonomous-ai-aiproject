# M14A-1：Dashboard 本地对话流契约

状态：Module 08 Round 1–4 与 Module 02 ACWRC 契约历史保留；transport CR 为后续文档修订，待复审/控制器确认。实现审查历史结论 REJECT 仍有效；本文不授权实现。  
目标：尽快提供 Dashboard 本地文本问答，同时不扩大工具、目标或权限。  
切片：用户提交文本 → 一个显式批准的本地模型生成纯文本 → 返回 UI。会话仅在单 Dashboard 进程 RAM 中保存。

## 1. 冻结范围与威胁模型

M14A-1 防护远程/跨源请求、误配置、正文意外持久化和普通并发错误。服务只为同一 Windows 用户本机浏览器的便利控制面，不是身份认证系统。页面内随机 token 是来源/CSRF 边界，不验证 Windows 用户身份。

明确不抵御同一 Windows 用户权限下的恶意本机进程：此类进程可能读取页面/token、访问 loopback 或在批准端口伪造模型服务。loopback peer 检查只验证地址，不认证进程身份。跨设备、多用户或抵御同用户恶意进程需另行设计（例如具备 OS 身份保障的通道），不属于此切片。

对话正文、prompt、模型 response、上下文和 transcript 不进入数据库、events、文件、临时文件、应用日志、访问日志、traceback、遥测、状态/监控或浏览器持久存储/cache。只在有界 RAM 中保留。Python 字符串、GC、副本、OS pagefile、进程崩溃转储无法承诺安全擦除；部署须按上述威胁模型控制系统级转储/页面文件。对话模型服务端日志与 crash collection 是受信部署前置条件：部署必须配置为不保存/记录 prompt、response 和认证数据。应用不能控制或证明第三方/本机模型服务内部的日志行为，不能宣称该端被应用擦除或保证无记录。

不调用、不读取、不写入：tools、goals、cognition、runtime 执行路径、memory、experience、relationship assertions、桌面观察/控制、云模型或自动化调度。模型输出永远是非可信显示文本，不获得权限、不被解释为命令。MaiBot 设计审计作为边界参考，不复制其 GPL 代码/模型结构，不引入插件/网络/云能力。

## 2. 单进程、RAM session 与确定限制

- 每个服务启动生成新随机 `session_id` 和 dashboard token；不恢复历史。只允许一个 Dashboard 对话进程实例服务此安装/模型。第二实例属于禁止部署；本切片不承诺跨进程模型锁。如果实现用 OS 无正文单实例门闩拒绝第二实例，须在实现审查证明，但不得因此扩大本文件授权范围。
- `LocalConversationService` 维护一个 session、一个非重入 RAM gate、活动调用、process-wide 预算、reset 预算、最多 36 个 request receipt/tombstone（最多 12 个成功 + 最多 24 个取消/失败/超时/占位 ID）。不得复用 `SerializedModel`，不得写任何 M14A state/event/lease，不写对话 request ID 或摘要。Gate 不排队，非活动请求立即 `session_busy` 或 `service_unavailable`。
- 一 session 最多 12 次成功生成；每次成功的 turn、对应 transcript 和 receipt/tombstone 保留到 session 结束，不淘汰后复用 ID。达到第 12 次后状态为 `EXHAUSTED`。失败、取消、超时不记成功 turn，但被取消的 request ID 在本 session 剩余期内消耗，不能重用。
- 全进程最多 6 次生成尝试/滚动 60 秒；预算跨 reset 保留，session 过期不清空 process-wide 预算。reset 最多 3 次/滚动 10 分钟，预算也不因 reset 清空。生成预算在 adapter 准入时消耗，避免错误重试绕过上限。
- Session idle TTL 为 30 分钟，只由成功 turn commit 或成功显式 reset 刷新；GET/status 轮询不刷新。到期是服务端定时/请求前检查的线性化事件：禁止新准入、取消活动请求、清除 transcript/receipt，轮换 session ID。旧 session 和所有旧 request ID 永远返回 `session_expired`；不恢复、不自动重放。
- 暂停保留有界 RAM history 到恢复或 TTL；stop、TTL、reset 和进程退出清除历史/receipt。reset 活动时返回 `session_busy`，必须先 cancel 并等底层调用真实退出。

## 3. 私有数据结构与模型 transport

以下皆为提案中的 module-private 类型，不修改现有 `contracts.Model`, `ModelRequest`, `ModelResponse`, `SQLiteStore` 或公共配置语义：

```python
class ConversationStatus(StrEnum):
    READY = "ready"
    GENERATING = "generating"
    CANCELLING = "cancelling"
    PAUSED = "paused"
    STOPPED = "stopped"
    UNAVAILABLE = "unavailable"
    EXHAUSTED = "exhausted"

@dataclass(frozen=True)
class TurnInput:
    session_id: UUID
    request_id: UUID
    text: str

@dataclass(frozen=True)
class Message:
    role: Literal["user", "assistant"]
    text: str

class ApprovedLocalConversationAdapter(Protocol):
    transport_model_selector: str  # 私有；startup allowlist，UTF-8 <= 512 bytes
    public_model_id: str  # UI/status 可见；ASCII [A-Za-z0-9._-]，<= 64 bytes
    def generate(self, messages: tuple[Message, ...], *,
                 cancel: threading.Event,
                 deadline_monotonic: float,
                 max_output_tokens: int) -> str: ...
    def cancel(self, request_id: UUID) -> None: ...  # best effort
```

适配器为专用私有 **direct raw-socket HTTP/1.1** transport。此冻结选择取代早期“必须使用 `http.client`”的实现约束：M14A 实现已采用 raw socket，因其可在标准库 HTTP parser 分配/解析前强制严格的 header/framing/deadline 边界；该选择仍须通过本节与验收矩阵的完整证明。只直连启动时批准的 literal `127.0.0.1`（推荐部署 `127.0.0.1:8080`）或显式批准的 `::1`；固定端口、`POST`、路径 `/v1/chat/completions`、Host、Content-Type、模型 selector 均来自启动 allowlist。禁止 `urllib`、`http.client`、opener、proxy/environment proxy、hostname/DNS、redirect、retry、API key、云配置/fallback、模型自报路由及请求自带 URL/provider/model。不得发送 API key。

Transport 仅支持一条 HTTP/1.1 request/response，request 和 response 均使用 `Connection: close`。请求 framing 固定为 `POST <fixed-path> HTTP/1.1`，固定 literal `Host`，`Content-Type: application/json`，唯一十进制 `Content-Length`，`Connection: close`；除 JSON body 外不接受由用户/模型控制的 header 值，序列化后验证没有 CR/LF/header injection。禁止额外 request header、chunking、pipelining 和 keep-alive。

连接建立后、发送 prompt 前，验证 socket peer 精确等于批准的 literal loopback 地址；不匹配或无法检查就关闭并 fail closed。使用增量 raw byte parser，在扩展/保存任何 status/header 行前先检查上限；不调用通用 HTTP parser。Response 只接受一条 status line，最多 256 bytes，语法严格为 `HTTP/1.1 SP 3DIGIT SP reason`，reason 可空但无控制字符；拒绝 HTTP/1.0、HTTP/2、额外响应、1xx、3xx、非 2xx、101/upgrade。

Header 每行最多 2,048 bytes（含 CRLF），总数最多 64，全部 status+header 行总计最多 16,384 bytes。任一上限先于 buffer 扩展检查。只接受 ASCII token header name 与合法可打印 ASCII/HTAB value；拒绝 obs-fold、裸 LF/CR、NUL/其他控制字符、非法字段名、空行外额外行、重复任意 header、重复或冲突 `Content-Length`。必须且只能有一个 `Content-Length`，值为非空 ASCII 十进制数字（不含符号/空白/逗号列表），解析前先限制位数，值 <=256 KiB。拒绝任何 `Transfer-Encoding`（包括 chunked）、`TE`、`Trailer`、`Upgrade`、TE+CL、无长度、重复长度、非 JSON Content-Type；Content-Type 必须为 `application/json`，可选参数仅允许 `charset=utf-8`。必须有 `Connection: close`。

Body 按唯一 Content-Length exact-read 满指定字节数；截断、超长、多余 body bytes、慢速 body、无 Content-Length 一律拒绝。读满后在剩余 deadline 内确认连接关闭/EOF；若有任何多余字节或对端未按 close 结束则拒绝。Body 上限 <=256 KiB；JSON nesting <=16、最多 4096 nodes；解析后再检查单调 deadline，只抽取一个 <=4,000 scalar 的 assistant 文本字段并丢弃原始 body/object。完整 45 秒单调墙钟 deadline 覆盖 connect、send、status/header parse、body read、JSON decode；每次 socket 操作 timeout 设为剩余 deadline 与阶段上限较小值（connect <=3s，单次 read <=min(5s, 剩余时间)）。超时/错误后在 `finally` 关闭 socket；禁止重试。若 JSON decode 到 deadline 后才返回，结果丢弃，不发布。

批准端口上的伪造本地服务处在明确排除的同用户恶意进程威胁模型内；peer check 不得被描述为端点身份认证。模型端不记录 prompt/response、无调试记录/正文 crash collection 是上线部署前置，不由 HTTP transport 证明。

### M14A-1 数值上限

| 项目 | 固定上限/期限 |
|---|---:|
| 用户文本 | <= 2,000 Unicode scalar 值、原文 UTF-8 <= 8 KiB、JSON 字符串转义后 UTF-8 <= 5 KiB |
| 单次模型输出 | <= 4,000 Unicode scalar 值、原文 UTF-8 <= 8 KiB、JSON 字符串转义后 UTF-8 <= 5 KiB 且 <= 1,024 output tokens；超限整体拒绝，不截断 |
| Final model request JSON body | 从最近最多 4 个完整问答对倒序加入 + 当前 user；按 §5 wire-body 规则序列化后 UTF-8 <= 32 KiB |
| Session | 最多 12 次成功生成；RAM transcript 最多 12 对/24 条消息 |
| request receipt/tombstone | 总上限 36：最多 12 个成功 + 最多 24 个取消/失败/超时/占位 ID；不淘汰、不复用 |
| 生成预算 | 6 次准入尝试/滚动 60 秒，process-wide、跨 reset |
| reset 预算 | 3 次成功 reset/滚动 10 分钟，process-wide、跨 session |
| Adapter 全请求 | 45s 单调墙钟 deadline；不能安全释放 gate 时保持 unavailable |
| idle TTL | 30 分钟；仅成功 turn/reset 刷新 |
| HTTP turn JSON body | <= 10,240 bytes；其他 API POST <= 16,384 bytes |
| HTTP 活跃连接/handler | 最多 16；第 17 个立即拒绝或关闭，不创建无限线程 |
| HTTP 每连接读 deadline | request line + headers 合计 5s；POST body 从 header 结束起 5s |
| 请求行 | <= 2,048 bytes；只允许规定的精确 path，无 query |
| Dashboard Header | <= 32 个、总字节 <= 8,192、单个 <= 2,048；超限关闭 |
| Model response status/header | status <=256 bytes；header <=64 行、总 status+headers <=16 KiB、单行 <=2,048 bytes；逐行检查后才扩展 buffer |
| JSON body response | 对话 GET <= 256 KiB，turn success <= 20 KiB，其他固定 response <= 2 KiB |
| HTTP response write | <= 5s；按有界写调用/套接字 deadline 实现，否则不得承诺线性化 |

超限输入/输出全部拒绝，不静默截断。慢连接/洪泛不得持有模型 gate，也不得无界创建 handler/thread。所有 API 返回 `Cache-Control: no-store`、`X-Content-Type-Options: nosniff` 和现有 CSP/防 frame/referrer 头。

## 4. HTTP 路由与逐路由授权

只在 `127.0.0.1` 监听。路径必须完全匹配下表，不允许 query string。所有 API 拒绝 OPTIONS、CORS preflight、跨源 Origin，不发送 `Access-Control-Allow-*`。每个路由均要求 Host 精确匹配当前配置的 `127.0.0.1:<port>`（或显式配置的 `[::1]:<port>`）及 constant-time 比较有效 `X-Control-Token`。所有 conversation POST（turn/cancel/reset）必须携带 Origin，且 scheme/host/port 与唯一允许的 Dashboard origin 精确相同；Origin 缺失、`null`、重复或不匹配均拒绝。只有 GET conversation/status 可在 Origin 缺失时使用 exact Host + token + no-query 受控同源规则；若 Origin 存在仍须精确匹配。Host 缺失/重复/非法、token 缺失/错误均拒绝。新对话路由 query 非空一律拒绝。此规则按浏览器同源 GET 通常不带 Origin 设计，并需目标浏览器验收。

| Route | Method | 授权 | Query | Body / 内容 |
|---|---|---|---|---|
| `/api/conversation` | GET | exact Host/port + token；Origin 若存在 exact match | 必须为空 | bounded transcript；唯一返回正文的查询端点 |
| `/api/conversation/turn` | POST | exact Host/port + token + 必须存在且 exact match 的 Origin | 必须为空 | exact schema；返回本次回复正文 |
| `/api/conversation/cancel` | POST | exact Host/port + token + 必须存在且 exact match 的 Origin | 必须为空 | session/request UUID；不含正文 |
| `/api/conversation/reset` | POST | exact Host/port + token + 必须存在且 exact match 的 Origin | 必须为空 | session/request UUID；不含正文 |
| `/api/conversation/status` | GET | exact Host/port + token；Origin 若存在 exact match | 必须为空 | 固定 enum/count/time/model ID；无正文/标识 |
| 所有对话路由 | OPTIONS | 拒绝 405，无 CORS | 必须为空 | 无 |

Turn request exact JSON：`{"session_id":"<uuid>","request_id":"<uuid>","text":"..."}`。拒绝未知字段、额外嵌套、重复 JSON key、非 string、无效 UTF-8/UUID/JSON。Turn success schema 精确定义为：`{"ok":true,"result":{"session_id":"<uuid>","request_id":"<uuid>","status":"completed","assistant_text":"<bounded text>","turn_index":1,"model_id":"<public-id>","latency_ms":1234}}`。其中 public `model_id` 是固定 ASCII allowlist `[A-Za-z0-9._-]`、长度 <=64 bytes；私有 transport selector 不进入任何 HTTP/UI/log/status/error。assistant text 经 JSON escaping 后 <=5,120 bytes；其余固定字段、键名、标点和 envelope 的 UTF-8 序列化总长度 <=2,048 bytes，因此 turn success 最大 <=7,168 bytes <20 KiB。实现仍须对完整序列化 response 做硬上限检查，超限不发送正文。正文仅出现在同源 transcript GET 和当次已授权 turn response。

GET success schema 精确定义为：`{"ok":true,"result":{"session_id":"<uuid>","status":"<enum>","turn_count":0,"remaining_turns":12,"messages":[{"role":"user|assistant","text":"<bounded text>"}]}}`。只允许这五个固定键；messages 按顺序最多 24 条，session_id/status/counts 不带额外 metadata。每条 text 经 JSON escaping 后 <=5,120 bytes；每条 role/key/分隔/括号结构总 <=128 bytes；固定 envelope/session/status/counts/数组标点总 <=1,024 bytes。故最大为 `24*5,120 + 24*128 + 1,024 = 126,976 bytes < 262,144 bytes (256 KiB)`。序列化后必须实测整个 GET body <=256 KiB，否则 fail closed，不截断、不流式写出。

Cancel exact request：`{"session_id":"<uuid>","request_id":"<uuid>"}`。返回固定 `cancelling`/`cancelled`/`not_active`。Reset exact request 同形；session 空闲时清除 transcript/receipts，保留 process-wide 预算并轮换 session UUID；活动时 `session_busy`，须先 cancel 且等待调用真实退出。成功 reset 自身受 3/10min 限制。

稳定错误 envelope：`{"ok":false,"error":{"code":"<enum>"}}`，无可自由填写 `message`。码：`invalid_request`, `request_too_large`, `invalid_origin`, `invalid_token`, `session_expired`, `session_busy`, `idempotency_conflict`, `rate_limited`, `reset_rate_limited`, `turn_limit_reached`, `request_cancelled`, `request_timeout`, `model_unavailable`, `service_paused`, `service_stopped`, `service_unavailable`。从不返回异常、路径、URL、prompt、输入、response、模型原始错误或认证字段。

## 5. Session、replay、cancel、reset 与断连

- 新 `request_id` 准入时在 RAM receipt 中记录其 UUID、状态和输入 digest；digest 不持久化、不进 status/log，明文只存在待处理对象或成功 transcript。相同 ID + 相同 digest：pending 返回 `session_busy` 不重复调用；completed 返回同一 bounded response，不重复调用；cancelled 返回 `request_cancelled`。相同 ID + 不同 digest 返回 `idempotency_conflict`。失败/timeout 的 ID 同样 tombstone 到 session 结束，防止客户端重试产生额外模型调用。
- Session receipt/tombstone 总上限精确为 36：最多 12 个成功 ID + 最多 24 个 cancelled/failed/timeout/occupied IDs。达到 24 个非成功 ID 或 36 个总 ID 后，拒绝任何新 request ID 为 `service_unavailable`；绝不淘汰或复用 ID。pending ID 占一个非成功槽；若之后成功，原槽转为成功槽。所有 ID 在 reset/TTL/restart 后由旧 session 整体失效，旧请求返回 `session_expired`。
- Prompt 的 32 KiB 定义为私有 adapter 实际发送的最终 HTTP request JSON body 经 `ensure_ascii=False`、UTF-8 编码后的总字节数。body 包含固定 system prompt、私有 transport model selector、messages/role/content、max_tokens、全部固定字段和值与 JSON 标点。Selector 启动 allowlist 后 UTF-8 <=512 bytes；固定 system prompt UTF-8 <=4,096 bytes；固定字段及 JSON framing 除 system/selector/messages 内容外 <=2,048 bytes。构建完整 body 并实测 <=32,768 bytes 后才可发送。
- 构建 body 时先完整包含当前 user 消息，再从最近问答对向旧历史倒序加入，最多 4 个完整问答对；每加入一对都重新序列化最终 request JSON body。超限时只移除最旧完整问答对并重试，不截断任何消息；当前 user 必须完整保留。若不含历史对的 body 仍超限，返回 `invalid_request`，绝不发送。不能以“messages 文本合计”代替最终 wire-body 字节数。
- JSON message 使用 UTF-8、`ensure_ascii=False`。每条消息原文 UTF-8 <=8 KiB，JSON 字符串经 escaping 后 <=5 KiB；Transcript GET 最坏消息串 24×5,120=122,880 bytes；每条 role/key/标点结构 <=128 bytes，共 3,072；固定 envelope <=1,024；总 <=126,976 bytes <256 KiB (262,144 bytes)。余量为 262,144−126,976=135,168 bytes，即 132 KiB。Turn assistant escaped text <=5,120 bytes，固定其余 schema/envelope <=2,048 bytes，最大 7,168 bytes <20 KiB。所有响应在序列化后仍做硬上限检查。
- 不同 request 在 gate 活动时不排队。单一 active request 的 turn 请求返回 `session_busy`。相同 pending request ID 重试仍 `session_busy`。
- Cancel 对已完成、已取消或不存在活动请求幂等返回固定 `not_active`/`cancelled`；仅匹配 active request 可设置 cancel Event。Cancel 线性化点是服务锁内标记 canceled、消耗该 ID 并递增本地 permit generation。模型即刻返回与 cancel 竞争时，服务锁中先发生的 cancel 阻止 commit；commit 已完成后 cancel 为 `not_active`，已完成 reply 可按原 receipt 重放。
- 客户端断连在有界 HTTP write 检出后视作 cancel：设置 cancel、禁止任何 transcript/receipt 成功发布（若尚未完成共同提交点），丢弃迟到内容。禁止模型结果在断开连接后写入成功 receipt 供重放。断连检查之前已经完成线性化 commit 的情况按已提交结果处理。
- Reset 只在线程锁内无 active call 时线性化；清历史/receipt、换 session ID、刷新 TTL、计入 process reset budget。活动时 busy，不隐式取消；调用方必须 cancel 并等同步调用退出。旧 session/request ID 永远 `session_expired`。
- 到期、stop、shutdown 设置 cancel，清除 RAM；pause 设置 cancel，保留 transcript 到恢复或 TTL。取消的 request ID 在当前 session 内不可重新准入。

## 6. Lifecycle 与跨进程线性化（唯一权威）

唯一 lifecycle authority 为现有 autonomy 持久状态 `autonomy:control`、`autonomy:run`、`autonomy:lease` 及其现有版本/owner 语义。Dashboard 的内存状态不是另一个 lifecycle，也不能独立授权 resume。首版仅当 autonomy lifecycle 当前处于有效 `run` 且对应 run 状态、owner/run identity、lease 均有效时允许聊天；未运行/paused/stopped/缺失/不一致/DB 错误一律拒绝。

Admission 与发布协议必须由专用对话服务通过现有 SQLite 生命周期事务实现，不改 schema、event 或 `SQLiteStore` 公共接口：

1. 非重入 RAM gate 先确保本进程至多一个 adapter call。准入时使用同一 `BEGIN IMMEDIATE` 生命周期事务读取并校验 control/run/lease，取得 control intent epoch（control 行版本）、run identity/status、lease owner/run identity；只读、不写 lifecycle/event。仅有效 run 可获 permit。SQLite 写者序列化事务使此检查与 pause/stop control 写事务有共同排序点。heartbeat 对同一 owner 的 lease 延长不失效 permit；不比较会被心跳正常递增的 lease 版本作为取消条件。
2. 既有 pause/stop control 更新事务提交是权威线性化点。Dashboard 本地可以尽早通知 gate 设置 cancel；其他进程经 SQLite 版本变化被检测。为限制传播延迟，活动生成期间按 <= 100ms bounded interval 读取 control intent epoch；polling 只是尽快取消，最终安全裁决由 SQLite commit validation。未知/DB 失败立即 cancel/fail closed。
3. 模型真实返回后，在 transcript/receipt/HTTP body 可见前重新取得同类短 `BEGIN IMMEDIATE` 事务，核验 control intent epoch 仍匹配、有效 run identity/status、lease owner/run identity 仍匹配且 lease 未过期。heartbeat 只延长相同 owner lease，不误取消。control epoch 改变（含 pause 后又 resume）、身份/status 不符或状态未知，丢弃 response，不记成功 transcript/receipt，不返回正文。
4. 为使 pause/stop 与响应交付有明确顺序，在此复核事务和服务 gate 下暂存 bounded RAM transcript，然后进行有界 <=5s HTTP body write；所有 transcript GET 也经过同一服务 gate，不能读到未提交暂存状态。write 成功才留下 turn/receipt 并完成 commit；write 失败则撤销暂存 turn/receipt、关闭连接。pause/stop 事务只能在此短 response commit 临界区之后线性化。若无法证明 SQLite ordering + bounded write 实现此语义，停止实施并提 CR，不降级成普通“模型返回后读取一次状态”。
5. generation admission、control commit、response commit、cancel/reset/TTL 都定义可测试线性化点。线程级通知不能取代 lifecycle transaction。另一个 CLI/autonomy 进程的 pause/stop 与 Dashboard 的 SQLite 写事务排序；只有该现有 authority 能 resume。

门闩在同步 adapter 真实返回/抛错且 worker finally 确认退出前始终持有。45s deadline 到达、cancel Event、`Future.cancel()`、HTTP handler timeout 都不能终止同步调用或释放 gate。到 deadline 后 turn handler 返回固定 `request_timeout`（或已 cancel 的 `request_cancelled`），service 对新请求保持 `unavailable`，不启动第二次调用。若 worker 后来真实退出，只有重新读取到有效 run 且相同 permit 尚可提交（通常超时/cancel 已失效，故丢弃）后才可恢复 ready。永久阻塞则进程保持 unavailable 到进程重启。绝不伪称物理取消。

## 7. HTTP handler 资源与访问日志

当前 `ThreadingHTTPServer` 的无界 handler 线程和请求行访问日志不能直接承载新 API。实现须在授权文件范围内为 Dashboard 服务建立最多 16 个活跃 handler/连接的硬上限；第 17 个立即以固定拒绝响应或关闭 socket，不能创建无限线程/队列。每连接 request line+headers 5 秒 deadline，body 5 秒 deadline；request line <= 2048 bytes，headers <= 32、总量 <= 8192 bytes、单 header <= 2048 bytes。POST body 上限见表。超时/慢速/超限连接关闭，绝不取得模型 gate。

所有 conversation routes 拒绝 query，访问日志对它们固定关闭或仅写固定常量 `conversation request`；绝不调用会格式化请求行的默认 `log_message`，也不输出 path/query/body/token/session_id/request_id/Origin/异常。日志过滤必须在 HTTP parse 前可生效；请求头解析失败也不得记录原始字节。拒绝 `OPTIONS`/CORS。客户端断连由有界写操作发现并触发逻辑取消。

## 8. 浏览器呈现、无正文观测与错误

- UI 不使用 `innerHTML`、Markdown parser、链接预览、自动 URL 化、本地 storage、IndexedDB、service worker、Cache API 或 clipboard history。用户和模型文字只以 DOM 节点 `textContent` 显示；`<script>`、属性、Markdown link、`javascript:`、`data:` 均为惰性字符。对话 DOM 在 reset/stop/TTL 时清理。
- 只有 `GET /api/conversation` 和当次 `turn` response 有正文；不放在 URL、状态快照或监控。前端不写 console/error telemetry；浏览器不得持久 cache，所有 API `no-store`。
- 状态端点字段严格 allowlist：`status`（enum）、`turn_count`、`remaining_turns`、`requests_last_minute`、`reset_count_last_10m`、`last_latency_ms`、`model_id`（approved ID）、`last_error_code`（enum）。不含 session/request IDs、正文、digest、路径、URL、stack/provider free-form error。
- HTTP 错误只含固定 `code` enum，无异常文本、path、URL、prompt/input/response/API key。所有 adapter/parser/DB 异常在边界处映射到固定码；不把原异常作为 `raise ... from` 可记录正文的 traceback，内部也不记原始 body。SQLite 仅作只读 lifecycle 检查，不写 M14A state/event/lease。
- 模型端日志/崩溃采集无正文是部署信任前置；进程 pagefile/crash dump 不是安全擦除范围，按威胁模型处理。应用层不得声称可阻止这些系统副本。

## 9. 错误、状态机及复位

状态：`READY`, `GENERATING`, `CANCELLING`, `PAUSED`, `STOPPED`, `UNAVAILABLE`, `EXHAUSTED`。

```text
READY -> GENERATING -> READY       已完成且 lifecycle permit 有效并提交
READY -> GENERATING -> READY       adapter error/已退出超时，未发布正文
GENERATING -> CANCELLING            cancel/disconnect/pause/stop/TTL 设置 cancel
GENERATING/CANCELLING -> UNAVAILABLE  deadline 到且同步 adapter 仍活跃；禁止新 call
UNAVAILABLE -> READY                 仅真实 worker 退出且重新确认有效 lifecycle
GENERATING/CANCELLING -> PAUSED      control lifecycle 非有效 run；保留 bounded RAM
GENERATING/CANCELLING -> STOPPED     stop；清除 RAM transcript/receipt
READY -> EXHAUSTED                    成功 turn 达 12
任意状态 -> UNAVAILABLE               DB/lifecycle/adapter 状态未知或不可读
PAUSED -> READY                       仅现有 lifecycle authority 明确有效 run
任一活动态 -> STOPPED/新 session       stop/TTL/shutdown 清除并轮换
```

固定错误：`invalid_request`, `request_too_large`, `invalid_origin`, `invalid_token`, `session_expired`, `session_busy`, `idempotency_conflict`, `rate_limited`, `reset_rate_limited`, `turn_limit_reached`, `request_cancelled`, `request_timeout`, `model_unavailable`, `service_paused`, `service_stopped`, `service_unavailable`, `lifecycle_unavailable`。未列明的失败映射到 `service_unavailable`，不返回细节。

## 10. 文件授权上限与公共契约

当前任务仅文档，未授权实现。未来另行授权后，建议最大文件上限：

- `autonomous_ai/local_conversation.py` — 私有 RAM session/gate/lifecycle permit/transport。
- `autonomous_ai/dashboard.py` — 新路由、资源限制、授权、固定日志和有界 response。
- `autonomous_ai/dashboard_static/index.html`, `app.js`, 及经确认实际被 HTML 引用的 `styles.css` 或 `style.css` 其中一份。
- `autonomous_ai/__main__.py` — 仅在显式注入已批准 adapter 必需时。
- `tests/test_local_conversation.py`, `tests/test_dashboard.py`。
- `docs/handoffs/m14a-local-conversation-implementation.md`。

本次没有修改任何这些文件。不得改 `contracts.py`, `models.py`, `store.py`, SQLite schema/migration/event 格式、`docs/project/INTERFACES.md`、autonomy 公共契约、公共 Settings 语义、依赖或其他模块。若短生命周期事务/有界响应写无法在私有 service 中调用现有 store 而实现，或需要改公共接口，停止并单列 CR。OS 单实例机制若证明必须新增文件/依赖亦需先审查，不扩大当前上限。

## 11. 验收矩阵（实施授权后执行）

1. **路由授权**：每路由 exact Host/port、valid token、Origin 精确匹配/缺失分支、query、OPTIONS、CORS；验证所有 POST 缺失 Origin 均拒绝，目标浏览器同源 GET 缺失 Origin 可读取 transcript；拒绝重复/非法 headers、null origin、跨源。
2. **网络边界/transport CR**：设置 HTTP/SOCKS proxy 环境变量仍不使用代理；拒绝 redirect、公网/私网非 loopback、hostname/DNS rebinding、错误 peer；直连伪造 loopback 服务符合威胁模型边界；无 API key、重试或 cloud fallback。使用 raw socket fixture 覆盖 status/header line/count/total 上限在 buffer 扩展前触发；拒绝 1xx/3xx/non-2xx/upgrade、obs-fold、非法 header/control chars、duplicate/conflicting CL、任何 TE/chunked、TE+CL、无长度、错误 Content-Type、额外响应/多余字节；验证 exact CL body、截断、慢速、绝对 45s deadline 覆盖 connect/send/header/body/decode、finally close。真实 llama live smoke 必须确认非流式 response 有唯一 CL 且 HTTP/1.1 Connection: close；若没有 CL 则 live smoke 失败并保持 unavailable，不得放宽契约而不复审。部署验收模型端日志/crash 收集无 prompt/response。
3. **生命周期**：并发 CLI/Dashboard pause/stop 注入于 admission 前、模型中、模型返回后、transcript commit 前、HTTP body write 中；SQLite control intent epoch 共同排序、heartbeat 同 owner 不误取消、未知/DB 故障 fail closed；发布失败撤销暂存状态；无法有界 hold-through-write 即判实现失败并提 CR。
4. **取消/非合作 adapter**：adapter 忽略 cancel 并永久阻塞；45s 后第二请求不得进入 adapter，服务 unavailable，gate 仍持有；真实退出后才允许重新检查 lifecycle。cancel/disconnect/pause/stop/TTL race 均无迟到 response/history/success receipt；cancel ID 在 session 内消耗。
5. **session/replay/budget**：12 成功 turn 后 exhausted；receipt/tombstone 总数最多 36（12 成功 + 24 非成功），第 25 个非成功或第 37 个总 ID 返回 service_unavailable 且既有 ID 不淘汰/复用；同/异 digest、pending/completed/cancelled replay 按契约；reset 后旧 IDs session_expired；reset 4 次/10min 被拒；循环 reset 不清 generation 6/60s 预算；TTL 不被 GET 刷新，过期活动 call 清除/取消；重启 token+session 均轮换且旧 ID 不重放。
6. **prompt/transcript/response bound**：user <=2,000 scalar，assistant <=4,000 scalar；二者原文均 <=8 KiB 且 JSON-escaped UTF-8 <=5 KiB；构造 adapter 实际发送的最终 request JSON body（含 system、selector、model selector、messages/role/content、max_tokens、固定字段及标点）后以 `ensure_ascii=False` 编码，精确测总 UTF-8 bytes <=32,768；超限逐个移除最旧完整问答对并重序列化，current user 完整保留，仍超限则 invalid_request 且 adapter 调用为零。最坏 GET transcript 为 126,976 bytes，硬上限 262,144；turn success 最坏 7,168 bytes，硬上限 20 KiB。对完整序列化 body 逐次断言上限。
7. **HTTP 资源**：16 connections 接受、第 17 拒绝/关闭；慢 request line/header/body 5s 关闭；行/headers/body/response 上限准确；洪泛不能创建无界线程或取得模型 gate；断连触发 cancel；bounded write 与 lifecycle commit 顺序可证明。
8. **注入/泄漏**：输入和模型输出 XSS fixture 仅作 literal text；无 `innerHTML`/Markdown/linkification/storage/cache。检查 HTTP/access logs、app logs、traceback/stderr、SQLite/events/files/temp/telemetry/status/browser storage/cache 均无正文/prompt/response/digest/token/path/provider error。只有 transcript/turn response 承载文本。
9. **禁止集成**：spy 证明 runtime、cognition、goal、tool、memory read/write、experience、relationship、desktop、cloud adapter 调用次数全部为零；模型输出不进入命令/动作路径。

本轮仅修订文档，不运行上述测试。

## 12. M14A-2（后续独立提案）

本阶段禁止接入 memory/experience/relationship，亦不读取它们的内容。M14A-2 只能另行审查只读、最小化、显式 allowlist 投影，需定义来源/范围/保留期/同意与可见性/provenance/敏感字段处理；不得写记忆或关系断言、把模型文字当事实、默认暴露原始记录或扩大工具/目标/权限。

## 13. Round 1 与 Module 02 ACWRC closure map / Module 08 Round 2–4

| 审查项 | 本版关闭位置 | 可验证承诺 |
|---|---|---|
| 威胁模型/身份 | §1 | 排除同用户恶意进程；token 非认证；跨设备/用户另案 |
| transcript GET 授权、Origin 缺失 | §4 | exact Host/port + token、无 query；Origin 若有 exact match；OPTIONS/CORS 拒绝 |
| lifecycle admission/commit | §6 | 现有 autonomy control/run/lease 唯一权威，事务 epoch 验证及共同排序 |
| heartbeat 与暂停/停止 | §6、§11.3 | 同 owner 延租不取消；CLI 竞态验收 |
| SerializedModel | §2、§10 | 明确不复用；不写 M14A state/event/lease；单实例部署 |
| transport | §3、§11.2 | literal loopback、raw-socket HTTP/1.1 直连、peer 校验、严格 framing/header/body parser、拒代理/重定向/retry、固定路径/端口/selector、deadline/body/depth 限制、无云 fallback |
| 取消/门闩 | §5、§6、§9、§11.4 | 同步退出前不释放；超时 unavailable；永久卡死需重启 |
| session/replay/reset/TTL | §2、§5、§11.5 | 12 成功、receipt/tombstone、process-wide rate/reset budget、旧 ID 失效、GET 不刷新 TTL |
| Round 2 consistency：receipt cap | §2、§3、§5、§11.5 | 总数 36；12 成功 + 24 非成功；达到 cap 拒绝新 ID，不淘汰/复用 |
| Round 2 consistency：POST Origin | §4、§11.1 | 所有 POST 必须有 exact Origin；只有两个 GET 可缺失 |
| Round 2 consistency：message/prompt/GET response bounds | §3、§5、§11.6 | user/assistant 原文 <=8KiB、JSON-escaped <=5KiB；最近完整对倒序；完整 prompt 32KiB；GET 最坏值 126,976 bytes <256KiB |
| Round 3：prompt wire-body 定义 | §3、§5、§11.6 | 最终 adapter request JSON body ensure_ascii=False 后 UTF-8 实测 <=32,768；固定字段和 selector/system 均有 byte cap；只移除最旧完整对 |
| Round 3：selector 与 public model_id | §3、§4、§8 | 私有 selector <=512 UTF-8 bytes 且不外显；public ID 仅 `[A-Za-z0-9._-]`、<=64 bytes |
| Round 3：精确 GET/turn response 及算术 | §4、§5、§11.6 | GET envelope <=1,024、message structure <=128、escaped text <=5,120，最坏 126,976 <262,144；turn 非文本 <=2,048、assistant <=5,120，最大 7,168 <20 KiB；序列化后硬检查 |
| Transport CR / Round 4 follow-up | §3、§11.2、§13 | raw-socket 实现选择替换旧 http.client 约束；严格 HTTP/1.1 framing/parser/deadline 验收；真实 llama 缺 CL 即 smoke fail，不放宽而不复审 |
| 历史结论保留 | handoff `m14a-local-conversation-proposal.md` §历史审查结论 | Module 08 Round 1–4 原结论与实现审查 REJECT 保留；契约/transport 修订不视为实现接受或部署批准 |
| HTTP handler/slowloris | §3、§7、§11.6 | 16 handlers，固定 request/header/body/write 上限与期限；固定无标识日志 |
| disconnect/reset/pause/stop | §2、§5、§6、§9、§11.4 | 线性化/幂等/取消语义明定 |
| 正文泄漏/浏览器注入 | §1、§8、§11.7 | 无持久面、系统 RAM/pagefile 风险边界、textContent-only |
| 禁止集成 | §1、§11.8 | 所有禁止模块零调用验收 |

## 14. 后续步骤

请 Module 08 复审本契约及 02 ACWRC closure map。任何未通过的 admission/response 共同排序、bounded HTTP write、raw-socket framing/peer/deadline、真实 llama Content-Length live smoke 或无正文验证均为 blocker；不能用“调用前检查一次”或普通超时回退。Round 1–4 和实现 REJECT 历史维持原结论。复审通过后由控制器另行授权实现，严格限于 §10 文件 ceiling。M14A-2 单独规划。
