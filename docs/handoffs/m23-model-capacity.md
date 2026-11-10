# M23 本地模型容量与摘要质量核对

日期：2026-11-03

## 范围

按 M23 批准，仅使用合成文本、loopback 服务及只读代码检查。没有读取或发送真实用户文件；没有改 runner、接口、配置或生产数据库。唯一新增文件为本 handoff。

## 当前本机服务

- `GET http://127.0.0.1:8080/health`：HTTP 200，`{"status":"ok"}`。
- `GET http://127.0.0.1:8080/v1/models`：HTTP 200。返回当前模型 `E:\dsh\local-llm\models\Qwen3-8B-Q4_K_M.gguf`，`n_ctx=8192`、`n_ctx_train=40960`、Q4_K_M、约 8.19B 参数。运行上下文是 8192；训练上下文 40960 不代表当前服务运行时上下文。
- 服务能力字段为 `completion`。本地 OpenAI-compatible chat completion 路径本次实测可用。

## 一次合成摘要请求

发出恰好一次 POST 到 `/v1/chat/completions`，无重试，使用 runner 相同的固定 JSON schema、`max_tokens=2048` 及 `chat_template_kwargs.enable_thinking=false`。合成输入是 4 段 Markdown 风格报告，包含 2025-03-04 至 2025-03-18 的 3 分馆/42 志愿者试点、318 次晚间访问、分周数据、$1,260 成本、限制和 2025-04-02 待审议事项，并加有明确标为上下文的合成运营备注。

- 输入大小：1,983 Unicode 字符，1,983 UTF-8 字节（大于批准要求的 1 KiB）。
- 响应：schema 形状有效的 JSON，summary 为 647 字符，与来源不相同。
- 耗时：3.765 秒（客户端 wall-clock）。
- Usage：prompt 480、completion 158、total 638 tokens；服务另报 cached prompt tokens 0。
- `finish_reason=stop`，不是长度截断。
- 事实抽查：日期范围、3 分馆、318 访问、$1,260、4 月 2 日复核日期均命中；“尚未决定将开放时间永久化”的否定限定未命中。因此这是可读的压缩摘要，但本次质量样本漏掉了一项关键状态，不能据此宣称普遍保真。候选仍必须展示全文并由用户审核/编辑。
- 为避免把测试输入或模型正文留在日志/交接中，只记录结构、计数、事实检查布尔值和 usage；没有写入摘要内容。

## runner 当前界限与容量推断

`autonomous_ai/note_workflow_runner.py` 当前请求预算为 `model_timeout=min(45s, configured timeout)`、最大输出 2,048 tokens。批准的来源硬边界是 1–64,000 原始字节且最多 16,000 个解码 Unicode scalar；runner generation 目前检查 `1 <= len(body) <= 16000` 和 UTF-8 bytes `<=64000`，并对输出作相同数量级限制。当前 runtime 模型清单报告 `n_ctx=8192`。

因此来源字符上限不是安全的模型上下文容量承诺：1,983 个 ASCII 字符在这个样本对应 480 prompt tokens，但这不能线性外推到中文、代码、标点或其他文本；16,000 个 Unicode scalar 的输入可能单独就超过 8,192-token 上下文。请求还要容纳固定 system prompt、JSON schema/协议开销与最多 2,048 个输出 tokens。估算时剩给来源的上限至多是 `8192 - 2048 - system/schema/safety margin`，必须按 tokenizer 精确测量，不能按字符数或本次样本比例静默外推。当前交接没有证明最大边界输入可以被此模型接受。

## 给 M23 preflight 的可执行建议

追加核查确认当前 loopback server 提供两个可组合的 tokenizer 辅助接口（只使用合成文本）：

