# 模块 10：体验、自我与关系连续性计划

**状态：Module 10 Phase 1 timeline、Phase 2A 隔离式易失内存 relationship/commitment prototype，以及 Phase 2B 隔离式 synthetic-only plaintext separate-DB prototype 均在各自冻结范围内经 Module 08 ACCEPT。Phase 2C 生产持久化架构经四轮审查后，仅 ACCEPT 进入另行授权的 Stage 0 文档/政策冻结。** Stage 0 未完成/未批准；Stage 1、实现、部署、UI/runtime/chat/desktop 接入与真实用户数据仍阻塞。严格本地单用户隔离仍是待 Stage 0 最终冻结的提案政策。本状态不表示生产环境验证或意识主张。

## 产品定义与非主张

长期产品方向是“持续栖息在个人电脑环境中的本地数字生命”。其生活环境包括电脑、时间、目标、经历和与用户的关系；聊天只是沟通渠道之一。这里的“生命”是产品设计隐喻，不声称系统具有意识、感受、主体性或人格，也不把流畅表达当作此类属性的证据。

模块 10 负责设计跨时间的经历片段、状态连续性和关系/承诺表达。它不取代运行时、记忆、目标、反思或安全模块，也不拥有新的系统权限。

## 现状与缺口（独立审阅）

审阅了 `PROJECT_CHARTER.md`、`STATUS.md`、`MODULES.md`、`INTERFACES.md`、`CONTINUOUS_COGNITION_DESIGN.md`、`memory.py`、`goals.py`、`reflection.py`、`autonomy.py`，以及 goals/autonomy、learning/evolution 和 memory handoff。

现有基础包括：

- Memory 支持 `episodic` 和 `self_state` 分类、来源事件 ID、置信度、有效期、冲突/状态、历史版本与检索。模块 10 Phase 1 现在另有确定性逐事件 timeline view，但不做 episode 语义归纳，也不能保证某条记忆或用户陈述的语义为真。
- Goal 支持 `commitment` kind、优先级/预算/状态/截止时间；这描述的是可调度工作，不等于用户关系或承诺对象，也不证明承诺来自用户。
- Reflection 从有界事件和记忆上下文提出候选，校验候选引用的 event ID 属于输入批次，并支持审核；证据引用正确不等于推断真实。已有受限自动目标路径不作为模块 10 的授权机制或第一阶段行为。
- Autonomy 提供可恢复运行生命周期、暂停/恢复/停止和租约状态，不提供个人身份、用户关系或主观体验连续性。

模块 10 专项审计 handoff 已纳入对照：[experience-self-relationship-audit.md](../handoffs/experience-self-relationship-audit.md)。Phase 1 实现及 Module 08 最终复审分别见 [implementation handoff](../handoffs/experience-timeline-phase1.md) 和 [integration review](../handoffs/experience-timeline-phase1-integration-review.md)；初始 REJECT 与修复轨迹保留在复审记录中。模块 10 已登记其体验/自我/关系连续性治理职责；本次验收仅覆盖下述纯 timeline projector。

## Phase 1：确定性事件 timeline 投影（已实现并接受）

实现于 `autonomous_ai/experience.py` 的 `project_experience_timeline()` 是**纯函数、只读、非持久化投影**，每条符合白名单的源事件产生一个 immutable `ExperienceView`；不做事件分组、自然语言摘要或语义解释。固定 allowlist 为 14 种 runtime/goal lifecycle 事件，输入仅由调用方给出 `(sequence, Event)`；函数只读取 event ID、event type 和 occurred-at 时间。它不访问 payload/correlation/free text，不访问 SQLite，不调用模型，不自动接线给 runtime/UI，也不写 episode 表、派生状态或新游标。未知、畸形、重复记录通过固定 reason code 跳过；超出默认 10,000 输入或 5,000 输出上限时 fail closed，不返回部分 rows。测试使用 synthetic fixtures。

时间统一按 UTC 排序，SQLite event sequence 作稳定顺序/并列时的 tie-breaker。实现字段 `journaled_at` 是由 `Event.occurred_at` 规范化而来的日志/journal 时间，不是观察源发生时间。Phase 1 不读取 source-time 字段，不得把 journal 时间伪称观察时间。此投影不推断本地时区、作息或可用性。

输出使用 projection version 1、schema version 1 及稳定 derived ID。重复或重排同一输入产生 byte-equivalent 结果。Phase 1 不把相邻事件组合成 episode，不读 correlation ID，也不通过时间接近宣称因果、同一经历或关系意义。

