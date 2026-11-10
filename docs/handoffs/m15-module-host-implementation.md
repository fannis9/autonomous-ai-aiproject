# M15-1a Module Host 实现交接

## 目标与边界

按控制器正式授权实现固定 in-process `BuiltinModuleSpec` catalogue、描述性 exact `ModuleManifest`、`ModuleHost` 生命周期和固定字段 `HostTransitionResult`。M15-1a host core 后续已获单独 M15-1b backend wrapper 授权；当前 backend package 的唯一 `conversation` entry 声明一个 service binding，并适配显式传入的 `LocalConversationService`。Dashboard、CLI、routes 和 production composition 仍未接入。

## 修改文件

- `autonomous_ai/module_host.py` — 固定类型/catalogue、manifest/spec 校验、generation、串行生命周期、daemon callback deadline、quarantine/revoke、late-return 隔离和 host shutdown 聚合。
- `tests/test_module_host.py` — catalogue 零 callback、manifest exactness、各 callback exception/timeout、event 控制的迟到返回、重复/并发转换、binding revoke、结果字段和无输出检查。
- `docs/handoffs/m15-module-host-implementation.md` — 本实现记录。
- `autonomous_ai/builtin_modules/__init__.py`、`autonomous_ai/builtin_modules/conversation.py` — 单一内置 backend package 与 conversation service wrapper。
- `docs/handoffs/m15-conversation-module-wrapper-implementation.md` — M15-1b backend wrapper 交接。

未修改 `__init__`、`__main__`、Dashboard、config/contracts/store、依赖或其他既有文件。Backend wrapper 已实现；Dashboard composition 与 production wiring 未实现。

## 行为与接口

- 只存在源码固定的 `conversation` catalogue；module dependency、capability grant 和 config source 为空/none；唯一 service binding 是 `conversation.service`。host 不暴露 registry mutation、factory injection、observer 或 status accessor。
- Manifest 是 frozen exact class；schema `type is int` 且为 1，ID/ASCII display/SemVer core/tuple 和各字段值均做 exact 校验。Factory 返回对象必须 exact manifest 类型及逐字段/类型匹配，之后才允许 lifecycle callback。
- Callback deadline 为 factory/start/health/stop 1/5/1/5 秒，使用 monotonic absolute deadline 和 daemon worker。同步状态写入只发生在 host 调用线程。超时 quarantine/revoke；每 generation callback 最多一次；迟到返回不会改变 host/module 状态、恢复 binding 或触发 callback。
- Start/health 同步失败时 revoke 后最多执行一次 bounded stop cleanup；explicit module stop 先 revoke。Invalid/repeated/concurrent transitions 不调用 callback。`shutdown()` 可重复检查 aggregate shutdown，不重复 module callback。
- `HostTransitionResult` 仅包含 plan 规定的 8 个字段；异常 detail 不进入结果。context 只收到 host-owned revocable handle；resolve 逐次核对 generation/revoked，wrapper 跨生命周期只保留 handle。

## 实际验证

**修复前历史验证（保留记录，不能视为当前修订的验证）：**总控在可用 Python 环境中独立执行并报告以下结果：

- `py -3 -m py_compile autonomous_ai/module_host.py tests/test_module_host.py`：exit 0。
- `py -3 -W error::ResourceWarning -m unittest tests.test_module_host -v`：13/13 通过，0.446s。
- 限定授权文件执行 `git diff --check`：exit 0。
- `py -3 -W error::ResourceWarning -m unittest discover -s tests`：298/298 通过，172.258s，exit 0，无 `ResourceWarning`。

timeout fixtures 通过 patch 模块私有 `_BUDGETS` 加速；生产默认 deadline 映射仍为 factory/start/health/stop 1/5/1/5 秒，且无 env/CLI/config 入口。本 handoff 记录的是总控独立验证结果；本执行环境自身没有可用 Python runtime。当前工作区含多处预存 dirty/untracked 用户文件，未整理或覆盖。

## Runtime review REJECT 修订

