# M14A-1 Dashboard 本地对话实现交接

## 目标与范围

按 M14A-1 冻结契约实现 Dashboard 的本机纯文本对话切片。只在当前 autonomy lifecycle 为有效 `run` 时允许新对话；会话、正文、摘要、request digest 与回执仅留在单个 Dashboard 进程的有界 RAM 中。实现没有接入通用 Model、目标、工具、记忆、经验/关系、桌面或云端调用路径。

## 修改文件

- `autonomous_ai/local_conversation.py` — 私有 loopback adapter、RAM transcript/receipt、预算/TTL、非合作 adapter gate、lifecycle admission 与 response publication。
- `autonomous_ai/dashboard.py` — conversation routes、Host/token/Origin 校验、16-handler 上限、请求/响应 deadline 与固定错误/关闭访问日志。
- `autonomous_ai/dashboard_static/index.html`、`app.js`、`style.css` — 纯文本对话界面；`styles.css` 未修改。
- `autonomous_ai/__main__.py` — Dashboard 启动时显式注入获批的专用 adapter；没有改变 `Settings` 或公共 `Model` 语义。
- `tests/test_local_conversation.py`、`tests/test_dashboard.py` — fake adapter、SQLite 生命周期、transport、HTTP、XSS、预算、竞态与资源边界覆盖。
- `docs/handoffs/m14a-local-conversation-implementation.md` — 本交接记录。

本次没有修改 `contracts.py`、`models.py`、`store.py`、schema/event、`config.py`、`INTERFACES.md` 或其他模块。工作区在本任务开始前已经包含大量其他未提交/未跟踪文件；均保留未整理。

## 实现接口与行为

启动注入固定使用 `127.0.0.1:8080`、`POST /v1/chat/completions`、私有 selector `local-model` 和公开 `model_id=local-model`。不读取代理环境变量，不做 hostname/DNS 解析，不发 API key、不跟随 redirect、不重试、不回退云端。连接后先验证 socket peer，再发送 prompt。HTTP status/header/body、JSON 深度/节点数、请求 wire body 和文本均有硬上限；生成使用 45 秒单调 deadline，连接最多 3 秒，每次读最多 5 秒。Peer 检查只确认 loopback 地址，不认证该地址上的进程。

新增固定 routes：

- `GET /api/conversation`：无 query，Host/token 精确校验；Origin 可缺省，否则必须精确同源。正文只在此 transcript response 及当次 turn response 出现。
- `POST /api/conversation/turn`：exact JSON `{session_id, request_id, text}`，必须带 exact Origin。
- `POST /api/conversation/cancel` 与 `/api/conversation/reset`：exact JSON `{session_id, request_id}`，必须带 exact Origin。
- `GET /api/conversation/status`：固定枚举、计数、耗时与公开 model ID，不含 session/request ID 或正文；Origin 可缺省，否则必须同源。
- conversation `OPTIONS`、未知方法、query、错误 Host/token/Origin、重复关键 header/JSON key 均拒绝；不发送 CORS 头。

所有 conversation response 使用 `no-store`、`nosniff`、CSP 与 frame/referrer 保护头。HTTP handler 在创建线程前受 16 个并发槽限制；请求行最多 2048 字节，header 在交给标准库解析前逐行限制为最多 32 行、总计 8192 字节、单行 2048 字节，行/header 总读取最多 5 秒；body 最多 5 秒，response socket write 以非阻塞写限制在 5 秒。请求读取 deadline 在解析后立即撤销，不覆盖旧 Dashboard handler 执行时间。HTTP/access log 和异常 traceback 均关闭，避免路径、token、正文或解析片段进入日志。

对话只在 SQLite `BEGIN IMMEDIATE` 事务读取 `autonomy:control`、`autonomy:run`、`autonomy:lease`。准入要求 control=`run`、run=`running`、run/lease owner 与 run ID 匹配且 lease 未过期。生成期间每 100ms 复核 control epoch；lease 同 owner 续租不导致误取消。发布前再次取得共同写排序事务并核验 epoch/run/owner/lease，事务与服务 gate 一直持有到有界完整 response write 结束。失败时不留下 turn/成功回执；无法确定 lifecycle/DB 状态时 fail closed。对话不会写 lifecycle state 或 event。

