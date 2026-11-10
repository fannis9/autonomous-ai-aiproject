# HTTPError 503 ResourceWarning 定位交接

## 目标与范围

定位全量回归报告中的未关闭 `HTTPError` 响应资源，并在获得总控动态复现证据后按最小范围修复。修复只关闭错误响应、不读取错误 body，不改变公共 Model/health contract、固定错误文本或返回码。

## 修改文件

- `autonomous_ai/models.py` — 关闭 HTTP 503 `HTTPError` 的真实 response fp，并在异常处理块退出后映射错误，避免保留 HTTPError context/cause。
- `autonomous_ai/model_health.py` — 关闭 HTTP status `HTTPError` 的真实 response fp。
- `tests/test_models.py` — 新增本地 HTTP 503 + 可观察真实 fp close 回归测试。
- `tests/test_model_health.py` — 新增本地 HTTP 503 + 可观察真实 fp close 回归测试。
- `docs/handoffs/http-error-resource-cleanup.md` — 本 handoff 和复跑记录。

## 接口变化

无公共接口变化。`OpenAICompatibleModel` 仍映射成原有 `ModelUnavailable("model endpoint returned HTTP <status>")`，`HTTPModelHealthProbe` 仍返回 `(False, "http_<status>")`。没有修改 Dashboard/M14A 文件或 CLI。

## 动态定位尝试与证据

- 执行 `Get-Command py,python,python3 -ErrorAction SilentlyContinue`：只找到 Windows Python Launcher `py.exe`，没有 `python` 或 `python3` 可执行文件。
- 执行 `py -3 -W error::ResourceWarning -m unittest tests.test_models.ModelContractTests.test_openai_compatible_adapter_maps_http_failure -v`、`py -3 -W error::ResourceWarning -m unittest tests.test_model_health -v`、`py -3 -W error::ResourceWarning -m unittest tests.test_models tests.test_model_health -v`：三条命令均以 exit 1 结束并报告 `No installed Python found!`；unittest 没有启动。
- 检查了候选的常见 Python 安装和工作区虚拟环境路径，并用 `where.exe python` 搜索；没有找到可运行的解释器。
- 静态定位：`models.py:84-85` 捕获 `HTTPError` 并把异常设为 `ModelUnavailable` 的 cause，没有显式 `close()`；`model_health.py:45-46` 捕获后返回 `http_<code>`，也没有显式 `close()`。urllib 成功响应路径有 context manager，但 `HTTPError` 是在 `urlopen` 调用抛出、没有进入该 `with` body 的异常响应对象。
- 修复前的 `tests/test_models.py` 503 fixture 在 `HTTPError(..., fp=None)` 上 mock `urlopen` 抛错，不带真实响应文件对象；修复前的 `tests/test_model_health.py` 没有真实 503 响应 fixture。它们不能证明是否存在 ResourceWarning，也不能区分 warning 来源。

在总控提供动态证据前，这些只建立了“代码路径可能漏关”的静态线索，不作为 warning 来源确认；当时没有按猜测改动或补造测试。

### 总控动态证据与修复（2026-11-01）

- 总控使用 Python 3.15 执行 `py -3 -W error::ResourceWarning -m unittest tests.test_models.ModelContractTests.test_openai_compatible_adapter_maps_http_failure -v`。unittest 表面结果为 OK，但析构阶段报告 `ResourceWarning: Implicitly cleaning up <HTTPError 503: 'unavailable'>`，确认 `models.py` 的真实 urllib error response 未关闭。
- 总控运行 `tests.test_model_health` 的既有 4 项均通过；既有测试没有真实 HTTPError fp，因此它们不能排除同类资源泄漏。依据本次明确授权，对 `model_health.py` 的同构分支也做最小关闭修复，并为其增加真实本地 503 fixture。
- `models.py` 与 `model_health.py` 的 HTTPError handler 现在只保存 status code，若 `fp` 存在就调用 `close()`，不读取 body。关闭错误不改变原固定错误映射。模型 handler 在离开 `except HTTPError` 后才抛原有文本的 `ModelUnavailable`，新增测试同时断言 `__cause__` 和 `__context__` 均为空。
- 两个测试分别启动真实 loopback HTTP 服务器返回 503 和非空响应 body；包装真实 `urlopen` 仅捕获实际 `HTTPError`/fp，断言调用后实际 fp 与 `HTTPError.fp` 均已关闭，同时检查 model 错误字符串或 health 固定码不变。测试未在本线程运行。

