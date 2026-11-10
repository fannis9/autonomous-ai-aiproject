# M14A-1 Dashboard 本地对话实现审查

## 结论

**REJECT**。当前实现落实了大部分数据隔离、loopback transport、严格路由授权和生命周期门控要求，但有两个 Dashboard HTTP 边界缺陷和一个取消竞态会影响既有功能或让服务永久卡住。另有协议实现偏离冻结契约，以及 `HTTPError 503` 未关闭的跨模块资源问题。需修复阻断项并复审后才能接受本实现。

本结论是实现审查，不撤销 Round 4 对契约的 ACCEPT，也不授权越出既有文件 ceiling 的修改。本轮只新增本 handoff；没有修改实现或测试。

## 审查范围与材料

审查对照：

- `docs/project/M14A_LOCAL_CONVERSATION_PLAN.md` Round 4 契约；
- `docs/handoffs/m14a-local-conversation-proposal.md`；
- `docs/handoffs/m14a-local-conversation-security-review.md` Round 1–4；
- `docs/handoffs/m14a-runtime-model-boundary-review.md`（Module 02 接缝意见）；
- `docs/handoffs/m14a-local-conversation-implementation.md`；
- 实际实现、UI 和测试：`autonomous_ai/local_conversation.py`、`autonomous_ai/dashboard.py`、`autonomous_ai/dashboard_static/index.html`、`app.js`、`style.css`、`autonomous_ai/__main__.py`、`tests/test_local_conversation.py`、`tests/test_dashboard.py`。

工作区在本轮开始前已有大量改动/未跟踪文件，保留不动。本次授权范围仅为新增本文档。未改公共接口、schema、配置、依赖或其他模块。

## 阻断项

### 1. Dashboard 的 5 秒 timer 影响既有路由

`DashboardHandler.handle()` 在读取请求行之前启动 5 秒 timer；只有 `parse_request()` 识别到 conversation 路径时才取消 timer（`autonomous_ai/dashboard.py`，约 853–910 行）。因此所有现有 Dashboard 请求也带着这条 timer 执行 handler、数据库操作和 response write。超过 5 秒的合法旧路由会被异步 `shutdown()` socket，造成动作/快照等既有请求失败。这超出了 M14A 的 conversation 限定边界。

**要求：** 将慢请求防护限制到 request line/header/body 的读取阶段；解析后为 conversation body 单独启用 deadline；不要在现有 handler 执行期间保留读取 timer。增加一个超过 5 秒的既有 Dashboard handler fixture，证明响应不会被 timer 截断，并覆盖 conversation 慢 header/body 仍按 deadline 关闭。

### 2. Header 上限在标准库解析之后检查

`DashboardHandler` 设置 `_MAXLINE=2049`、`_MAXHEADERS=33`，但 `parse_request()` 先调用 `super().parse_request()`，完成请求头解析和分配后才统计 32 个 header、8 KiB 总量和 2 KiB 单行限额（约 846–910 行）。这些类属性不会限制此处使用的标准库 header parser。这样超限拒绝发生得太晚；最多 16 个 handler 同时接收标准解析器允许的较大 header 集合，实际内存/CPU 上界明显高于契约要求。

**要求：** 在解析和分配前实施真实的逐行字节数、header 数量及总字节数上限，并为逐字节慢发保持整体 5 秒期限。添加大单行、超数量、超总量、慢 header 的原始 socket 测试；确认拒绝不回显原始请求内容且不创建额外 handler。

### 3. cancel 与 worker 完成之间存在永久 active 状态竞态

`_run_call()` 在 worker 完成后将 `worker_alive=False`，并在无错误时把结果放进 `_pending_responses`，但保留 `_active` 直到请求 handler 调用 `publish_turn()`。若 adapter 已返回、worker 已结束，而另一个请求此时调用 `cancel()`，`cancel()` 会设置错误并返回 `cancelling`，却不会清理已结束 worker 的 `_active` 或 pending response（`autonomous_ai/local_conversation.py`，约 571–627、736–751 行）。worker 的 `finally` 已执行，不会再有清理者；之后所有新 turn 都可能被永久挡在 active gate 外。