进程内最多一个 adapter call，不排队。45 秒 handler deadline、cancel、pause、stop、TTL 都不会假装终止同步 adapter；真实调用退出前保留 active owner/gate，超时后服务不可用。cancel 与 worker 退出在 service lock 下线性化：worker 尚存活时由 worker finally 清理；worker 已结束但尚未发布时 cancel 立即清除 active/pending，取消的结果不能发布。deadline 边缘会在锁内复核 worker completion；thread start 失败会释放 reservation 并写 cancelled receipt。暂停保留 transcript；stop/TTL/reset/进程关闭会清理并轮换 session。每 session 最多 12 个成功 turn、36 个 turn receipt（12 success + 24 non-success）；进程最多 6 次生成/滚动 60 秒、3 次 reset/滚动 10 分钟。预算跨 reset/session 保留。UI 只以 `textContent` 显示用户/模型文本，不用 HTML/Markdown/linkify，也不使用 browser storage。

当前 adapter 使用 proposal Transport CR 批准的私有 direct raw-socket HTTP/1.1 实现。response parser 对状态行/header 逐字节先验限长，增量 buffer 同时受行长、64 header 与 16 KiB 总量上限；Content-Length body 精确读满后，在同一绝对 deadline 下持续等待 EOF，任何额外字节或 EOF 超时均拒绝。本轮补上 Round 2 REJECT 指出的两个 transport blocker；实现仍交由 Module 08 复审，本 handoff 不声明 ACCEPT。

## 接口与跨模块影响

没有公共接口、settings、数据库 schema、event 格式或依赖变化。Dashboard 仅通过私有、线程安全 SQLite connection 读取既有 lifecycle 状态；事务不写数据。`__main__` 显式构建 adapter，不把通用 `Settings.model_url`、API key 或云配置视为 M14A 批准。

部署契约要求一个 Dashboard 实例服务同一安装/批准模型；本实现没有创建跨 Dashboard 进程的模型锁或 OS 单实例门闩。请勿并行启动第二个 Dashboard。`:memory:` 数据库因新 SQLite connection 无法共享 lifecycle 状态而拒绝启用对话。

## 实际验证

- 上一轮 `py -3 -W error::ResourceWarning -m unittest tests.test_local_conversation tests.test_dashboard` — **41/41 passed**；见本轮 follow-up 验证。
- 上一轮 `py -3 -m unittest tests.test_dashboard` — **22/22 passed**；本轮也单独重跑 Dashboard tests，结果见下方 Round 2 follow-up。
- 上一轮 `py -3 -m unittest discover -s tests` — **281 tests run, 279 passed, 2 failed**，169.750 秒。失败是既有 `test_autonomy_cli_literal_recovery` 子进程的 `PermissionError`（model_guardian/supervisor），不涉及授权文件；随后单独重跑这两个用例 **2/2 passed**。另有一条既有、非失败的 `HTTPError 503` `ResourceWarning`（Module 02/model-health 路径）。全量 suite 未全绿。
- `py -3 -m py_compile autonomous_ai/local_conversation.py autonomous_ai/dashboard.py autonomous_ai/__main__.py tests/test_local_conversation.py tests/test_dashboard.py` — 通过。
- `node --check autonomous_ai/dashboard_static/app.js` — 通过。
- `git diff --check` — exit 0；Git 对现有工作区文件提示 LF→CRLF 转换，不是 whitespace error。授权文件 trailing-whitespace scan 无结果。

测试为本机合成 fixture/fake adapter，不是目标浏览器完整验收，也没有连接真实 llama/model server 或部署。没有声称真实模型、模型端日志策略或部署已验证。

## 已知风险与限制

- 生产 adapter 固定在 loopback 8080 与 selector `local-model`；需在目标环境确认本机服务确实提供兼容 endpoint，并由部署方关闭 prompt/response 日志及 crash collection。尚未进行 live smoke。
- 已声明的威胁模型排除同一 Windows 用户权限下恶意本机进程；该进程可伪造 loopback 服务或读取 Dashboard token。Peer check 不验证服务进程身份。
- 本机 Python 字符串副本、GC、pagefile 与 crash dump 不承诺安全擦除。
- 多 Dashboard 进程共享同一本机模型会有独立 RAM gate/预算；单实例是必须遵守的部署约束，不是由 OS 门闩强制保证。
- 上一轮全量回归有两项既有 autonomy CLI 子进程 `PermissionError` 失败，单独重跑通过但不等于全量全绿；另有未关闭 `HTTPError 503` 的 `ResourceWarning`。本轮没有重跑全量 suite。

