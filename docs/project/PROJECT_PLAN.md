# 项目路线图（P0–P9）

路线图是计划，不是当前实现状态。顺序建议 P0→P1→…→P9；P0–P3 建立可靠基础，先验收恢复闭环，再增加电脑自主操作和学习能力。

## P0 — 范围与验收
- [x] 定义首版为本地 Python + SQLite、Qwen llama.cpp、调用方提供文本观察、仅提案不执行工具。
- [x] 定义有界轮数、可暂停/取消、失败有限重试；紧急进程终止可恢复 in-flight 请求。
- [x] 验收链路：文本观察→模型提案→结构校验→SQLite 持久化→新 CLI 进程恢复会话。
- 完成条件：可重复完成“低风险任务—持久化—重启—检索—继续”，且不丢状态或重复完成动作。

## P1 — 开源组件调研
- [x] 调研 Letta、agentmemory、Mem0、Graphiti、Cognee（记忆与状态）。
- [x] 调研 CUA、Browser Use、UI-TARS-desktop（电脑操作）。
- [x] 调研 LangGraph（编排、检查点与恢复）。
- [x] 对每项核查许可、维护状态、Windows/本地模型兼容、依赖、数据导出、权限边界；记录采用/借用/参考/暂缓及理由。
- 完成条件：关键能力做小型验证后再决定采用；不因项目名或 README 盲目引入。
  结论：未引入第三方运行依赖；维持 Python + SQLite。审计和数据可移植性限制见 [P1 组件审计](../research/P1_COMPONENT_AUDIT.md)。

## P2 — 架构与数据契约
- [x] 定义事件、目标状态、模型请求/响应、提案 schema、稳定请求/事件 ID；记忆和工具结果契约待后续阶段。
- [x] 定义本 MVP 的只读观察→推理→提案校验→记录生命周期；工具授权/执行不属于 MVP。
- [x] 定义持久化 in-flight 检查点、轮数/重试预算和敏感观察默认不落正文的规则。
- 完成条件：组件接口可独立测试，证据可追溯。

## P3 — 运行时与持久化
- [x] 建立 Python 包、环境变量配置、SQLite schema version 和错误边界；统一日志为后续增强项。
- [x] 实现追加式事件、版本化状态、幂等、备份、旧版 schema adoption 和持久化认知检查点。
- [x] 定义模型适配器并实测本地 Qwen3-8B llama.cpp CUDA 服务；云模型保持可选但本 MVP 未配置。
- [x] 覆盖模拟重启、in-flight 请求恢复、有限重试、备份恢复和独立 CLI 进程恢复。
- 完成条件：即使只用模拟事件，也能关闭、重启并恢复继续。

## P4 — 记忆 v0.1
- [x] 实现工作、情景、语义、程序、前瞻记忆与自我状态的逻辑分类。
- [x] 原始事件独立保存；记忆引用 source_event_id，修订快照和派生内容另存历史。
- [x] 支持类别/状态/时间过滤与关键词检索；认知提案保存实际引用的 memory IDs。
- [x] 加入置信度、来源事件、有效期、冲突标记、归档/取代状态和变更历史。
- [x] 以 32 项回归测试、字符预算约束和真实 Qwen 记忆检索 CLI 验收作为轻量基线；向量/图谱仍暂缓。
- 完成条件：历史增长时上下文有界，重要记忆可检索并可追溯。

## P5 — 电脑操作
- [x] 选择并在 Windows 桌面实测 UI Automation 适配器；当前支持前台窗口观察和单一 Edit 控件的 ValuePattern 写入。
- [x] 工具请求有字段校验、长度/元素边界、超时、Ctrl-C 中断、逐次确认、操作前持久化和操作后读回核验；敏感文本不写入事件或状态。
- [x] 所有写操作均要求显式确认；适配器失败不自动重试，未知结果会阻塞后续桌面写入，须人工检查并记录处置。
- 完成条件：限定权限内少量低风险操作可靠执行并核验。
  当前限制：仅支持给当前前台窗口中唯一匹配、启用、非密码的 Edit 控件设置单行文本；不支持点击、提交、键盘/剪贴板输入、文件/网络操作。每次必须由调用者确认目标窗口指纹、AutomationId、名称和值。真实 WPF 测试窗体验收通过，不能据此推断所有第三方应用均兼容。
  兼容性实测补充：WinForms TextBox 被当前观察器报告为 Pane，Notepad 编辑器被报告为 Document；两者均无法满足当前写工具的唯一 Edit + ValuePattern 选择器。结果见 `eval/results/uia-compatibility-2026-10-28.json`。