**要求：** 定义并实现 cancel 与“worker 已结束、尚未提交”的线性化规则，保证任何路径最终清理 active/pending 状态且不发布被取消结果。加入可控屏障测试，在 adapter 返回与 `publish_turn()` 之间触发 cancel，再确认 transcript/receipt 与后续 turn 状态一致、服务可恢复。

### 4. 冻结的 transport 实现约束没有遵守

Round 2–4 plan 明确选定私有 `http.client` transport，并要求其 header/body 及完整请求期限得到证明。实际 `LiteralLoopbackAdapter` 使用自制 raw socket HTTP parser/serializer，而不是 `http.client`。专用 raw socket 可能实现更严格边界，但这是契约规定的实现选择变化；目前需要独立证明 HTTP framing、header 解析和异常路径的正确性。应按文件 ceiling 修正为契约指定方案，或先由 Module 08/owner 正式修订契约后再据新契约复审，不能把实现差异默认为通过。

**要求：** 明确收敛 transport 与冻结契约，并补齐 framing/畸形响应、重复/冲突头、分块编码、超大/慢响应、peer、代理环境、redirect 和绝对 deadline 的边界测试。现有 raw socket 确认使用字面 loopback、无代理/DNS/重定向/API key/cloud fallback，并在 finally 关闭 socket；这些是正向实现证据，但不能替代协议变更审查。

## 跨模块与非阻断跟进

### `HTTPError 503` ResourceWarning

实现 handoff 报告全量测试有一条未关闭 `HTTPError 503` 的 `ResourceWarning`。本轮静态追踪发现 `autonomous_ai/models.py` 的 `OpenAICompatibleModel.generate()` 捕获 `HTTPError` 后直接将异常作为 cause 抛出；`autonomous_ai/model_health.py` 的 probe 捕获后直接返回，两者都未显式关闭异常响应。conversation adapter 自己使用 raw socket 且在 `finally` 关闭 socket；Dashboard 17 handler 饱和路径也发 raw 503、关闭连接，不会创建 urllib `HTTPError`。因此 warning 很可能来自这两个既有 urllib 调用路径之一，但由于本轮无法运行 Python，来源尚未动态确认。

这属于既有 Module 02/model-health 边界，不在本轮授权文件内；不应在本审查中修改它们。交由对应 owner 修复并增加真实 HTTP 503 响应的关闭测试，同时用 ResourceWarning-as-error 运行相关测试。模型异常对象还可能保留响应流/响应体引用，调用方也应确认不会把异常 cause 或 body 输出到日志。

### Deadline 边缘与线程启动失败

`start_turn()` 在 deadline 等待返回超时后 fail closed 并保留 active gate；如果 worker 恰好已在超时分支前退出，清理与 unavailable 状态的交错值得有确定屏障测试。此问题目前证据弱于上面三个阻断项，应纳入超时/worker 完成竞态测试；若测试证明仍会留 stale 状态，再按合同修复。线程创建失败时的回执与 active 状态也未见专门处理或测试。

## 已确认的正向控制

- 私有 adapter 使用固定 `127.0.0.1:8080`、selector/public model ID 为 `local-model`；不读取通用 URL/API key，不访问代理环境变量，不做 hostname/DNS，不跟随 redirect，不重试或云回退。发送 prompt 前验证 peer；失败不返回原始模型正文或异常详情。
- Wire body 以 `ensure_ascii=False` 的最终 JSON UTF-8 字节测量并限制 32 KiB；按完整问答对移除旧上下文且保留当前 user。严格 JSON 检查包括重复 key、深度/节点数，文本/响应设硬上限。
- Conversation 路由有精确 Host/token/Origin、query 与 OPTIONS 拒绝、Content-Length/Content-Type/Transfer-Encoding 检查和固定错误响应。POST 强制 exact Origin；两个 GET 在 Origin 缺失时仍校验 Host/token。没有 CORS 放行。
- 生命周期 admission、周期复核和 response publication 使用私有 SQLite `BEGIN IMMEDIATE` 事务；发布时 gate 与事务保持到 bounded write。同步 adapter 未真实退出前保留 gate；不会因取消 Event 就启动并发调用。
- 会话/回执在 RAM，36 receipt 与 12 成功、尝试/reset budgets、TTL/reset 规则落地；对话文本不写数据库/events/日志。UI 用 `textContent`，没有对话 storage。
- `__main__.py` 显式注入专用 adapter，没有把通用模型配置或 API key 接到新路由。没有发现禁用模块调用或 Markdown/HTML 渲染。

