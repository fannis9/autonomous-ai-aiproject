# M15-1b Conversation Backend Wrapper 实现交接

## 范围

按 backend wrapper 授权，将固定 `conversation` catalogue entry 从 inert fixture 改为只适配现有 `LocalConversationService` 引用的 `ConversationModule`。未修改 `__main__`、Dashboard、routes、snapshot 或 production composition；本次不代表整个 M15-1b/模块化完成。

## 修改文件

- `autonomous_ai/module_host.py` — keyword-only `conversation_service` 注入、固定 `conversation.service` spec binding、generation-bound revocable handle；callback lifecycle 期间按要求 activate/revoke。
- `tests/test_module_host.py` — 使用真实 `LocalConversationService` 临时 DB fixture 验证 wrapper；补测 missing/wrong service fail-closed、service lifetime 保留、revoke 和 late-start 不能恢复 binding；原生命周期矩阵继续保留。
- `autonomous_ai/builtin_modules/__init__.py`、`autonomous_ai/builtin_modules/conversation.py` — backend package marker 与 `ConversationModule`。
- `docs/handoffs/m15-module-host-implementation.md` — 更新 host/backend scope 与历史验证说明。
- `docs/handoffs/m15-conversation-module-wrapper-implementation.md` — 本交接。

## 行为与限制

- Host constructor 只接受显式 keyword-only `conversation_service`；默认 `None` 形成 disabled/failure fixture。无 env/CLI/config selector、动态导入、扫描或 production registration。
- Builtin spec 唯一声明 `conversation.service`。Context 获取只读 service view 中的 revocable handle；handle resolve 检查 generation、active 和 revoked 状态。Host 在 start 前启用，失败/timeout/stop/shutdown 先撤销；撤销会清空 handle 持有的 service 引用。
- Wrapper `start()` resolve 并 `isinstance(..., LocalConversationService)` 校验；只将 handle 保存为 module 字段，不保存 raw service。`health()` 只重复 resolve/type-check，不读 service status、不访问 DB/model。`stop()` 只清空 wrapper 的 handle，不调用 service `close()`。
- Dashboard composition 仍未把 service 传给 ModuleHost。真实 service injection、Dashboard composition seam、route/snapshot 变更都不在本次实现内。

## 验证状态

尝试按授权执行 `py -3 -m py_compile autonomous_ai/module_host.py tests/test_module_host.py autonomous_ai/builtin_modules/__init__.py autonomous_ai/builtin_modules/conversation.py`、`py -3 -W error::ResourceWarning -m unittest tests.test_module_host -v` 和限定路径 `git diff --check`。当前线程的 `py` launcher 报告 `No installed Python found!`，故编译与 focused tests 未能运行；没有运行 full suite。`git diff --check` 无 whitespace error，目标文件尾随空白扫描无结果。需由总控在有 Python 3.11+ 的环境完成 py_compile 与 focused tests。

总控反馈上次 focused run 中 20 tests 有 16 个 error，均与测试临时 SQLite 文件锁/`ResourceWarning` 有关，未发现断言失败。根因是 `with sqlite3.connect(...)` 退出只 commit、不 close 连接，且 fake-module host helper 不必创建真实 service。本轮将建库连接改为 `try/finally close()`，fake helper 改用无 IO sentinel；真实 service fixture 仅保留在 wrapper 专项测试，且 cleanup 注册顺序为 `service.close` 先于临时目录删除（unittest LIFO）。修复后 focused 需由总控复跑。

历史 13/13 focused 与 298/298 full suite 是 backend wrapper 和 runtime review 修复之前的验证记录，不适用于当前代码。

## 下一步

由总控执行本 handoff 所列 py_compile/focused unittest，并复审 handle revoke、service owner lifetime 和 callback timeout 行为。未经单独授权不接 Dashboard/CLI/production wiring，不扩展到 route/status 或 1b 其他 composition work。

## 可保存摘要

固定 conversation module 现在通过 generation-bound revocable `conversation.service` handle 校验并包装显式 `LocalConversationService` 引用。Wrapper 不保留裸 service、不调用 status/DB/model、不 close service。缺少/错误 service fail-closed。Dashboard 尚未接线。当前环境无 Python；编译与 focused 测试待总控运行。M15-1b/backend wrapper 完成不代表整体模块化完成。
