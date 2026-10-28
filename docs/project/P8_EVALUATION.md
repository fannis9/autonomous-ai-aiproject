# P8 评估与观测基线

## 如何回放

在项目根目录运行：

```powershell
python -m autonomous_ai evaluate --report work/p8-evaluation-latest.json
```

退出码 `0` 表示所有回放与门槛通过；非零表示至少一个任务或指标门槛失败。任务定义在 [`eval/tasks.json`](../../eval/tasks.json)，评估实现为标准库代码，不调用桌面 UI、不访问网络，也不需要真实模型。每个任务使用临时 SQLite 文件，运行后清理；报告保留逐任务检查、耗时、Python/平台信息和汇总指标。

## 回放集与门槛

| 场景 | 验证内容 |
| --- | --- |
| `restart_restore` | 新连接重开后状态快照和事件均可读取 |
| `idempotency_no_duplicate` | 稳定事件 ID 重试只保留一条事件 |
| `timeout_is_bounded` | 模型超时严格遵守一次重试预算并失败关闭 |
| `cancel_stops_before_plan` | 观察器正常返回但期间被取消时，规划器不再收到调用 |
| `permission_denial_no_action` | 用户拒绝动作后工具调用次数为零 |
| `model_adapter_switch` | 两个独立模拟模型实例均满足结构化规划器契约 |
| `backup_restore` | SQLite 在线备份恢复状态及事件 |
| `memory_retrieval_provenance` | 相关记忆进入 top-k，且来源事件 ID 与记忆引用一致 |

硬门槛：任务成功率 100%、重复动作 0、恢复正确率 100%、recall@k 100%、precision@k 至少 50%、来源准确率 100%、P95 单任务耗时低于 10 秒。耗时用于检测明显回归，不作为不同机器之间的性能比较。成本字段仅当模型适配器提供 token 使用量和价格后才能计算；当前适配器不提供这些元数据，报告用 `null` 表示未知。

## 当前验收记录

基线运行的 8/8 回放任务通过；确定性结果为任务成功率 1.0、恢复正确率 1.0、recall@k 1.0、precision@k 0.5、来源准确率 1.0、重复动作 0。该次真实耗时和环境信息保存在 [`work/p8-evaluation-latest.json`](../../work/p8-evaluation-latest.json)。评估同时通过模拟 `ModelTimeout` 覆盖有限重试，并用两个模拟适配器验证模型可替换边界；它没有宣称对不同真实模型的质量等价，也没有测量真实模型推理成本。

评估首次发现取消竞争窗口：观察器在捕获后正常返回、但外部已取消目标时，运行时仍会调用规划器。P6 运行时已增加观察完成后的状态检查，回放和独立回归测试现在确认取消后规划调用为零。

所有项目回归测试：`python -m unittest discover -s tests -q`，当前 **64 项通过**。P8 的专项运行结果以回放报告为准。