## 验证记录

- 本轮静态检查覆盖上述文件和关键路由/worker 控制流。
- 尝试运行 `py -3 -m unittest tests.test_local_conversation tests.test_dashboard`；当前 Windows 环境没有已安装 Python（`py -3` 返回 `No installed Python found!`，未发现 `.venv`/`venv`），故本轮未能重跑测试。
- 实现 handoff 报告 focused tests 34/34、全量 tests 274/274、py_compile、Node check 与 diff check 通过；该报告同时记载一条 `HTTPError 503` ResourceWarning。本轮只将其视作实施者提供的既有结果，没有独立复现。
- 本轮不新增或运行测试（按当前任务要求）。提交前对本文档运行 whitespace/diff 检查；工作区其他既有改动不纳入结果。

## 修改记录、影响与下一步

- 本轮仅新增：`docs/handoffs/m14a-local-conversation-implementation-review.md`。
- 公共接口/schema/config/dependencies 无改动；上述修复应限于既有 M14A 授权文件。`HTTPError` 资源修复需由 Module 02/model-health owner 在其授权范围处理。
- 重新审查前需完成 timer 作用域、header 解析前限额、cancel/worker 完成竞态三个阻断项；transport 应按冻结契约收敛或先完成契约变更审查。随后在 Python 可用环境运行补充 focused cases、已有 34 个 M14A focused tests 和全量回归，并记录 `ResourceWarning` 来源与修复状态。
- ACCEPT 仍只表示控制器可以另行授权实现；本 REJECT 不改变既有 Round 4 契约 ACCEPT，也不代表部署获批。

## 可保存摘要

M14A Round 4 契约审查为 ACCEPT，但实现审查结论 **REJECT**：Dashboard 5 秒 timer 延伸到所有旧 handler，header 限额在标准库完成解析后才执行，且 worker 返回到 publish 之间 cancel 可留下永久 active gate。另有 raw socket transport 偏离契约指定的 `http.client`，需收敛或先修订契约。HTTPError 503 ResourceWarning 静态定位到未关闭 `HTTPError` 的通用 model/model-health handlers 候选；本轮因无 Python 未动态复现，交由对应 owner 修复。本文档为本轮唯一新增文件；未改代码/测试。

## 第二轮：transport CR 后的最终实现复审（2026-11-01）

### 结论

**REJECT**。旧审查提出的 Dashboard timer、header parse 前资源限制和 cancel/worker 完成竞态已在当前实现中关闭；raw-socket 方案也已由 plan/proposal 的正式 transport CR 取代旧 `http.client` 约束。因此这两项不再是 blocker。但 CR 要求的严格 response parser 仍有两处明确缺口：status/header 的行长限制不是在接收/扩展 buffer 前执行，且 Content-Length body 读完后没有验证 EOF/排除后续多余字节。新增 framing tests 未覆盖这两条。由于它们是冻结 transport CR 的明确验收条件，当前仍不能 ACCEPT。

本结论基于源码静态复核。当前环境 `py -3` 不可用，无法独立重跑实现者报告的测试结果。测试结果与 PermissionError 情况按 handoff 中已记录证据引用，不冒充本轮执行结果。

### 本轮材料与授权

重读 `AGENTS.md`、最新 `docs/project/M14A_LOCAL_CONVERSATION_PLAN.md`、proposal、security review、旧 implementation review、implementation handoff，以及 `autonomous_ai/local_conversation.py`、`autonomous_ai/dashboard.py`、`autonomous_ai/__main__.py`、`tests/test_local_conversation.py`、`tests/test_dashboard.py`。工作区原有大量其他修改/未跟踪文件均保留。本轮只更新本文档，不修改实现、测试、契约或公共接口。

### 旧 REJECT 项复核