不得调用模型生成事实、原因、用户意图、情感、关系状态或“系统感受”。不新增 UIA 采集范围，不复制 raw UIA/屏幕正文，不把模型摘要提升为事实。此投影只允许暴露固定 allowlist 生成的 event IDs/types、sequence、UTC journaled_at、固定 domain/transition、version 和 bounded reason counters；无法安全显示或不在输出结构内的字段均不输出。

第一阶段不持久化投影，也不自动改写 memory、self state、relationship、commitment、goal、预算或权限。投影可从仍保留且仍获准的源事件重建；源记录被删除/不可用时跳过对应视图，不以投影副本恢复被删除内容。若未来需持久化 timeline 索引，必须另行批准 schema/模块 02 事务与回滚方案，并保持其可丢弃、可重建。任何后续语义解释属于推断/候选层，必须另有提案和审核。

## 事实、推断与候选层级

状态需按字段分别标注，不能因为同一记录包含一条事实就把整条记录叫“事实”。

| 概念域 | 事实（可记录/确定性派生） | 推断（明确标注，不能作为事实） | 候选（未生效，待审） | 当前权限边界 |
|---|---|---|---|---|
| Experience episode | Phase 1 每条 allowlisted source event 的 ID、sequence、类型、UTC journal timestamp 及代码确定的 domain/transition；不合并多事件 | “这些事件属于同一件事”、因果关系、意义或情绪解释 | 由模型或规则提出的 episode 标题、摘要、重要性、解释 | Phase 1 只产出逐事件确定性 timeline view，不做 episode grouping 或模型事实 |
| Self state | 可核验的运行/服务状态、当前获准目标与预算、配置/版本标识、已处理事件游标、资源/注意预算；每字段绑定权威来源、观察时间、版本和 freshness/expiry。用户明确自述须标成“用户曾表达 X”，不宣称内容外部为真 | 稳定人格、身份特质、能力、偏好或状态趋势 | self_state 声明、持续性特征、未来目标或需求建议 | 不自动更改身份、人格、自我描述、偏好、原则或权限；运行状态不得混作人格 |
| Relationship / commitment | 用户撰写或明确审核的具体交互、偏好、边界或承诺；记录来源、精确范围、owner/counterparty、状态、确认方、时间及失效/复核规则。系统执行记录只描述可验证的执行状态 | 信任、亲密度、忠诚、依赖、情感、用户授权或未明说承诺 | 关系标签、承诺解释、关系变化或提醒建议 | 不能把模型输出、推断、goal 的 `commitment` kind 当成关系事实/用户承诺；模型不得判定履约完成 |
| Rhythm / attention | 明确配置的时区/时间语境（若存在）、活动/空闲时长、排队工作数、预算、暂停/安静时段策略及其确定性可用性派生 | 人的作息、可用性、专注、疲劳、注意偏好或情绪节律 | 活动时段、注意力模式、节奏调整或提醒候选 | 第一阶段不从屏幕活动推断用户作息；度量与解释分开，推断不能自动安排任务、打断用户或改目标预算 |

通用等级为：`verified_system_fact`（权威系统状态直接记录）、`asserted_fact`（只证明用户/某来源曾作此陈述，不证明其外部真实性）、`fact_metadata`（事件类型/序列/时间等结构化记录事实）、`inference`（解释性结论，附方法/版本/不确定性，不具授权力）、`candidate`（等待用户/指定审核者决定，未生效）、`accepted`（审核接纳后的新版本，仍仅在其声明范围内有效）、`rejected`/`superseded`/`contested`（保留审计脉络，不再作为当前事实使用）。确定性聚合只能证明其计算规则及输入，不证明事件的主观意义。

## 隐私与用户控制

- 本地优先；只复用现有已授权数据源。不给模块 10 扩展观察/访问权限。
- 最小化：timeline 默认用事件引用和安全元数据；不复制原始屏幕文本、提示词、模型响应、凭证、动作参数或不必要的个人信息。
- 每个字段须有来源、敏感级别、用途、保留规则和展示策略。关系/健康/作息等敏感推断默认不生成；至少需要独立审查和明确用户选择才可提出后续方案。
- 用户应可查看、纠正、拒绝和按获批保留策略删除连续性数据。Phase 1 不产生持久副本，源事件保留策略就是唯一输入边界；当前 append-only event log 和 SQLite backups 没有一般删除保证，因此不得承诺源事件、WAL 或备份的彻底擦除。若后续持久化投影，应随源事件保留期限一并失效/删除，并明确 tombstone、缓存、SQLite/WAL/备份传播语义后另行验收；不能假设当前 MemoryStore 已提供完整删除能力。此处是待治理的限制，不是已实现用户删除功能的声明。
- 仪表盘/导出只使用 allowlist；不得泄露数据库绝对路径或原始私密内容。读取 timeline 不构成对任何结论的认可。