按 `docs/handoffs/m15-module-host-runtime-review.md` 的四项 blocker 更新实现与 tests：

- State lock 只保护短状态 transaction。Callback worker 启动后，调用线程在锁外等待；每模块有 active operation token 与 generation snapshot。并发 lifecycle 请求立即返回固定 `INVALID_TRANSITION`。`shutdown()` 在 active callback 时短暂持锁，立刻设置 shutdown request/`STOPPING`、撤销 binding、cancel token、invalidate generation，并返回 `UNCONFIRMED`；不启动第二 callback。旧调用/迟到 worker 无权提交状态、binding 或 cleanup outcome。
- Direct `stop()` 成功只提交 module `STOPPED` / cleanup `COMPLETED`，host 保持 `DEGRADED`；只有 aggregate `shutdown()` 可设 host `STOPPED`。
- Shutdown clean gate 同时要求模块 terminal、所有 worker 实际退出、所有 retained cleanup outcome 为 `COMPLETED` 或 `NOT_REQUIRED`。Worker 仍活则 host `STOPPING`；cleanup `FAILED`/`UNCONFIRMED`/`NOT_ATTEMPTED` 在 worker 退出后仍使 host `DEGRADED`。重复 shutdown 只复核，不重复 module callback。
- 增补 blocked start/stop 下 bounded concurrent calls 与 shutdown、shutdown cancellation/revocation、late completion、direct stop/aggregate stop 分离、start/health cleanup error/timeout、stop error 与 worker exit 后 retained outcome、spec/type rejection 等测试。Event-controlled blocked fakes 会显式释放。

本修订轮实际尝试 `py -3 -m py_compile autonomous_ai/module_host.py tests/test_module_host.py` 与 `py -3 -W error::ResourceWarning -m unittest tests.test_module_host -v`；两者均因 `No installed Python found!` 无法启动。`git diff --check`（限定三个授权路径）和手动尾随空白扫描未报告 whitespace error。修复后的 focused、py_compile、full suite 尚未执行；修复前 13/13 focused 与 298/298 full suite 仅为历史报告，必须由有 Python 3.11+ 的总控/验证环境运行后再评审。本轮按用户要求未启动 full suite。

M15-1b backend wrapper 修订的 py_compile、focused unittest 和限定路径 `git diff --check` 也因当前线程没有 Python runtime，尚未完成编译/行为验证。本轮没有请求或运行 full suite。

## 限制与风险

- 同进程 daemon thread 超时不能被安全终止；被 quarantine 的 callback 若永久阻塞仍占用线程，host 不构成 sandbox。
- Backend wrapper 适配显式注入的 `LocalConversationService` reference，但尚未接入 Dashboard composition；缺少显式 service 时 start fail-closed。Wrapper 不调用 service status/DB/model，也不 close service。
- Dashboard composition seam、production wiring、route/snapshot 变更和 live browser smoke 仍开放，且未包含于当前实现授权。
- 当前环境缺少 Python runtime；本次新并发/aggregate 状态机尚未执行语法和行为验证，修订前测试记录不能代替修订后验证。

## 下一步

由具备 Python 3.11+ 的总控执行 `py_compile`、focused unittest 和限定文件 `git diff --check`；focused 通过后再运行 full suite。确认结果后交 08 复审。未经另行授权不得实现 1b、production wiring 或扩展允许文件范围。

## 可保存摘要

M15-1a runtime review REJECT 的四项 blocker 已按授权修订，并在后续单独授权中实现 backend conversation wrapper：state lock 不跨 callback wait；并发调用固定拒绝；shutdown 即时 invalidate/cancel/revoke；direct stop 不结束 host；aggregate shutdown 依据 worker 和 cleanup evidence；wrapper 只解析 revocable `conversation.service` handle，不持裸 service、不 close service。历史 13/13 focused 与 298/298 full suite 是 1b 前代码结果。当前线程无 Python executable；本轮代码的编译/focused 验证交总控运行。Dashboard wiring 和其他 1b composition 工作仍未完成。