| 旧 blocker | 当前判断 | 源码/测试证据 |
|---|---|---|
| 5 秒 request timer 影响既有 Dashboard handler | **关闭** | `DashboardHandler.handle()` 对每次单请求调用 `handle_one_request()` 前启用读取 timer，并在 finally 撤销；`parse_request()` 在 header 读完后立即撤销；conversation body 在 `_read_conversation_json()` 独立启用/撤销 timer。现有应用 handler 与 response write 不在读取 timer 内。`test_slow_conversation_header_closes_but_slow_legacy_handler_completes` 检查慢 conversation header/body 关闭和 >5 秒 legacy handler 成功返回。 |
| header 上限在标准库解析后执行 | **关闭** | 覆写的 `parse_request()` 先以 `readline(2049)` 接收每行，在 buffer 加入前检查单行 <=2048、最多32行、总量 <=8192、CRLF/字段名/控制字符与 obs-fold；全部符合后才把 bounded block 放入 `BytesIO` 交给 `super().parse_request()`。`test_raw_request_line_and_header_limits_precede_header_parser` 覆盖超长 request line、超长 header、33 headers、总量超限及固定错误不回显。slow-header 原始 socket 用例覆盖整体 deadline。 |
| worker 完成与 cancel 竞态造成 active gate 卡死 | **关闭** | `cancel()` 在 service lock 中检查 `worker_alive`；若 worker 已退出则立即清除 `_active` 和 pending response，cancel 胜出且不发布；若 worker 尚活则由 worker finally 清理。`publish_turn()` 对 cancelled receipt 不发布。`test_cancel_after_worker_exit_discards_pending_result_and_recovers` 与 `test_deadline_wait_boundary_prefers_worker_completion_under_lock` 覆盖取消交错与 deadline 边界。 |
| raw socket 相对旧 `http.client` 的契约偏离 | **关闭（由 CR 替代）** | 最新 plan §3/§11.2/§13 与 proposal Transport CR 明确批准 direct raw-socket HTTP/1.1；旧审查中的 `http.client` 要求是被修订的历史契约，不能继续作为 blocker。 |

### 当前 transport CR 检查

实现使用固定字面 loopback IPv4/IPv6 socket，connect 后在发送 prompt 前比对 peer；固定 POST 路径/Host/headers；没有 proxy/opener、DNS、redirect、重试、API key 或 cloud fallback。socket 在 finally 关闭。总 deadline 被传入 connect/send/header/body 与 decode 检查；headers/body 有总字节上限。状态只接受 HTTP/1.1 200；解析会拒绝重复 header、Transfer-Encoding、upgrade、obs-fold、控制字符、非唯一/非十进制/过大 Content-Length、错误 Content-Type，并读取恰好声明长度的 body。

但与 plan §3/§11.2 和 proposal Transport CR 对照，以下要求还未满足：

1. **状态行/每个 header 的逐行先验上限未执行。** 当前先把 `_socket_recv(..., 2048)` 块追加至 `header`，找到整个 `\r\n\r\n` 后才 `split()` 并检查每行 `<=2048`。状态行允许到 2048，而 CR 要求 `<=256`；某个 header 行也可能在 buffer 中增长到总头部上限后才拒绝。整体 `16,384` 上限同样在完整/超长 chunk 已分配后才检查，最多可超出一次 recv 的量。需增量扫描接收块中的 CRLF，按当前行剩余额度收取/扩展，遇到行或总额超限立即关闭，不能先攒完整 header 再判断。
2. **body 后没有验证 EOF。** 当前读足 Content-Length 后立即 JSON decode/返回；若同一 `recv` 已带入超出长度字节会拒绝，但 body 恰好结束而额外字节稍后到达时不会读取 EOF，也不会发现多余字节。CR 明确要求精确 body 后等待 EOF、拒绝任何额外字节和截断数据，且该等待受同一 45 秒绝对 deadline 限制。需要增加分片发送额外字节、及时 EOF、EOF 超时/连接保持打开、截断 body 等 raw socket fixtures。
3. **新增 framing 测试有覆盖但未完整对应矩阵。** `test_transport_rejects_ambiguous_or_malformed_http_framing` 覆盖重复 Content-Length、TE+CL/TE、obs-fold、错误字段名/控制字符、100/101、HTTP/1.0、非法/超大 length 与错误版本；另外有 redirect、peer mismatch、slow header/body 与 deadline 测试。尚未看到状态行 256-byte 上限先验测试、header line/total 在 buffer 扩展前拒绝的增长探针、exact body 后分片 extra-byte/EOF 矩阵、无长度/多余字节/Content-Length 合法但 EOF 缺失等全部情形的直接测试。源码缺口本身足以阻断接受。