## P6 — 认知循环与目标管理
- [x] 实现有界循环：前台观察→证据记忆检索→结构化规划→运行时工具白名单→逐动作确认→工具执行→独立核验→SQLite 事件/检查点记录。
- [x] 区分用户任务、承诺、系统维护目标和探索目标；定义默认优先级、cycle/tool-call 预算、可选截止时间和明确的完成/预算/失败/取消终止状态。
- [x] 增加持久化等待/唤醒/暂停/取消；模型错误按有限预算重试，工具失败不盲重试，不确定动作须恢复核验或人工检查；数据库在动作准备记录前失败时 fail-closed。
- 完成条件：任务状态和停止机制清楚，不形成无限循环。
  验收：单元测试覆盖动作批准/拒绝、验证失败、异常恢复、模型故障重试、用户暂停/取消、等待/唤醒和预算耗尽；本地 Qwen 完成一次真实结构化规划闭环。运行时每次调用只在目标预算和可选执行时限内循环；未确认的动作绝不执行。

## P7 — 技能学习与受控改进
- [x] 从多次经历提出候选技能，记录适用条件、证据和失败模式。
- [x] 在隔离环境用独立任务评估；对重要变化版本化并支持回滚。
- [x] 严格区分记忆更新、技能更新和原则变更；原则/权限变化必须经过独立审查，不允许模型自行改写安全边界。
- [x] 评估 Principle-Evolution v0.2 是否可复用，先做接口与安全审查。
- 完成条件：行为变化可解释、可测试、可回滚。
  证据：`safe_value_edit` 候选由 P5/P6 两条独立验收证据生成，7 个隔离 held-out 任务 7/7 通过；版本审批/回滚路径由单元测试覆盖。候选默认未激活，必须经显式审核才影响规划器。Principle-Evolution 保留为独立模拟器，仅借用流程设计。详见 [P7 技能学习记录](P7_SKILLS.md)。

## P8 — 评估与观测
- [x] 覆盖重启恢复、幂等、模型超时预算、观察后取消、权限拒绝、模型适配器切换、数据库备份恢复。
- [x] 建立记忆检索 recall/precision@k、来源准确率、任务成功率、重复动作、恢复正确率、P95 耗时与模型成本指标；不支持 usage/pricing 的适配器将成本明确记为 unavailable/null。
- [x] 建立 `eval/tasks.json` 可回放任务集、机器可读报告和阈值门禁，作为改动后的回归检查。
- 完成条件：有可重复基线与明确通过标准。
  验收：`python -m autonomous_ai evaluate --report work/p8-evaluation-latest.json` 的 8 个确定性回放任务全部通过；当前基线任务成功率 1.0、恢复正确率 1.0、recall@k 1.0、来源准确率 1.0、重复动作 0、precision@k 0.5，P95 耗时上限 10 秒。报告记录实际环境与每任务耗时。模型切换使用两个模拟适配器验证公共接口。真实本地 Qwen 的 token、延迟与 GPU 板卡能耗近似结果见 `eval/results/local-model-cost-2026-10-28.json`；API 调用费用为 $0，电费取决于本地电价。细节见 [P8 评估基线](P8_EVALUATION.md)。

## P9 — v0.1 冻结
- [x] 完成并记录首个闭环的实测结果与已知缺陷。
- [x] 审查安全边界、持久化和可追溯性；保存 `0.1.0` 源码版本快照与 P8 评测基线。
- [x] 依据实测结果记录 v0.2 候选工作及尚未验证的事项，不把假设写成已证明需求。
- 完成条件：v0.1 范围、限制、证据和下一阶段决策均可复核。
  冻结记录：[v0.1 冻结说明](V0.1_FREEZE.md)。组件比较 P1 和受控技能学习 P7 明确延期，不属于已完成的 v0.1 能力。

## 建议暂缓

训练基础模型、多 Agent 社会、大型知识图谱、无边界探索、无限目标生成、未经验证的原则自修改，以及无法评估的复杂“人格/心理”模拟。

## v0.2 后续阶段：持续认知（原型实现中）

