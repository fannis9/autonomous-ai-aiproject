# M14A-1 本地对话流契约修订交接

## 目标与范围

依总控冻结选择，修订 M14A-1 契约，以关闭 Module 08 Round 1 security review 与 Module 02 runtime/model boundary ACWRC 指出的契约缺口。本轮仅文档；不实现代码、不改公共契约、不授权未来实现。

## 本轮读取材料

- `docs/handoffs/m14a-local-conversation-security-review.md`（Round 1：ACCEPT WITH REQUIRED CHANGES）
- `docs/handoffs/m14a-runtime-model-boundary-review.md`（Module 02：ACWRC）
- 原 M14A plan/proposal、`AGENTS.md` 及任务前工作区状态。

## 修改文件

- `docs/project/M14A_LOCAL_CONVERSATION_PLAN.md` — 收敛后的可测试契约、限额、路由授权、生命周期与 transport 线性化、验收矩阵、授权上限。
- `docs/handoffs/m14a-local-conversation-proposal.md` — 本 handoff、逐项 closure map、历史结论和下一步。

无其他文件修改。保留了任务前既有修改与未跟踪文件。

## 冻结决策已写入

1. 威胁模型保护远程/跨源、误配置、正文意外持久化和普通并发错误；排除同一 Windows 用户权限的恶意本机进程/伪造 loopback 服务。token 是 CSRF/来源边界，不是身份认证；跨设备/多用户另案。
2. GET transcript/status 要 exact Host/port、token、无 query；Origin 存在时精确匹配，缺失仅在这两个 GET 路由的 exact Host/token/no-CORS 条件下允许。所有 conversation POST（turn/cancel/reset）必须有 exact allowed Origin；拒绝 OPTIONS/CORS；逐路由表列出授权。
3. 不复用 `SerializedModel`，不写 M14A state/event/lease；单 Dashboard 进程、RAM 非重入 gate、禁止第二实例，不承诺跨进程模型锁。
4. 私有 direct raw-socket HTTP/1.1 transport 直连批准 literal loopback，固定端口/path/selector，验证 peer、拒绝 redirect/proxy/DNS/retry/API key/cloud fallback；严格限制 status/header/body/framing 并以完整 45s 单调 deadline 覆盖 connect/send/parse/decode。此为经本 transport CR 变更的实现选择，完整验收要求见 plan §3/§11.2。模型服务端日志/崩溃采集是部署前置；不承诺内存安全擦除。
5. 现有 autonomy control/run/lease 为唯一 lifecycle authority。`BEGIN IMMEDIATE` admission 取得 intent epoch/run identity/owner；pause/stop 提交为线性化点；commit 与有界 response write 前复核；heartbeat 同 owner 延租不误取消；状态未知/DB 错误 fail closed。首版仅有效 autonomy run 可聊天。
6. session 最多 12 次成功生成并保留成功 receipt；receipt/tombstone 总上限 36（12 成功 + 24 cancelled/failed/timeout/occupied），达到任一上限后拒绝新 request ID 为 `service_unavailable`，不淘汰复用。session 耗尽后 EXHAUSTED/reset 新 UUID。process-wide 6/60s 生成与 3/10min reset 预算跨 reset 保留；TTL 30min 只由成功 turn/reset 刷新；GET 不刷新；旧 session/id 永远 expired；重启轮换 token/session。
7. HTTP 上限：16 个活跃 handler/连接、读/写 deadline、request/header/body/response 固定限额；慢连接不占模型 gate；固定无 path/query/body/token/IDs 访问日志。
8. cancel/reset/disconnect 线性化与幂等、pending/completed/cancelled receipt、断连逻辑取消/迟到输出抑制、active reset busy、pause 保留 bounded RAM、stop/TTL 清空、cancel ID 消耗均已定义。
9. 明确 DB/events/files/logs/traceback/telemetry/status/browser storage/cache 禁止正文；UI 只用 textContent，无 Markdown/link/innerHTML；pagefile/crash dump 不承诺擦除。
10. 验收矩阵新增 proxy/redirect/peer/伪 loopback、模型端日志前置、跨进程 lifecycle race、non-cooperative adapter、slow connection、reset bypass、old IDs、XSS、禁止模块零调用。

