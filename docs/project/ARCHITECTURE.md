# 架构草案

这是目标架构与当前实现状态的对照图。粗略结构描述完整目标；P5 实际落地范围见下方“当前 P5 边界”，图中的其他阶段尚未全部实现。

## 总体架构

```mermaid
flowchart TB
  USER[用户任务 / 授权 / 反馈] --> LOOP
  ENV[桌面 / 浏览器 / 文件 / 网络] --> OBS
  subgraph Runtime[运行时与环境交互]
    OBS[观察与状态采集]
    TOOL[工具适配器]
    VERIFY[执行结果核验]
    PERM[权限与风险检查]
  end
  subgraph Cognition[认知与决策]
    LOOP[有界认知循环调度器]
    INTERP[解释与任务理解]
    RET[上下文构建与记忆检索]
    PLAN[规划与行动选择]
    ROUTER[模型路由 / 输出校验]
    LOCAL[本地 Qwen3-8B / llama.cpp CUDA]
    CLOUD[可选云模型适配器]
    GOAL[目标管理器]
  end
  subgraph Persistence[记忆与持久化]
    WORK[工作记忆]
    EPIS[情景记忆]
    SEM[语义记忆]
    PROC[程序记忆]
    FUT[前瞻记忆 / 承诺]
    SELF[自我状态 / 能力边界]
    EVENTS[追加式事件与证据]
    CHECK[检查点 / 恢复状态]
    DB[(SQLite 初始存储)]
  end
  subgraph Learning[受控学习]
    CONS[经验整合]
    VALID[证据核验 / 冲突检测]
    SKILL[候选技能与独立测试]
    PRINC[原则变更提案]
    REVIEW[隔离评估 / 审查]
    VERSION[版本记录 / 回滚]
  end
  subgraph Safety[安全与评估]
    GATE[授权门]
    STOP[暂停 / 取消 / 紧急停止]
    MON[监控与指标]
    EVAL[回放与基准评估]
  end
  LOOP --> INTERP --> RET --> PLAN --> ROUTER
  ROUTER --> LOCAL --> PLAN
  ROUTER --> CLOUD --> PLAN
  GOAL <--> LOOP
  RET <--> WORK
  RET <--> EPIS
  RET <--> SEM
  RET <--> PROC
  RET <--> FUT
  RET <--> SELF
  PLAN --> PERM --> GATE
  GATE -->|获准| TOOL --> ENV
  GATE -->|等待确认或拒绝| LOOP
  TOOL --> VERIFY --> OBS
  VERIFY --> LOOP
  LOOP --> EVENTS
  OBS --> EVENTS
  VERIFY --> EVENTS
  EVENTS --> DB
  WORK --> DB
  EPIS --> DB
  SEM --> DB
  PROC --> DB
  FUT --> DB
  SELF --> DB
  GOAL --> DB
  DB <--> CHECK
  EVENTS --> CONS --> VALID
  VALID -->|证据支持| SEM
  VALID -->|技能候选| SKILL --> REVIEW
  VALID -->|原则提案| PRINC --> REVIEW
  REVIEW -->|通过| VERSION --> PROC
  VERSION --> DB
  STOP --> LOOP
  GATE --> MON
  LOOP --> MON
  VERIFY --> MON
  MON --> EVAL --> REVIEW
```

## 一次认知循环

```mermaid
flowchart LR
  A[恢复检查点 / 收到输入] --> B[观察环境]
  B --> C[解释当前任务与不确定性]
  C --> D[按相关性检索记忆并保留来源]
  D --> E[检查目标、预算、停止条件]
  E --> F[规划下一项有限行动]
  F --> G[模型生成结构化提案]
  G --> H[校验输出与权限 / 风险]
  H -->|需授权| I[暂停并等待用户]
  H -->|获准| J[工具执行]
  J --> K[重新观察并独立核验]
  K --> L[追加事件、证据、目标状态、检查点]
  L --> M{完成 / 继续 / 等待 / 失败}
  M -->|继续| B
  M -->|完成或停止| N[安全结束并汇报]
  I --> L
```

## 关键约束

- SQLite 是首版持久层的设计选择；原始事件与证据独立于可重写摘要。
- 模型建议不等于操作事实；以可观察证据核验动作结果。
- 运行时拥有循环和权限控制，模型不能授予自身权限。
- 记忆、技能、原则三种变化有不同门槛；原则更改需隔离评估、审查、版本与回滚。
- 云模型是可选适配器；路由策略、隐私策略和实际服务尚未决定。

## 当前 P5 边界

- 已验证 Windows UI Automation 前台窗口观察，以及对唯一匹配、启用、非密码 Edit 控件执行一次 `ValuePattern.SetValue` 并读回核验。
- 每次写入由调用者单独确认，绑定观察得到的前台窗口指纹和精确控件 AutomationId/Name；模型提案不触发工具。
- 只持久化准备/核验/不确定状态及哈希证据，不保存输入值或观察正文。超时/异常不重试；不确定动作阻塞新写入，人工检查后可记录处置。
- 没有通用点击、提交、键盘/剪贴板、文件或网络动作。更多动作需要单独的权限契约和真实适配器验收。

## 当前 P6 运行时

- `AgentRuntime` 负责有界循环；每个 cycle 都要重新观察，再检索证据记忆并生成一个结构化的完成/等待/动作选择。
- 目标种类与优先级由调用者持久化，cycle、工具调用和可选截止时间构成资源边界；目标完成、暂停、等待、确认、取消、失败和预算耗尽都是明确状态。
- 动作只能来自注册表，参数按适配器契约校验；每个动作都要经过逐次权限回调，执行后调用工具 verifier。模型不能自行批准、执行或确认动作。
- 观察正文、模型摘要和动作参数默认不写入 runtime 检查点；只保留哈希、记忆来源 ID、预算和结果状态。模型/观察/工具故障有界停止，数据库错误在工具准备状态提交前会阻止动作执行。
- 进程重启后先检查上次动作的验证记录；无法恢复的动作转为人工检查状态，禁止盲重放。