另需注意真实 llama endpoint 的 Content-Length + close 兼容性仍是部署/live smoke 条件。实现 handoff 明确未连接真实服务；这不否认当前合成 fixture 结果，但不能据此宣称生产模型兼容或部署批准。

### 其余集成与安全边界

- `__main__.py` 显式创建 `LiteralLoopbackAdapter(host="127.0.0.1", port=8080, model_selector="local-model", public_model_id="local-model")`；未把通用 Settings.model_url/API key/云路径接入 conversation。
- 对话 payload 在最终 `ensure_ascii=False` JSON UTF-8 body 上做 32 KiB 测量；文本/响应受限；UI 采用文本节点；服务不导入公共 model/runtime/禁止模块。
- HTTP 路由仍执行精确 Host/token/Origin/query/OPTIONS 和重复关键 header 拒绝；16 个 handler 在建线程前限流，固定错误/日志策略保持。
- lifecycle SQLite admission 与 response publication 共同排序、非合作 adapter gate、RAM-only receipt/transcript 等核心控制源码路径未发现本轮新增的直接反例。
- 全量 handoff 中 `HTTPError 503` ResourceWarning 仍待 Module 02/model-health owner 处理；conversation raw-socket 路径自己在 finally 关闭 socket。它不构成本轮已证明的 conversation data exposure，但全量 suite 尚非全绿/无警告基线，应保留披露并另行关闭。

### 测试证据与本轮验证

- implementation handoff 报告：`py -3 -W error::ResourceWarning -m unittest tests.test_local_conversation tests.test_dashboard` **41/41 passed**（M14A focused 无 ResourceWarning）。
- implementation handoff 报告：`py -3 -m unittest discover -s tests` **281 run / 279 passed / 2 failed**；两个失败为 `test_autonomy_cli_literal_recovery` 的子进程 PermissionError（model_guardian/supervisor），随后准确两个用例单独重跑 **2/2 passed**。全量结果仍是 279/281，不能改写成全绿；单独重跑通过仅说明失败未复现于单独执行。
- 当前复审尝试 `py -3 -W error::ResourceWarning -m unittest tests.test_local_conversation tests.test_dashboard`：**未运行**，环境返回 `No installed Python found!`。因此上列为实施 handoff 的历史执行结果，而非本轮重跑。
- 未连接真实 llama/model server；严格 Content-Length+EOF 生产兼容与模型端不记录正文仍未由 live smoke 证明。
- 本轮修改后应执行 `git diff --check`，并对新追加部分检查尾随空白与范围；不运行未授权代码测试。

### 变更记录与后续动作

- 仅更新 `docs/handoffs/m14a-local-conversation-implementation-review.md`，保留上一轮 REJECT 及原始发现作为审计历史；本节明确哪些 blocker 已由新代码/CR 关闭。
- 接口、schema、settings、dependencies 和实现均未修改。没有新增跨模块接口影响。
- **下一步：** 在获授权的 M14A 文件范围内修正增量 response header parser 与 exact EOF 校验，补齐对应 adversarial raw-socket tests；在 Python 可用环境运行 41 个 focused tests 及 targeted matrix。另由 Module 02/model-health owner 单独清理 `HTTPError 503` warning；记录/复核全量 279/281 与两条 PermissionError 重跑，不得将其报告为全绿。真实模型 Content-Length/close 行为和服务端日志要求需 live smoke/部署验收。
- ACCEPT/REJECT 均不等于部署批准；本轮 REJECT 仅表示严格 transport CR 仍未实现闭环。

### 可保存摘要