## Round 1、Module 02 ACWRC 与 Module 08 Round 2–4 closure map

| 来源问题 | 修订落点 | 当前状态 |
|---|---|---|
| Round 1：同源身份与 Host/token/Origin 缺失规则 | Plan §1、§4 | 已写成明确策略，待 08 浏览器/安全复审 |
| Round 1：GET transcript 保护、逐路由 OPTIONS/CORS/query | Plan §4 | GET 缺失 Origin 仅 exact Host+token；POST 必须携带 exact Origin |
| Round 1：生命周期 admission/commit 线性化 | Plan §6、§11.3 | 已按 02 方案写 SQLite intent epoch 与 bounded response commit |
| Round 1：pause/stop/cancel/disconnect/TTL 竞态 | Plan §5、§6、§9、§11.3–4 | 定义线性化点和输出抑制，待实现审查证明 |
| Round 1：model transport proxy/redirect/peer/timeout/response bounds | Plan §3、§11.2 | 已指定专用直连 transport 与数值上限；伪 loopback 在已声明威胁边界内 |
| Round 1：同步非合作 adapter 与 gate | Plan §6、§9、§11.4 | 真实调用退出前不释放；到期 unavailable，永久卡死需重启 |
| Round 1：session receipt/tombstone/reset/TTL/rate | Plan §2、§5、§11.5 | 固定 12 成功、36 receipts 总上限（12 成功+24 非成功）、cap 后拒绝新 ID、预算、过期及旧 ID 语义 |
| Round 1：ThreadingHTTPServer 资源耗尽/慢连接/logging | Plan §3、§7、§11.6 | 16 handler、header/body/write 限额及固定日志 |
| Round 1：正文泄漏、XSS、模型端日志、OS memory | Plan §1、§8、§11.7 | app 可控面禁止；模型服务和 OS副本明确为部署信任边界 |
| Round 1：禁止模块边界与零调用 | Plan §1、§11.8 | 已加入 spy 验收要求 |
| 02：不复用 `SerializedModel`/lease/event | Plan §2、§10 | 明确不复用，不产生 M14A 持久 state/event/lease |
| 02：Dashboard 单实例与本机 gate | Plan §2、§6 | 已定义禁止第二实例；不承诺跨进程模型锁 |
| 02：autonomy control/run/lease 唯一权威 | Plan §6 | 已定义且要求同类 lifecycle 事务验证 |
| 02：SQLite 共同排序、control epoch、heartbeat | Plan §6、§11.3 | 已定义版本语义与跨进程竞态验收 |
| 02：hold-through-response-write | Plan §6、§11.3、§11.6 | 有界 <=5s 写入并与读 transcript 同 gate；无法证明则 blocker/CR |
| 02：超时只逻辑取消且保持 gate | Plan §6、§9、§11.4 | 明确无物理取消承诺、永久阻塞需重启 |
| 02：不得改变公共 Model/store/schema | Plan §3、§10 | 明确 module-private 实现；必要时单列 CR |
| 08 Round 2：36 receipts 一致性 | Plan §2、§3、§5、§11.5 | 所有上限/replay/test 条款统一为最多 12 成功 + 24 非成功，总 36；满额拒绝，不淘汰/复用 |
| 08 Round 2：POST Origin 一致性 | Plan §4、§11.1 | 所有 conversation POST 缺少 Origin 即拒绝；GET conversation/status 可按 Host+token 规则缺失 Origin |
| 08 Round 2：文本、prompt、transcript response 限额 | Plan §3、§5、§11.6 | user/assistant 原文 <=8KiB 且 JSON-escaped <=5KiB；最近完整问答对倒序纳入，完整 prompt <=32KiB；GET 256KiB 上限，最坏 <=126,976 bytes；turn <=20KiB |
| 08 Round 3：prompt 的 wire-body byte count | Plan §3、§5、§11.6 | 实际发送的最终 JSON body 经 `ensure_ascii=False` + UTF-8 序列化后实测 <=32,768 bytes；system/selector/fixed framing 也受上限约束；只移除最旧完整对，current user 完整保留，否则 invalid_request 且零发送 |
| 08 Round 3：transport selector 与 public model_id 分离 | Plan §3、§4、§8 | 私有 selector <=512 UTF-8 bytes、不进 UI/log/status；public ID 固定 ASCII `[A-Za-z0-9._-]`、<=64 bytes |
| 08 Round 3：response schemas 与最坏值算术 | Plan §4、§5、§11.6 | GET 固定 envelope <=1,024 + 24*(5,120+128)=126,976 <262,144；turn 固定非文本 <=2,048 + assistant escaped <=5,120 =7,168 <20KiB；序列化后实测硬限 |
| Transport CR：从 `http.client` 改为 direct raw socket | Plan §3、§11.2、§13 | 以更早限制 header/framing/deadline 为理由，限定私有 HTTP/1.1 单请求；不走通用 parser；逐行预限、严格 CL/body/EOF 校验、绝对 deadline、finally close。需实现审查验证下列原始 socket matrix |
| Transport CR：真实模型服务器兼容性 | Plan §3、§11.2 | live smoke 要求非流式 response 恰有唯一有效 Content-Length 且按 Connection close 结束；缺 CL 即 smoke fail/unavailable，不得放宽而不复审 |