- [x] **M10 常驻监督进程原型：** 单实例租约、心跳、暂停/停止、崩溃 pending 恢复与当前状态重新采样均已实现并由合成观察源测试；真实桌面长期运行仍归 M13d 验收。
- [x] **M11 本地事件认知原型：** UIA 前台观察去重和稳定采样；只有观察变化才唤醒本地 Qwen，空闲不请求模型；原文默认不落库。
- [x] **M12 本地/云端分层原型：** 本地判断复杂度；复杂任务只有满足显式配置、敏感规则、请求及 token 日预算才升级云端；云输出不获得工具权限。假云端路由已测试，真实凭据联调未做。
- [x] **M13a 持久目标调度：** 经批准的目标进入同一 SQLite 优先队列；单实例调度器每次只运行一个认知周期后重新排优先级，可跨重启继续，但不会自动恢复暂停、失败或等待人工确认的目标，也不会替工具动作提供批准。
- [x] **M13b 有界休息与内生目标：** 调度器空闲时按有意义事件数量触发本地反思；输出必须引用本批事件 ID。记忆变化保留审核，高置信探索/系统维护目标可在零工具调用、两周期和每日数量上限内自动创建；已有目标去重，模型失败保留批次并退避。真实 Qwen 完成一次不读取桌面的反思冒烟。
- [x] **M13c 统一前台生命周期：** `autonomy-run` 在一个可暂停/恢复/停止的租约下启动监督和调度，反思作为空闲钩子；任一工作线程异常会停止同伴并记录故障。本地模型调用使用跨进程租约串行化，避免同一 GPU 服务并发争用。
- [x] **M13e 本地总控面板（分阶段验收，非部署完成）：** Phase 1 提供只读有界观测摘要；Phase 2a 完成安全整改：初审发现的绝对 SQLite 路径泄露已修复，后续验收确认 snapshot/footer/startup 不再暴露路径且 `project.database=null`。Phase 2b 仅开放经检查的目标创建/暂停/取消/到期唤醒，创建需服务端签名的 60 秒确认，回执查询限定固定命名空间；Phase 2c 仅开放经检查的生命周期暂停/恢复/停止，停止要求精确 `STOP <run_id>` 确认，且请求已接受与工作线程终止证据有明确区别，回执查询同样限定固定命名空间。自主启动、模型、scheduler、supervisor、candidate、tool、任意 shell/path 及 B1/B2 动作仍禁用/拒绝。Phase 1 初审及后续整改/验收证据：[Phase 1 review](../handoffs/dashboard-observability-integration-review.md)、[Phase 2a remediation review](../handoffs/dashboard-security-remediation.md)、[Phase 2b goal-control review](../handoffs/dashboard-goal-control-integration-review.md)、[Phase 2c lifecycle-control review](../handoffs/dashboard-lifecycle-controls-integration-review.md)。该集成审查报告 Dashboard 18/18、完整 unittest 178/178、P8 8/8（全部 gates true；P95 0.0554164s；model cost null/unmeasured）。
- [ ] **M13d 长期运行与部署验收：** 本地模型 `/health` 检查、显式启用的有界 `.ps1` 重启策略、受控真实服务类宿主进程接管窄证据、合成无外部 I/O 服务类小时级 soak，以及通过注入依赖调用生产 `main(["autonomy-run", ...])` 分支的恢复证据均已审核通过。小时 soak 实测 3606.797/3606.750 秒，359 条父样本未达到名义 361 条，但最大间隔 10.218 秒低于冻结 30 秒门槛，08 判为非阻断偏差；不可写成 361 样本已达成。**Track A literal CLI 验收已完成并由 08 最终接受为有界合成证据：** 两个子进程实际通过 `python -m autonomous_ai autonomy-run` 和固定 synthetic selectors 启动；selector validation 1/1、0.275s，完整套件 147/147、136.193s，P8 8/8 且全部 gates true、P95 0.065009s、model cost null/unmeasured。小写 canonical UUID 为必需；`AUTONOMOUS_AI_*` 不可重定向 synthetic 模式，Python effective tempfile base 可受 `TEMP`/`TMP`/`TMPDIR` 影响，该边界经总控接受并公开记录。**B1 仅证明对配置为 AtLogOn 的任务手动执行 `Start-ScheduledTask`；不证明真实登录触发。B2 真实 logout/login 触发尚未执行，且仍需单独授权。** 仍需真实桌面/模型/网络/工具/launcher 副作用恢复、真实部署、多日/生产/GPU 稳定性及断电/数据库损坏验证。M13d 尚未完成。证据见 [M13 生命周期验收记录](M13_LIFECYCLE_ACCEPTANCE.md)、[Track A 实施记录](../handoffs/m13d-literal-cli-recovery-implementation.md)、[Track A 最终独立审查](../handoffs/m13d-literal-cli-recovery-integration-review.md) 与 [Track A/B 分阶段计划](M13D_LITERAL_CLI_AND_LOGIN_PLAN.md)。

设计和验收细节见 [持续认知核心循环设计](CONTINUOUS_COGNITION_DESIGN.md)、[ADR 0004](../adr/0004-event-driven-supervisor-and-tiered-model-routing.md)、[ADR 0005](../adr/0005-persistent-priority-goal-scheduler.md)、[ADR 0006](../adr/0006-bounded-idle-reflection-and-internal-goals.md)、[ADR 0007](../adr/0007-unified-lifecycle-and-model-call-serialization.md) 与 [ADR 0008](../adr/0008-local-control-dashboard.md)。M10–M13c/M13e 已有原型代码与隔离测试；仍缺 M13d 真实副作用恢复、Windows 登录部署、多日稳定性和真实故障演练、真实云端联调和更广泛电脑操作，因此本阶段尚未完成。