- `POST /apply-template` 请求形状 `{"messages":[{"role":"system","content":"..."},{"role":"user","content":"..."}],"chat_template_kwargs":{"enable_thinking":false}}` 返回 `{"prompt":"...rendered prompt..."}`。合成两条消息实测 HTTP 200、响应 key 为 `prompt`，渲染文本 151 字符。该接口能渲染 chat template，但本次没有证明每一种 runner 运行时参数/模板都完全一致。
- `POST /tokenize` 请求形状 `{"content":"<rendered prompt>","add_special":true}` 返回 `{"tokens":[<integer token ids>]}`。纯合成探测文本返回 28 个整数 token IDs。把与 runner 同形的合成 system prompt、JSON schema 序列化文本及 source 直接拼成一段 `content` 后返回 121 个整数 token IDs；该数是扁平文本 tokenizer 计数，不是 chat-template 之后的精确请求计数。
- `/tokenize` 不接受 `{"content":[messages...]}`（HTTP 400），也不接受 `/v1/tokenize`（HTTP 404）。因此单独 `/tokenize` 不能计量消息边界/template。`/apply-template` 返回 prompt 字符串，可把两者串联：先对与真实请求完全相同的 messages 和 `enable_thinking:false` 调 `/apply-template`，再将返回的 prompt 原样交给 `/tokenize` 取得 input token IDs 数。还需确认线上请求也使用相同模板 kwargs、模板版本和 special-token 处理；不能把 JSON schema 对象假设为模型可见的文本。schema 通常约束 grammar，而不在 messages 中，但必须按实际服务行为验证。

**建议 runtime 接口（供后续审批，不是本次代码修改）：** `preflight_local_chat(*, base_url, system_prompt, user_prompt, chat_template_kwargs, max_output_tokens=2048, safety_margin_tokens=512, context_limit_tokens=8192) -> PreflightResult(prompt_tokens: int, reserved_output_tokens: int, safety_margin_tokens: int, context_limit_tokens: int)`. 它只允许 literal loopback；以与 chat completion 相同的两条 messages 和 template kwargs 调 `/apply-template`，再把渲染结果原样送 `/tokenize` 并数整数 token ID；只有在 `prompt_tokens + 2048 + 512 <= 8192` 时返回允许，否则返回固定 `workflow_context_exceeded`。schema 使用于 response_format/grammar，不计入 chat prompt，除非实际服务测得它也进入 prompt。preflight 请求不得记录 prompt/rendered text/token IDs。

**限制与保守 fallback：** 本次未用 M22 的真实 source（仅合成）串联 `/apply-template`→`/tokenize`，因此还未验证该路径与真实 `/chat/completions` 对同一消息的 token count 相等；两个 helper 请求也不是事务绑定，server/template/model 可能在两次调用间变化。若无法在实现前对同一合成 corpus 校验 `apply-template+tokenize` 与 completion reported prompt usage 的一致性（容差明示），则不要声称精确 preflight：保守以 `prompt_tokens+2048+512<=8192` 作候选门槛仍要先验证 margin 覆盖模板特殊 token；未验证前可执行的 fail-closed fallback 是限制批准源至已真实测过的上界（本次仅 1,983 ASCII 字符/480 prompt tokens 样本，不能直接外推中文），或暂时对来源授权前返回 `workflow_context_preflight_unavailable`，不发模型请求。不得静默截断、云端回退或仅凭 16,000 字符边界放行。

### 同请求 tokenizer/completion 校准（追加授权）

使用同一份非敏感合成 messages 完成 `/apply-template` → `/tokenize` → 恰好一次 `/v1/chat/completions` 校准。source 为 1,115 Unicode 字符/1,115 UTF-8 字节，多段 synthetic Markdown，含试点日期、统计值、明确否定结论、待审议提案；system 内容逐字采用 `note_workflow_runner.py` 固定 M22 指令。schema 是 runner 的 `SUMMARY_SCHEMA`；completion 请求额外携带 `response_format: {type:"json_schema", json_schema:{name:"proposal", strict:true, schema:SUMMARY_SCHEMA}}`、`max_tokens:2048`、`stream:false` 和 `chat_template_kwargs:{enable_thinking:false}`。正文与完整 JSON schema 未记录于 handoff。