## 接口变化

无代码或公共接口变化。提案端点/私有类型均未实现；未修改 `contracts.Model`、`ModelRequest`、`ModelResponse`、`SQLiteStore`、schema/event、Settings 或 `INTERFACES.md`。若实现不能在现有接口内完成共同事务排序/response commit、专用 transport 或资源限制，必须停下并单列 CR。

## 实际验证

- 已读取两份指定审查文件和原方案；核对仅授权的两条路径。
- 执行 `git diff --check`（修订后）；按要求不运行测试。
- 文档审查仍需确认 Markdown、条款间一致性及路径边界；未宣称实现验收已通过。

## 已知问题与剩余审查门槛

- 这是文档闭环，不是 Module 08 Round 2 的接受结论。Module 08 仍须确认路线、事务/response-write 线性化可实现性、超时/断连竞态与测试标准。
- SQLite `BEGIN IMMEDIATE` 持有至 <=5s bounded HTTP write 的实现必须证明写超时真实受限、临界区不会无限阻塞 pause/stop；否则 blocker，不能弱化契约。
- 100ms lifecycle polling、HTTP 头/响应上限、错误码等是冻结提案值，需审查值可实现且响应达到限制时 fail closed。
- raw-socket parser 的增量 buffer 上限、绝对 deadline、exact body/EOF 行为和真实服务器兼容性需通过新增验收矩阵及 live smoke 验证；不得退回通用 opener/parser。
- loopback 端服务身份、日志/crash policy 与 Windows pagefile/dump 是部署信任边界，不由本应用证明。
- 单实例是部署约束；若要 OS 门闩，需证明无正文且在实现审查中批准，不因此新增路径。

## 跨模块影响

当前仅文档。未来 M14A-1 读取 autonomy 持久控制/运行/lease，借助既有 SQLite 事务排序，但不写对话相关持久状态或事件。Dashboard/lifecycle owner 与 Module 02 需审查事务边界；不改变它们的公共接口。memory/experience/relationship 在 M14A-1 完全不接入，M14A-2 独立审查。

## 下一步

Module 08 对本契约/transport CR 与现有实现做后续复审；仅在所有 blockers 关闭且控制器另行授权后，才可在 plan §10 文件 ceiling 内修改实现。本轮不实现代码。若严格 parser/deadline 或生命周期共同 response commit 无法证明，维持 REJECT/不可部署，不放宽契约。

## Round 2 closure 说明

Round 2 closure 历史：仅处理 36 个 receipt/tombstone 总上限、POST 必须带 Origin、消息/prompt/transcript 序列化限额。Round 2 GET 余量文字曾有算术不一致，Round 3 按明确的上下限重算并以 §Round 3 closure 的值为准。

## Round 3 closure 说明