### 环境复查（修复前，2026-11-01）

- 按 Module 02 新任务再次读取本 handoff、`models.py`、`model_health.py`、`tests/test_models.py`、`tests/test_model_health.py` 和 `AGENTS.md`，并复核相关文件的工作区状态。
- 再次确认 `Get-Command py,python,python3,uv,pip` 只找到 `py.exe`；常见安装目录、工作区 venv 和 `where.exe python` 均无可执行 Python。
- 为寻找可用运行时尝试 `wsl python3 --version`；WSL 未配置可用发行版，调用只返回 `wsl.exe --install` 安装提示，未执行 Python。
- 因无法启动解释器，没有执行真实本地 HTTP 503 fixture，也没有得到 `ResourceWarning` traceback；当时 warning 尚未确认来源。该阶段只更新交接文档，没有改 `models.py`、`model_health.py` 或任何测试。

## 实际验证

- 总控在 Python 3.15 独立验收：`py -3 -W error::ResourceWarning -m unittest tests.test_models.ModelContractTests.test_openai_compatible_adapter_maps_http_failure -v`，1/1 通过，未再出现析构 warning。
- 总控在 Python 3.15 独立验收：`py -3 -W error::ResourceWarning -m unittest tests.test_model_health -v`，5/5 通过。
- 总控在 Python 3.15 独立验收：`py -3 -W error::ResourceWarning -m unittest tests.test_models tests.test_model_health -v`，14/14 通过。
- 总控报告限定文件 `git diff --check` exit 0，仅有 Git LF/CRLF 提示。
- 本线程本地无法运行 Python：新增的三个命令均以 exit 1 返回 `No installed Python found!`；上列结果由总控/CI 提供。
- 执行 `git diff --check`：没有空白错误；Git 对工作区既有多份 LF 文件给出 LF/CRLF 转换提示，该提示不表示 diff check 失败。
- 对新建 handoff 另做 trailing-whitespace 检查，通过。该文件在 Git index 中仍为 untracked，因此另用 `git diff --no-index --check NUL docs/handoffs/http-error-resource-cleanup.md` 检查新增文本；无空白错误（差异命令因文件尚未跟踪而返回差异状态）。

## 已知问题与风险

- warning 已由总控在 `models.py` 的 503 fixture 动态确认；本线程仍无法独立重跑。
- `model_health.py` 的修复是经授权的同构处理，虽然其旧测试没有暴露 ResourceWarning；需由新增真实 fixture 在 `ResourceWarning`-as-error 下确认。
- 新增 tests 对实际 response fp 及其所属 `HTTPError.fp` 调用 `isclosed()`；Warning-as-error 行为和 Python 3.15 兼容性仍需总控/CI 验证。
- 工作区任务前已有 `models.py`、`tests/test_models.py` 等用户改动；本轮保留原样，没有覆盖或整理。

## 跨模块影响与待决事项

- 没有运行时代码或公共接口影响。
- 需要总控/CI 对两个真实本地 HTTP 503 测试启用 `ResourceWarning`-as-error，并运行 `tests.test_models` 与 `tests.test_model_health` 相关回归。
- 若 Python 3.15 的 `isclosed()`/异常 fp 行为与当前断言不同，在授权文件内按运行证据调整 fixture；不得恢复 `HTTPError` cause 或读取 body。

## 推荐下一步

在可用 Python 3.15 runner 上执行以下命令并保存完整结果：

```powershell
py -3 -W error::ResourceWarning -m unittest tests.test_models.ModelContractTests.test_openai_compatible_adapter_closes_real_http_error_response -v
py -3 -W error::ResourceWarning -m unittest tests.test_model_health.ModelHealthTests.test_http_503_closes_real_http_error_response -v
py -3 -W error::ResourceWarning -m unittest tests.test_models tests.test_model_health -v
```

本线程尝试执行以上三条命令，但均因无 Python 运行时而未启动 unittest；修复后结果由总控/CI 回填。

## 可保存摘要

总控已在 Python 3.15 的真实 503 模型 fixture 中动态捕获 `HTTPError` 析构 `ResourceWarning`。据此对两个同构 owner 分支做了最小 close 修复，并新增真实本地 503/非空 fp 关闭断言；既有固定错误语义保持不变，不读取 body、不保留 HTTPError context/cause。由于本线程无 Python runtime，新增 focused tests 和相关 suites 待总控/CI 使用 `-W error::ResourceWarning` 运行确认。公共接口、schema 和 Dashboard/M14A 均未修改。