1. `POST /apply-template` JSON：`{"messages":[{"role":"system","content":<fixed M22 system>},{"role":"user","content":<synthetic source>}],"chat_template_kwargs":{"enable_thinking":false}}`；读回 `prompt` 字符串（1,483 字符）。
2. `POST /tokenize` JSON：`{"content":<原样 apply-template prompt>,"add_special":false}`；响应 `tokens` 为整数 ID 数组，长度 **309**。这里 `add_special:false` 是关键，因为 chat template 的 rendered prompt 已包含消息边界/结束标记；再次添加 BOS 等 token 会变成不同输入。
3. `POST /v1/chat/completions` 使用上面同一 `messages` 与 kwargs，再带 max output/schema；响应 usage 报 `prompt_tokens=309`、`completion_tokens=174`、`total_tokens=483`，`finish_reason=stop`。客户端推理 wall-clock **4.656 秒**。

对照：`tokenize_count - completion_usage.prompt_tokens = 309 - 309 = 0`。本次该模型、该 chat template、该合成请求形状下，串联计数与服务 usage 精确一致。`response_format` 中 schema 未包含在 messages 中，且此请求的 prompt usage 与只对 rendered messages 计数相同；因此本配置不应把 schema 文本另加进 prompt token 数。2048 是输出预留而非此次实际输出量；512 是建议的额外余量。

**更新后的 preflight 建议：** 可实现 `preflight_local_chat(base_url, messages, chat_template_kwargs, max_output_tokens=2048, safety_margin_tokens=512, context_limit_tokens=8192) -> PreflightResult(prompt_tokens, reserved_output_tokens, safety_margin_tokens, context_limit_tokens)`：loopback-only POST apply-template；对返回 prompt 原样调用 tokenize 且 `add_special:false`；拒绝非 200、错误/缺失 prompt、token ID 非整数列表、模型/模板配置不匹配及 `prompt_tokens + 2048 + 512 > 8192`（`workflow_context_exceeded`），不发 completion。completion 必须继续使用完全相同的 messages、kwargs、model、模板设置；如果 model/template 可以热切换，preflight 后配置指纹变化即 fail closed。保留 512 margin 以容纳服务/请求路径未来的小差异；如果后续校准观察到计数差异大于 512，应停止放行并复审，不要动态放宽。

这是一组单样本合成校准，足以证明当前 endpoint 组合可用且本样本差值为 0，不证明所有 Unicode/模型切换/服务参数下永久一致。应在实现测试中加入中英混合、emoji、代码与边界 prompt fixtures，并在服务能力不符时 fail closed；`/apply-template` 与 `/tokenize` 不是原子调用，需固定 model/template 配置或在 preflight 与 completion 间验证其指纹。

建议固定、可区分的注意状态/错误码：

- `workflow_input_too_large`：现有批准的字节/Unicode scalar硬界超限。
- `workflow_context_exceeded`：preflight 确定超过运行上下文；无模型请求已发出。
- `workflow_model_timeout`：45 秒内未完成。
- `workflow_model_unavailable`：服务不可达、认证/HTTP 非上下文类错误。
- `workflow_output_invalid`：JSON/schema/summary 形状无效。
- `workflow_output_too_large`：输出超过现行 byte/scalar 限制。
- `workflow_generation_interrupted`：生命周期/用户停止或 claim 失效。

当前 runner 将 ModelTimeout 与 ModelUnavailable 都捕获为 `ModelError` 后主要映射到 `workflow_model_unavailable`；需由总控决定是否在后续已批准任务中细分 timeout/context 错误，不能在本容量核对任务直接改代码。

## 验证记录

