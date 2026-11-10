# M22 本地模型 HTTP transport handoff

## 目标与范围

为批准的 M22 本地摘要调用验证代理绕过与重定向拒绝行为。此次仅变更 `tests/test_models.py` 与本 handoff；`autonomous_ai/models.py` 中的 `local_only` opener 实现经检查已满足要求，无需修改。未触及其他代码模块。

## 行为与证据

- `OpenAICompatibleModel(..., local_only=True)` 创建使用空 `ProxyHandler({})` 的 opener，因此本次测试设置的 `HTTP_PROXY`、`HTTPS_PROXY`、`ALL_PROXY` 及对应小写变量不会把 loopback 请求转发给代理。
- `_NoModelRedirect` 拒绝 HTTP 重定向。测试启动临时本机 HTTP server，令首个 `/v1/chat/completions` POST 返回指向非本机地址的 302，验证 server 只收到该一次请求；不会向重定向目标发出第二次请求。
- 请求体确实含测试专用 prompt 标记以确认 fixture；断言异常文本不含该标记或重定向 URL，测试输出也不打印请求体。
- 默认适配器仍保留 `_local_opener is None`，并通过 `autonomous_ai.models.urlopen` 发出请求；没有把局部代理/重定向策略应用到普通默认路径。
- 现有 `models.py` 的 `local_only=True` 还限制 scheme 为 HTTP、hostname 为字面量 `127.0.0.1` 或 `::1`，拒绝用户信息、query/fragment 及非标准 endpoint path；本任务未改变这些校验。

## 修改文件

- `tests/test_models.py`：新增本地代理绕过 + 302 拒绝及正文不泄露的真实 loopback 行为测试；新增默认 `urlopen` 行为对照测试。
- `docs/handoffs/m22-local-model-transport.md`：记录范围、接口影响、验证和后续建议。
- `autonomous_ai/models.py`：已检查但未修改。

## 接口与跨模块影响

- 没有接口变化。`OpenAICompatibleModel` 的构造参数与错误类型保持不变。
- 测试使用临时 loopback HTTP server，不启动生产服务、不请求外部地址、不触发模型调用或数据库访问。
- 普通默认适配器行为保持现有 `urlopen` transport；仅调用方显式启用 `local_only` 时使用禁止代理、禁止重定向的 opener。

## 验证

命令：

```powershell
& 'C:\Users\Cypress\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe' -m unittest tests.test_models.ModelContractTests.test_local_adapter_bypasses_proxy_environment_and_refuses_redirect tests.test_models.ModelContractTests.test_default_adapter_keeps_standard_proxy_opener -v
```

结果：2 个焦点测试通过（0.541 秒）。未运行其他测试或生产服务。

## 已知限制与待批准决策

- 本用例证明 HTTP 302 在 HTTP loopback fixture 上被拒绝；没有覆盖其他 redirect status 的矩阵测试。
- 若 controller 希望验证其他标准代理变量（例如 `NO_PROXY`）在更广泛环境中的交互，可另开焦点任务；当前测试覆盖了要求的三种代理变量及小写形式。
- 无待批准的代码或接口决策。

## 建议下一步

由 M22 runtime/workflow controller 审阅该 transport 测试与 handoff；合入前按其要求纳入整体 M22 验收记录。此任务仅完成模型 transport 行为测试，不代表 note-summary workflow 端到端验收。