旧 REJECT 的三项实现 blocker（timer 作用域、Dashboard header 解析前限额、worker-return/cancel race）均已关闭，且有针对性测试。raw-socket transport CR 已正式取代旧 `http.client` 约束，因此 transport 类型不再是偏差；但当前 parser 在完整头部缓冲后才校验行长，且读取 Content-Length 后不验证 EOF/异步多余字节，违反新 CR 的逐行预限与 exact body+EOF 条件，因此本轮仍 **REJECT**。41/41 focused、279/281 full、PermissionError 两例单跑 2/2 均为 implementation handoff 报告；本轮 Python 命令因无已安装 Python 未能复跑。只更新本文档；真实模型 live smoke 和 HTTPError ResourceWarning 仍待处理。

## 第三轮：transport CR 关闭后的最终实现复审（2026-11-01）

### 结论

**ACCEPT — 仅接受 M14A-1 合成实现。** Round 2 剩余的逐行预限和 exact body+EOF 两项 blocker 已由当前 raw-socket parser 与新增原始 socket 测试关闭。旧实现审查历史中 Round 1/2 的 REJECT 保留为当时结论；本轮结论取代其作为当前 Module 08 实现审查状态。

此 ACCEPT 只接受当前文件 ceiling 内的 M14A-1 合成实现及其已记录的 synthetic fixture 验收证据。**不批准部署，也不表示真实 llama endpoint、浏览器 UX、模型服务日志策略或生产环境已验证。** 按冻结契约，真实 llama Content-Length/HTTP/1.1/Connection: close 兼容性、模型端不保存 prompt/response、目标浏览器完整 smoke 仍需单独执行与记录。

### Round 2 blocker 复核

对照最新 plan §3/§11.2、proposal Transport CR、`autonomous_ai/local_conversation.py` 和新增 `tests/test_local_conversation.py` 用例：

1. **状态行/header 增量预限：关闭。** `_read_response_headers()` 每次读取不超过 `min(2048, 16384-total)`；读取到的 scratch 最多 2 KiB，按字节处理，在 append 到行缓冲前执行总量及逐行限额。Status line 上限 256 bytes，header 行上限 2048 bytes，header 最多 64 个，总 wire header 区（status、字段、终止空行）最多 16,384 bytes。达到 64 字段后只接受终止 CRLF，第 65 字段第一个非 CR 字节即拒绝。字段名/值、控制字符、obs-fold、重复 header 均在写入已解析字段字典前验证。新增 `test_response_line_and_header_limits_are_checked_incrementally` 分片发送超长 status/header、65th header 和总量超限数据，不等待对端提供行结束符/最终空行，并检查对端在 deadline 前被关闭。
2. **Content-Length exact read + EOF：关闭。** adapter 先按唯一、有限位数的十进制 Content-Length 读取精确 body；header recv 带入的 body prefix 若超过长度即拒绝。随后 `_socket_expect_eof()` 在同一 `deadline_monotonic` 下等待连接关闭，最多受 5 秒单次 read cap 限制；EOF 才继续解析，任何迟到字节均返回 `model_unavailable`，未 EOF 则 deadline 返回 timeout。socket 在 `finally` 关闭。`test_transport_requires_exact_body_then_eof` 覆盖成功 EOF、立即 extra byte、延迟分片额外 bytes、未 EOF 超时和截断 body。
3. **CR 其他 framing 约束：源码/测试相符。** 固定 HTTP/1.1 单请求，peer 在 prompt 发送前精确匹配批准地址；不使用代理/DNS/redirect/retry/API key/cloud fallback。状态语法只接受规定格式的 HTTP/1.1 200；唯一 CL、<=256 KiB、JSON Content-Type、Connection: close 必需；拒绝 1xx/upgrade、重复任意 header、TE/TE+CL/chunked/Trailer、畸形字段、控制字符、obs-fold、缺失或非法 CL。请求/响应连接都会关闭；总 45 秒 deadline 沿 connect/send/header/body/EOF/decode 传播。相应 raw socket fixture 覆盖代理环境无效、redirect、peer mismatch、慢 header/body、deadline 与多类错误 framing。

### 先前集成 blocker 复核

Round 2 对旧 REJECT 的逐项记录已确认三个问题关闭，本轮再次对照当前文件与测试：