## 待处理与下一步

下一步由 Module 08 按 proposal Transport CR 复审逐行预限、精确 body+EOF 和新增 adversarial socket tests；当前不声明实现 ACCEPT。另将既有全量回归的 `HTTPError 503` ResourceWarning 交由 Module 02/model-health owner 在其授权范围修复。之后才考虑在模型端日志已关闭、固定服务端点已确认的条件下另行执行目标模型/浏览器 live smoke。live smoke 结果应单独记录；目前仅报告“合成测试通过”。

## Round 2 REJECT transport blocker follow-up

- **范围：** 仅修改 `autonomous_ai/local_conversation.py`、`tests/test_local_conversation.py` 和本 handoff；未改 plan/proposal、公共接口、Dashboard 或其他模块。
- **逐行预限：** `_read_response_headers()` 每次 `recv` 长度不超过 `min(2048, 16384-total)`。返回 scratch chunk 最大 2 KiB；每个字节在 `line.append()` 前检查 status 行 256 字节、header 行 2048 字节和总量 16384 字节。status/header 在解析完成前只保留单行 buffer；完成的 header 必须通过字段语法检查才进入字典。64 个 header 后只允许终止 CRLF，65th 字段首字节即拒绝。总量包括 status、headers 和末尾空行。故可变 parser storage 被限制在最多 2 KiB scratch、单行最多 2 KiB、最多 64 个已验证字段且 wire 总量不超过 16 KiB；没有先扩展任意大响应 chunk 再扫描 CRLF 的路径。
- **Body/EOF：** 读 body 时 recv 上限是剩余 Content-Length，header recv 后带入的 body prefix 也先与 Content-Length 比较。精确读满后 `_socket_expect_eof()` 在共同 `deadline_monotonic` 和单次读取最多 5 秒限制内等待 socket readability，再 `recv(1)`；EOF 成功，任何 byte 立即 `model_unavailable`，等不到 EOF 则 deadline 错误。adapter 的 `finally` 始终关闭 socket。
- **测试：** 新增分片发送的超长 status/header（不发送行终止符）、65th header 开始处拒绝、16 KiB 总量超限（不发送最终空行）；限额探针要求早于 2 秒 deadline 关闭。补严格 status syntax、缺 CL；新增正常 EOF、body 后立即额外 byte、延迟分片额外 bytes、body 截断及连接不 EOF 到 deadline。
- **本轮验证：** `py -3 -W error::ResourceWarning -m unittest tests.test_local_conversation tests.test_dashboard` **43/43 passed**，30.250 秒；M14A focused 无 ResourceWarning。Transport targeted matrix **4/4 passed**，增量限额探针重跑 **1/1 passed**。Dashboard 单测 **22/22 passed**，25.504 秒。`py_compile`、Node `--check`、`git diff --check` 和授权文件 trailing-whitespace scan 均通过。LF→CRLF Git 提示来自既有工作区文件。
- **全量回归：** 本轮未重跑；上一轮 279/281 与两条单测重跑结果仅作历史记录，不能证明本轮全量代码通过。全量运行中的 `HTTPError 503` warning 仍在既有 Module 02/model-health 范围。
- **后续：** 将此实现与测试交回 Module 08 复审；不自行宣布 ACCEPT。固定 loopback、无代理/DNS/retry/API key/cloud fallback 等边界保持不变。

## 控制器独立验证补记

总控在上述 follow-up 后对同一工作区独立复核，结果如下；此前 281/279+2 failures 是历史执行记录，本次新全量结果取代其作为当前验证结论，但历史失败仍保留：

- `py -3 -W error::ResourceWarning -m unittest tests.test_local_conversation tests.test_dashboard` — **43/43 passed**，30.044 秒。
- `py -3 -m unittest tests.test_dashboard` — **22/22 passed**，25.421 秒。
- `py_compile`、`node --check`、限定文件 `git diff --check` — 全部通过；仅有 Git LF/CRLF 转换提示。
- `py -3 -W error::ResourceWarning -m unittest discover -s tests` — **285/285 passed**，172.299 秒，exit 0，无 ResourceWarning。前次记录的两项 autonomy CLI PermissionError 本次未复现。

本补记只记录控制器验证证据；未修改实现、测试、接口或契约，也不构成 Module 08 ACCEPT 或部署批准。