本轮仅收敛 prompt 32 KiB 的 wire-body 口径、私有 transport selector 与 public model_id 的区分、精确 response schema/算术。GET 最坏值为 126,976 bytes；上限 262,144 bytes，余量为 135,168 bytes = 132 KiB（不超过 135 KiB）。Turn 最坏值为 7,168 bytes，低于 20 KiB。Plan 已要求每次实际序列化后做硬上限检查。

## Transport CR closure 说明

本次冻结把早期“必须 `http.client`”改为 private direct raw-socket HTTP/1.1，以便在分配/解析前执行严格 header/framing/deadline 限制。仅允许单响应、`Connection: close`；status line <=256 bytes；header line <=2,048 bytes、最多 64 行、status+header 总计 <=16,384 bytes，均逐行先验长度再扩容。拒绝 1xx/3xx/non-2xx/upgrade、obs-fold、非法/控制字符及重复 headers；必须唯一十进制 Content-Length <=256 KiB，禁止所有 Transfer-Encoding/TE/chunked、TE+CL、缺长度、非 JSON Content-Type；精确读满 body，并要求 EOF，无多余或截断数据。固定 request method/path/Host/Content-Type/Content-Length/Connection，不接受用户控制 headers；完整 45s 单调 deadline 覆盖 connect/send/header/body/decode，socket finally close。HTTP/SOCKS proxy、redirect、retry、DNS、API key/cloud 均禁止。

真实 llama 非流式 endpoint 若不返回唯一 Content-Length 或不按 close 结束，则 live smoke 必须失败、adapter 保持 unavailable；不得临时采用 EOF framing、chunked 或放宽 parser，须重新提交契约复审。

## 历史审查结论（保留）

- **Module 08 Round 1，2026-11-01：ACCEPT WITH REQUIRED CHANGES。** 历史记录仍保留在 `m14a-local-conversation-security-review.md`；本 handoff 不改写其结论。此轮修订回应其 blocker，待 Round 2 判断是否关闭。
- **Module 02 runtime/model boundary，2026-11-01：ACWRC。** 原始建议及事实记录仍保留在 `m14a-runtime-model-boundary-review.md`；本 handoff 不改写其建议。该建议中的不复用 SerializedModel、lifecycle transaction/epoch、single process gate 与 bounded response commit 已纳入本版；待 Module 08/owner 复核。
- **Module 08 Round 2：三项 consistency changes requested。** 本修订更新于 2026-11-01，只处理 receipt cap、POST Origin 和文本/prompt/GET response bounds；Round 1 与 02 ACWRC 原结论保留，不由本次文档修订改写为审查接受结论。等待 Round 2 确认关闭。
- **Module 08 Round 3：最后两项与一处算术表述待修订。** 本轮文档修订已逐项映射；Round 1、02 ACWRC 与 Round 2 历史结论均保留，不改写为接受结论。等待 Round 3 复核关闭。
- **Module 08 Round 4：契约 ACCEPT。** 历史保留；本 transport CR 是对实现选择的单独文档修订，不撤销 Round 4 结论，也不等于 transport 实现已审查通过。
- **M14A 实现审查：REJECT。** 历史结论保留于 `m14a-local-conversation-implementation-review.md`。其 transport blocker 指出当时 raw-socket 实现偏离原 `http.client` 契约；本次新增 transport CR 回应该偏差，但不撤销其他 HTTP timer/header/cancel 阻断项或 REJECT 结论。

## 可保存摘要

M14A-1 仅文档 transport 契约修订，未授权实现。保留 Round 1–4 与实现 REJECT 历史。传输从早期 http.client 选择修订为受限 direct raw-socket HTTP/1.1：严格单响应与 Connection close、逐行预限 header、唯一 Content-Length、禁止 Transfer-Encoding/upgrade/redirect/retry/proxy/DNS/API key/cloud、exact body+EOF、绝对 45s deadline 与 finally close。若真实 llama 非流式 response 缺少 Content-Length，live smoke 必须失败且保持 unavailable，不能放宽而不复审。其他实现 REJECT blockers 仍在；本次只改 plan/proposal，运行 `git diff --check`，不运行实现测试。