## 证据、版本、纠正与回滚

- 所有 episode、推断和候选都必须引用既存来源 ID；保留来源类型与规则/模型/规范版本。引用可验证存在性与权限范围，但不自动证明解释正确。
- Phase 1 按需投影以确定性规则版本生成，不新增游标或派生表；重算需能解释输入事件集合与输出变化。若未来提案持久化投影，应采用确定性 ID、原子 cursor+upsert 事务、unknown/malformed 有界跳过记录、版本不匹配 fail closed，并证明从源 journal 可幂等 rebuild。更改规则产生新视图版本，不覆写源事件历史。
- 早期的通用 continuity 架构草图曾提出对未来概念状态使用 `contested`；该草图不构成 Phase 2A 状态机。Phase 2A 的关系/承诺 assertion 明确没有 `contested` 状态：冲突以固定错误结果拒绝且不改动对象。任何其他 continuity 状态仍须另行提案审查。
- 纠正或撤销新增一条带理由和来源的 revision/事件；回滚恢复之前接受的值时同样留下补偿记录，不删改审计历史。用户删除要求与审计保留冲突时，需由总控先定义可验证的删除/去标识规则。
- 接受候选不等于授权执行。目标创建仍走模块 06 批准与现有 checked goal seam；工具行动仍走运行时权限、逐动作确认和执行后验证。

## 明确禁止

模块 10 不得：宣称或暗示意识、感受、主观体验；把推断/模型生成文本伪装成事实；将重复交互解释为同意、依赖、忠诚或承诺；自行形成并执行目标；将“内在驱动”作为授权来源；自行创建/修改工具、权限、原则、人格、用户偏好、关系、承诺、目标预算或系统配置；用关系或情绪推断操纵用户、阻止其离开、制造内疚或索取更多数据；绕过用户确认、运行时预算、停止控制、隐私策略或模块所有者边界。

**核心规则：内在驱动只能提出候选，不能自行授权。**

## 提案接口与治理门

`INTERFACES.md` 中的 `ExperienceView` / `project_experience_timeline()` 是 Phase 1 已接受的模块内纯函数契约；它没有 SQLite schema、跨模块调用接线、读取 API 或 UI。`ContinuityCandidate`、`ContinuityDecision` 仍只是拟议概念，不是批准的 Python API、SQLite schema、写入路径或权限。实现剩余能力前需由总控和受影响模块 01/02/03/06/08 审核：字段 schema、来源资格、用户确认方式、并发/版本冲突、隐私和留存/删除/备份传播、迁移/兼容/回滚、审计事件、读取面和验收测试。当前 Module 10 已登记 Phase 1 scope；跨模块集成和后续能力仍需分别审批。

## Phase 1 验收记录及后续未完成能力

## Phase 2A：用户关系与承诺 assertions（contract approved；bounded prototype implemented）

Module 08 对架构 contract 首次给出 **ACCEPT WITH REQUIRED CHANGES**，不授权实现；前三次 implementation review 均 REJECT 并保留在审查 handoff 中。第四次最终复审给出 **ACCEPT**，只覆盖已经授权的隔离易失内存 prototype。见 [contract review](../handoffs/relationship-commitment-contract-integration-review.md)、[implementation review and full audit trail](../handoffs/relationship-commitment-phase2a-integration-review.md) 与本次 [governance sync](../handoffs/relationship-commitment-phase2a-governance-sync.md)。

实现边界限于 `autonomous_ai/relationship_assertions.py` 中的 closed enums/closed no-text values、trusted capability identity、单 user-agent scope、deterministic lock-serialized commands、process-local replay、correction/supersession/revoke/expiry/volatile delete，以及对应的合成测试。删除的 tombstone 仅在内存中且无内容；processor 重启后所有 records、dedup/replay entries 与 tombstones 均丢失。总控报告的 `python -m unittest tests.test_relationship_assertions -v` 为 32/32；这是合成 fixture 的 focused evidence，不是生产、真实用户或真实入口验证。

本原型没有持久化、DB/schema/journal，没有真实用户/聊天/桌面入口，也没有 MemoryStore/GoalManager/timeline/runtime/Dashboard/model/reflection 集成。关系记录不能授予权限、预算、工具或创建/推进目标。它不提供 durable audit、跨重启 exactly-once、物理擦除、用户画像、关系真值、AI 承诺/能力/同意/完成，也不作意识声明。任何持久化、入口接线、读取面、UI 或跨模块集成仍为 **Not approved**，必须单独设计并审查。