- 只读：`GET /health`、`GET /v1/models`。
- 一次实际合成请求：`POST /v1/chat/completions`，响应可解析且事实抽查如上；没有第二次模型请求。
- tokenizer helper 实测：loopback `POST /tokenize` 的 `{"content":string,"add_special":true}` 返回整数 `tokens`；messages 数组形状 400、`/v1/tokenize` 404。loopback `POST /apply-template` 使用 synthetic `messages` 与 `chat_template_kwargs.enable_thinking=false` 返回 `prompt` 字符串。追加同请求校准用 `add_special=false`，tokenize count 309 与唯一一次 completion 的 `usage.prompt_tokens=309` 相同，差值 0。
- 代码检查：`note_workflow_runner.py` 的 `SUMMARY_SCHEMA`、input/output 长度检查、45 秒 timeout 与 `max_output_tokens=2048`；`models.py` 的 local-only opener/错误映射。
- 未运行测试套件；未启动或重启服务；未触碰生产数据、真实文件或其他配置。

## 影响与下一步

- 改动：仅新增 `docs/handoffs/m23-model-capacity.md`；没有接口/跨模块代码影响。
- 已知限制：校准覆盖一个 1,115 字符合成输入；尚未证明 16,000 字符边界、中英混合/emoji/代码、高负载 timeout 或热切换 model/template。原摘要样本仍有关键否定限定遗漏。
- 待批准决定：是否授权实现 loopback `preflight_local_chat` helper 与 `workflow_context_exceeded` 等错误码；当前已得到单样本计数差值 0，但完整稳健性仍需焦点测试/配置指纹。
- 下一步：总控基于差值 0 和限制决定是否授权 tokenizer preflight 实现；真实文件的读取/传输仍须 M23 明确用户逐次确认。

## M23 local-only preflight seam（04 实现交接）

总控已批准并实现以下独立 helper，供 02 在 source authorization/reverify 与现有 model lease guard 之后调用：

```python
preflight_local_model_request(
    *, base_url: str, model_name: str, request: ModelRequest,
    runtime_context_tokens: int,
    max_output_tokens: int = 2048,
    safety_margin_tokens: int = 512,
) -> int  # rendered prompt token count
```

定义于 `autonomous_ai/models.py`。只接受 literal IPv4/IPv6 loopback HTTP base URL（可为 `/v1`），使用 `ProxyHandler({})` 与 `_NoModelRedirect` opener。先 GET `/v1/models`，要求恰好一个模型 entry 的 id/name/model/aliases 精确匹配 `model_name`，并且 `architecture.n_ctx` 或 `meta.n_ctx` 是整数且等于调用方的 `runtime_context_tokens`。随后 POST `/apply-template`，传入 request 的同一 system/user messages 和固定 `chat_template_kwargs: {"enable_thinking": false}`；对返回 `prompt` 原样 POST `/tokenize`，参数 `add_special:false`；核验返回是整数 token ID 数组后仅返回其长度。响应体上限 4 MiB；不记录或返回 source、rendered prompt、token IDs。

固定 body-free exceptions：

- `LocalModelContextExceeded.code == "workflow_context_exceeded"`：计数可信，且 `prompt_tokens + max_output_tokens + safety_margin_tokens > runtime_context_tokens`。
- `LocalModelPreflightUnavailable.code == "workflow_context_preflight_unavailable"`：非法/非 loopback URL、model/context identity 不匹配、redirect、HTTP/JSON/schema/transport error 或其他不确定状态。错误消息不含原始 exception、URL、正文或响应内容。

只有 helper 成功返回时才允许发 completion。M23 调用方应在同一授权与 lease guard scope 中用真正的 completion `ModelRequest` 调用，并保持 model/template setting 不变；M22 note source 不调用此 helper，旧路径不变。helper 不获取 lease、不验证用户授权，也不发模型 completion。