- 读取 timer 不再覆盖 legacy handler 执行时间；conversation body 有独立读取 deadline。`test_slow_conversation_header_closes_but_slow_legacy_handler_completes` 验证慢旧路由可完成；相关 dashboard focused tests 记录通过。
- Dashboard header 在标准库解析前以受限行读取和累积；`test_raw_request_line_and_header_limits_precede_header_parser` 覆盖超长行/字段、header 数/总量超限和拒绝内容不回显。
- cancel 在 worker 已完成但尚未 publish 时于锁内胜出并清除 active/pending；worker 仍活跃时仍由真实退出清理 gate。`test_cancel_after_worker_exit_discards_pending_result_and_recovers` 与 deadline 边界测试覆盖该竞态。
- transport 已依正式 CR 使用 raw socket；不再适用旧 `http.client` 偏差意见。

静态复核还确认 `__main__.py` 只显式注入固定 loopback adapter；新对话没有接入通用 Model/Settings API key/cloud fallback 或禁用模块。会话/receipt 仍在有界 RAM，文本只作纯文本显示，HTTP 授权及 SQLite lifecycle admission/publication 门控未见新增反例。

### 验证证据与限制

- 最新 implementation handoff 记录：`py -3 -W error::ResourceWarning -m unittest tests.test_local_conversation tests.test_dashboard` **43/43 passed**；`py -3 -m unittest tests.test_dashboard` **22/22 passed**。
- 该 handoff 记录：`py -3 -W error::ResourceWarning -m unittest discover -s tests` **285/285 passed**，172.299 秒，exit 0 且无 ResourceWarning；前次两项 `PermissionError` 未复现。故较早 279/281 及旧 `HTTPError 503` warning 作为历史证据保留，但被此较新的全量运行结果取代。
- handoff 同时记录 py_compile、Node `--check`、授权文件 diff/whitespace checks 均通过。以上均明确标记为实施交接/总控独立验证的执行结果，而非本轮亲自运行。
- 本轮尝试 `py -3 -W error::ResourceWarning -m unittest tests.test_local_conversation tests.test_dashboard`，环境回应 `No installed Python found!`，因此无法独立重跑。静态检查了最新 parser、Dashboard timer/header、cancel 实现和对应测试源码。
- 不存在本轮独立 live llama/browser 验收证据；本 ACCEPT 受此边界限制，不得用于声称部署可用。

### 修改与影响

- 本轮只追加 `docs/handoffs/m14a-local-conversation-implementation-review.md`，保留前两轮正文和历史结论。
- 未修改实现、测试、plan/proposal、公共接口、schema、settings、dependencies 或其他模块；没有新增跨模块影响。
- 接口变更：无。待决决定：部署前另行安排并记录真实模型与目标浏览器 live smoke、模型端日志/crash collection 配置确认；这不影响本轮仅针对 synthetic implementation 的接受结论。
- 修改后执行 `git diff --check` 和本 handoff 行尾空白检查；确认仅授权 handoff 改动。Git 对若干预先存在文件发出 LF→CRLF 提示，未报告 whitespace error。

### 下一步

控制器可把 M14A-1 合成实现标记为 Module 08 implementation review accepted。若要部署，另行完成真实 endpoint 的唯一 Content-Length、HTTP/1.1 Connection: close 与 EOF 行为 smoke、目标浏览器完整 UX/auth 测试，并确认模型端 prompt/response 日志与 crash collection 已禁用；记录应明确其与本轮 synthetic acceptance 的区别。

### 可保存摘要

Round 3 **ACCEPT（仅 M14A-1 合成实现）**。Round 2 raw transport 的两个 blocker 已关闭：response status/header 在逐字节进入受限行 buffer 前检查 256/2048/64/16KiB 上限；body 按唯一 CL exact-read 后同一 deadline 等待 EOF，拒绝额外字节、截断和 EOF timeout。对应新增 adversarial socket tests 与旧 timer/header/cancel 用例均存在。实现 handoff 报告 focused 43/43、Dashboard 22/22、全量 285/285（ResourceWarning-as-error、无 warning），本轮因没有 Python 未能重跑。旧 279/281 与 warning 是历史，最新全量结果取代。接受不批准部署；真实 llama/browser live smoke 和模型端日志确认仍独立待办。只更新本审查 handoff。