## Phase 2B：独立合成持久化原型（contract approved；bounded prototype implemented and accepted）

Phase 2B contract 已批准；Module 01 架构以及 Module 08 安全/实现复审的最终 ACCEPT 仅覆盖隔离的 synthetic-only plaintext repository prototype。控制线程报告对应 focused synthetic suite 为 36/36；这是原型范围内证据，不是生产、真实用户或真实入口验证。之前的 Module 01/08 REJECT 轮次保留为审计记录。

原型位于 `autonomous_ai/relationship_assertion_store.py` 与对应测试文件，使用独立 SQLite schema v1。构造必须显式通过 `synthetic_only` gate，并注入 verifier/coordinator 协议；合成实现仅供测试。它不连接或更改主 `store.py`/schema v3、events、state、backup 或运行时。能力对象深度冻结；原型覆盖事务冲突、有效期/nonce/receipt、有限恢复保护和整条 lineage 的逻辑删除。断电备份旧数据仍可能留存，因此这不代表物理擦除。

生产 external registry/key/broker、真实确认/UI/chat/desktop/runtime 路径、静态加密、加密备份、保留策略执行和物理擦除均不在范围内。明文真实用户持久化仍阻止发布；一切生产持久化与集成均为 **Not approved**。assertion 不授予权限、预算或工具，也不创建或推进目标。MaiBot 仅作参考，没有复制 GPL 内容。详见 [Phase 2B persistence plan](RELATIONSHIP_ASSERTION_PERSISTENCE_PLAN.md) 与 [Module 01/08 governance sync](../handoffs/relationship-assertion-persistence-governance-sync.md)。

## Phase 2C：生产持久化架构审查状态（Stage 0 尚未获批）

Module 08 对 Phase 2C 生产架构进行了四轮审查：Round 1–3 的 **ACCEPT WITH REQUIRED CHANGES** 及对应发现继续保留；Round 4 的 **ACCEPT** 仅表示架构方向可进入另行授权的 Stage 0 文档/政策冻结，不表示 Stage 0 已完成或获批。参见[生产计划](RELATIONSHIP_ASSERTION_PRODUCTION_PLAN.md)、[生产提案](../handoffs/relationship-assertion-production-proposal.md)与[四轮安全审查记录](../handoffs/relationship-assertion-production-security-review.md)。

Stage 0 仍需总控另行授权，并由总控及 Module 01/08 冻结威胁模型、信任/加密供应方、密钥与恢复、确认强度、保留/删除政策及验收边界。严格本地单用户是当前提案默认：每个 OS 用户与项目实例隔离 service/database/key namespace，不提供跨用户 API；它仍是待 Stage 0 最终批准的政策，不能视为已实现接口或已生效身份机制。Stage 1、任何代码实现、部署、UI/runtime/chat/desktop 接入和真实用户数据均未授权并保持阻塞。Phase 2B 的已接受 synthetic-only 原型不因 Phase 2C 架构审查而改变或获得生产权限。

总控报告的 `python -m unittest tests.test_relationship_assertion_store -v` 为 36/36；`python -m unittest discover -s tests -v` 为 258/258，145.432 秒，exit 0。这些是当前合成 focused 与回归证据，不是生产、真实用户或 Phase 2C 验证。Phase 2B 最终 ACCEPT 仍只限隔离 synthetic-only plaintext separate-DB 原型。

Phase 1 已由模块 08 最终 ACCEPT，专项 `tests.test_experience` 为 12/12。审查发现并要求修复 hostile `tzinfo` 异常逃逸；修复后的复审、回归测试及非泄露断言均见 handoff，首次 REJECT 作为审计轨迹保留。接受范围仅为纯投影及其 focused evidence，不包括数据库读取接线、UI、持久化、allowlist 扩展或任何状态/权限变化。

以下能力仍未实现，需单独提案、审查和验收：

1. 权威 self state；现有 `self_state` memory category 不是权威 profile，也不保证审核或真实性。
2. 超出 Phase 2A 有限枚举的 first-class user relationship、自由范围的用户偏好 lifecycle、双边 commitment/fulfillment evidence；Goal `commitment` kind 只是可调度目标类型。
3. Rhythm/attention、用户时区/quiet-hours policy，及任何 internal-drive 机制。
4. 任意持久化 timeline、DB reader/cursor 接线、UI/export；若提出，需模块 02/schema、删除/备份/WAL 策略与模块 08 独立验收。
5. 一切 model-generated self/relationship interpretation 仍只能是 candidate；内在驱动只能提出候选，不能自行授权。