实现与焦点验证：`tests/test_models.py` 新增三项合成测试，覆盖三个 endpoint 的 GET/POST 顺序、代理变量旁路、固定 template kwargs、`add_special:false`、token count、预算超限、模型身份不匹配在 tokenize 前拒绝、非 loopback endpoint 拒绝。实际命令 `python -m unittest tests.test_models.ModelContractTests.test_local_preflight_renders_and_counts_loopback_prompt_without_proxy tests.test_models.ModelContractTests.test_local_preflight_fails_closed_for_over_budget_and_bad_identity tests.test_models.ModelContractTests.test_local_preflight_rejects_non_loopback_endpoint -v`：3 passed。`python -m py_compile autonomous_ai/models.py tests/test_models.py` 与 `git diff --check` 均通过。未运行完整套件/真实服务；未改 runner、Dashboard、03 数据层或生产 DB。

风险：`/v1/models`、`/apply-template`、`/tokenize` 是分开的 loopback 请求。helper 在本次调用读取 identity/context 并对 prompt 计数，但若 server 在 helper 返回后到 completion 前热切模型/模板，仍存在 TOCTOU。02 应保持配置稳定并在调用边界 fail closed。当前 helper 只校验运行 `n_ctx` 与 caller 提供值相同，server 不暴露可信的不可变 generation ID；该稳定性由调用方持有的 local-model lease/服务生命周期承担。

## 总控复核后的身份/context 修正

总控对接本机 DSH 时发现配置 model alias 为 `Qwen3-8B-Q4_K_M.gguf`，但 live `/v1/models` 唯一 entry 的 `id`/alias 是绝对路径 `E:\dsh\local-llm\models\Qwen3-8B-Q4_K_M.gguf`，`name`/`model` 为 null，`meta.n_ctx=8192`。helper 已允许该**唯一模型 entry** 的 `id` 或 alias basename 与配置值完全相等；只按 `/`、`\` 取 basename，不接受任意 suffix match，仍拒绝没有或有多个 identity match 的情况。

总控进一步明确 production configuration 没有配置 `n_ctx`，因此最终 helper 签名为：

```python
preflight_local_model_request(
    *, base_url: str, model_name: str, request: ModelRequest,
    runtime_context_tokens: int | None = None,
    max_output_tokens: int = 2048,
    safety_margin_tokens: int = 512,
) -> int
```

`runtime_context_tokens=None` 时，helper 从唯一匹配模型的当前 `/v1/models` entry 读取 `architecture.n_ctx`，若无则读取 `meta.n_ctx`；必须是正整数，作为本次 budget 的唯一 context 上限。可选非-None 参数只作 strict equality assertion；不相等 fail closed。身份/context missing、malformed、ambiguous 均为 `workflow_context_preflight_unavailable`。预算判定始终按 `prompt_tokens + max_output_tokens + safety_margin_tokens <= live_n_ctx`。

basename 专项焦点测试模拟真实 response 形状（id/alias 是 Windows absolute path、name/model 为 null、`meta.n_ctx=8192`），传 `runtime_context_tokens=None` 并成功；原有错误/预算测试仍覆盖 identity mismatch 与 fail-closed。四项焦点测试结果 4 passed；语法检查与限定路径 `git diff --check` 通过。

修正后在当前 live loopback server 使用纯合成 `ModelRequest` 且 `runtime_context_tokens=None` 再跑 helper 成功：`prompt_tokens=2910`，由 `/v1/models` 读取 `n_ctx=8192`，预算 `2910+2048+512=5470`，可放行。只输出 token 数和预算元数据，不记录 prompt、token IDs 或响应正文；没有发 completion。测试/语法命令：

```powershell
python -m unittest tests.test_models.ModelContractTests.test_local_preflight_accepts_unique_model_path_basename_alias tests.test_models.ModelContractTests.test_local_preflight_renders_and_counts_loopback_prompt_without_proxy tests.test_models.ModelContractTests.test_local_preflight_fails_closed_for_over_budget_and_bad_identity tests.test_models.ModelContractTests.test_local_preflight_rejects_non_loopback_endpoint -v
python -m py_compile autonomous_ai/models.py tests/test_models.py
git diff --check -- autonomous_ai/models.py tests/test_models.py docs/handoffs/m23-model-capacity.md
```
