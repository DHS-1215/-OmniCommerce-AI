# V2.0 工作组索引与依赖

2026-12-20 更新：WS-03 为 IN_PROGRESS，WS03-REAL-01 预检已开展，真实调用受阻。[本轮交接](WS03-END-TO-END-COMPLETION-01.md)。

2026-12-19：负责人批准 WS03-IMPL-01 = ACCEPTED；WS03-PG-VERIFY-01 验收完成，专属 Run 按记录保持 RUN_READY；WS03-REAL-01 = NOT_STARTED。WS-03 整体为 IN_PROGRESS。[交付与验收记录](WS03-IMPL-01-DELIVERY.md)。

负责人已正式批准 **WS-02 = ACCEPTED**，认可正式交付 Commit `b578efc893204c502d1547b14c3ac797cb7fe914` 及最终交接包。WS-02 不再安排新增技术开发；后续事项按既定责任矩阵推进。WS02-04-04-01、05-03、05-04 为 ACCEPTED，05-01 为 READY_FOR_DESIGN，05-02 为 PROPOSED，05-05 为 ASSESSMENT_COMPLETED。代码层共享池竞争 CLOSED。生产全局连接预算 OPEN / NOT VERIFIED，责任归 WS-08，接收 HANDOFF_PENDING。转人工修复 TRANSFERRED_TO_WS05 / PENDING_WS05_ACCEPTANCE。 [正式裁定与移交](WS02-POOL-CONTENTION-CLOSEOUT.md#总控最终裁定)与[交付清单](WS02-FINAL-DELIVERY-MANIFEST.md)。

下列日期性记录保留原阶段状态，以本页负责人正式验收为当前口径。

以下旧日期的双池阻断与下一项描述为历史记录。

2026-12-18：WS-02 专属 PostgreSQL 双池验收与正式 Cleanup 已完成，真实执行结果可提交负责人验收。生产全局连接预算仍为 NOT VERIFIED，共享连接池竞争 P1 保持 OPEN，WS-02 保持 IN_PROGRESS。 [双池验收与清理记录](WS02-POOL-CONTENTION-CLOSEOUT.md)。

2026-12-18：WS-02 双池专属 Case 容器退出，正式核验拒绝；测试、清理尚未完成，P1 仍 OPEN。见 [双池收尾记录](WS02-POOL-CONTENTION-CLOSEOUT.md)。

2026-12-17：WS-02 双池最终 PostgreSQL 验收 **BLOCKED**，本次未创建专属 Run/Case，P1 仍 OPEN；详见 [双池收尾记录](WS02-POOL-CONTENTION-CLOSEOUT.md)。

2026-12-17：负责人正式批准 **WS02-05-04 = ACCEPTED**，接受 [执行记录](WS02-05-04-EXECUTION.md) 中的验证限制；WS-02 仍为 IN_PROGRESS。[WS02-05-05 写入口评估](WS02-05-05-WRITE-ENTRY-ASSESSMENT.md)待审查，[连接池竞争 P1](WS02-POOL-CONTENTION-CLOSEOUT.md)仍开放。以下旧日期的“下一项”描述保留为历史进度。

WS02-05-03 已由负责人正式批准为 **ACCEPTED**；验收代码仍为未提交工作区内容，未指定验收 Commit。[实施记录](WS02-05-03-IMPLEMENTATION.md) 保留历史及测试证据。WS-02 整体仍为 IN_PROGRESS，下一项为 [WS02-05-04 专属 Case PostgreSQL 验证准备](WS02-05-04-TEST-DESIGN.md)。

更新日期：2026-12-16。WS-01 已正式 ACCEPTED，WS-02 整体为 IN_PROGRESS；WS02-04-04-02 的 P1-01 和 P1-02 均为 ACCEPTED，任务整体为 ACCEPTED / CLOSED；WS02-05-03 为 ACCEPTED，下一项为 WS02-05-04。其他工作组状态以 [当前状态](../PROJECT_STATUS.md) 为准。总体规则见 [项目总控](../PROJECT_MASTER_PLAN.md)、[开发规范](../DEVELOPMENT_RULES.md)。

负责人已正式批准 P1-02 和 WS02-04-04-02 关账，独立审查结论 READY_FOR_OWNER_ACCEPTANCE；P1-02 工作区改动尚未提交，未指定验收 Commit。真实 PostgreSQL 提交边界、网络断连及连接归还尚未验证；共享连接池竞争 P1、普通转人工 `manual_handoff` 兼容问题、系统范围 Task 取消 P2 和跨请求幂等继续跟踪。[交付记录](WS02-04-04-02-DELIVERY.md)

WS02-04-04-02 P1-01 于 2026-12-15 验收，最终 Commit 为 `7a2b37d53e52e666df55c28069cf5cbcfcce8e4f`；独立审查结论为 READY_FOR_OWNER_ACCEPTANCE。连接池竞争 P1、Task 取消 P2 和真实 PostgreSQL 聚合验证继续跟踪。[交付记录](WS02-04-04-02-DELIVERY.md#p1-01-正式验收)

WS02-04-03-02 于 2026-12-14 正式验收，最终 Commit 为 `acafdaacb30c38053aa543d317989da615369bb1`。交付 Provider 清理异常保护及资源退出期间直接 Task.cancel() 处理；真实网络清理无限等待仍为 NOT VERIFIED。[WS-02 验收记录](WS-02-SECURITY-DATABASE.md#ws02-04-03-02-正式验收与后续任务)

WS02-04-02 于 2026-12-13 正式验收，最终 Commit 为 `9292a21b304e8fbd06d7cc4c134c20e13fdf92f9`。当时后续任务包括 WS02-04-04 Agent / Evaluation Transaction Contract 和 WS02-05 Idempotency & Database；当前进度见上方及工作组记录。[WS-02 验收记录](WS-02-SECURITY-DATABASE.md#ws02-04-02-正式验收与后续任务)

WS02-03-02 于 2026-12-13 验收，Commit 为 `c70ea0ee25f02a69384b4ee24b0af14793e38551`。交付包括统一授权合同、ACL v1 和 KnowledgeDocument 授权，保留一请求一授权快照的技术决策。Qdrant 和 OpenSearch 权限执行由 WS-04 后续承接，Agent Tool 独立授权上下文由 WS-05 后续承接。已有 P2 和 NOT VERIFIED 事项继续跟踪，详见 [WS-02 验收记录](WS-02-SECURITY-DATABASE.md#ws02-03-02-正式验收与后续任务)。

## 1. 大纲导航

| 工作组 | 主要结果 | 优先级/开发前置 |
|---|---|---|
| [WS-00 Harness](WS-00-HARNESS.md) | Codex 规则、AGENTS.md 规范、任务控制、架构约束、CI/审查 | WS-01 测试基础设施已验收；专项待授权 |
| [WS-01 Infrastructure](WS-01-INFRASTRUCTURE.md) | 测试基础设施、独立资源、环境隔离与可复现构建 | 已正式验收，不决定产品任务执行架构 |
| [WS-02 Security/Database](WS-02-SECURITY-DATABASE.md) | RBAC/租户/ACL、P0 路由、事务、幂等、迁移 | ACCEPTED；生产容量由 WS-08 跟踪，转人工修复待 WS-05 验收，其他交接按责任矩阵推进 |
| [WS-03 LLM Gateway](WS-03-LLM-GATEWAY.md) | 模型/协议、路由、可靠性、Token/成本 | IN_PROGRESS；WS03-IMPL-01 ACCEPTED，真实 Provider E2E 尚未开始 |
| [WS-04 RAG](WS-04-RAG.md) | 解析、索引、混合检索、Reranker、ACL、引用 | 真实 Embedding + ACL + 检索评测 |
| [WS-05 Agent Runtime](WS-05-AGENT-RUNTIME.md) | 产品任务执行、Checkpoint、持久化、调度、恢复及工具/人工介入 | 稳定 Gateway + 隔离测试环境/基础设施合同 + 工具权限 |
| [WS-06 Multi-Agent](WS-06-MULTI-AGENT.md) | Supervisor、委派、通信、共享状态、汇总与冲突恢复 | WS-05 Runtime + 协作评测合同 |
| [WS-07 Evaluation](WS-07-EVALUATION.md) | 模型/Prompt/RAG/Agent/协作质量、Trace、成本、性能 | IN_PROGRESS；PHASE-1 COMPLETED / CLOSED，IMPL-03 ACCEPTED / CLOSED；暂停后续扩展 |
| [WS-08 Deployment](WS-08-DEPLOYMENT.md) | 配置、Secrets、发布、监测、备份恢复、生产验收 | 生产发布等待交付范围内前置验收 |

## 2. 有向依赖与验收门禁

治理文档验收是全部工作组开发的前置。下表是能力依赖，不表示一个工作组的大纲存在就已满足依赖；并行文档设计仍需各自授权，不能直接开发。

| 提供方 | 消费方 | 必须被验收的具体能力 |
|---|---|---|
| GOV-001 | 全部工作组 | 范围、规范、基线与依赖经审查确认 |
| WS-01 | WS-02、WS-03 至 WS-07 | 与开发隔离的测试资源、误连拒绝及有界清理已通过验收 |
| WS-01 | WS-00 | 可安全执行的自动化测试基础设施入口已具备 |
| WS-01 + WS-02 | WS-03 | 隔离环境、模型入口鉴权和日志事务合同 |
| WS-02 | WS-04、WS-05、WS-06 | 租户/资源 ACL、工具权限、事务与幂等合同 |
| WS-03 | WS-04 | 已验证真实 Embedding；Reranker 接入合同按方案需要验收 |
| WS-07 前期交付 | WS-04 | 可用的检索评测工具、标注集与指标合同 |
| WS-01 + WS-03 | WS-05 | 隔离测试环境与基础设施合同、稳定模型/工具协议与取消语义 |
| WS-07 前期交付 | WS-03、WS-05、WS-06 | 模型、Runtime、协作评测协议和预算/性能口径 |
| WS-04 | WS-05、WS-06 的知识场景 | 已授权检索、版本与引用能力；不阻塞无知识依赖的子任务 |
| WS-05 | WS-06 | 可持久化/恢复、授权、幂等和有界取消的 Runtime |
| 各能力组 | WS-07 后期交付 | 实际适配与运行结果，用于系统集成评测与对照 |
| WS-00/01/02/07 与交付能力组 | WS-08 | 发布检查、安全构建、迁移恢复、质量证据及已验收运行能力 |

WS-07 前期交付独立于 RAG/Runtime/协作的最终实现：先通过标注样例和合同适配验证工具，再接入产品。各能力组向 WS-07 提供结果不构成反向阻塞其初期合同；后期汇总验收才依赖实际系统。因此不存在“WS-04 等 WS-07 全部完成、WS-07 又等 WS-04 全部完成”的循环。

WS-01 已验收测试基础设施、独立资源、环境隔离和可复现构建，已为 WS-05 提供隔离测试环境及基础设施合同；WS-05 负责产品 Agent Runtime 的任务执行、Checkpoint、持久化、调度和恢复方案。其他前置合同仍需满足，重大选型仍为 TBD，须专项审查与 ADR 决策。WS-01 不替 WS-05 决定产品任务执行架构，大纲不提前决定队列或新增表。WS-01 验收不代表其他工作组自动获得开发授权。

## 3. 推荐推进波次

1. GOV-001 已验收。
2. WS-01 已验收并封存。
3. WS-02 已正式验收。生产预算由 WS-08 继续跟踪，转人工修复待 WS-05 验收；WS-00 测试门禁及 WS-07 前期评测工具按总控授权推进。
4. WS-03 模型能力验收；WS-02 ACL 与 WS-07 检索工具就绪后开展 WS-04。WS-05 在模型、隔离测试环境与相关合同就绪后开展，无知识场景可先行。
5. WS-05 Runtime 验收后开展 WS-06，以单 Agent/固定流程为对照；WS-07 持续评估。
6. WS-08 设计可提前，实际生产发布等待范围内能力与汇总报告验收、恢复演练和用户授权。

## 4. 交付与验收约定

每组大纲采用相同 16 节，当前事实、目标和未来任务分别描述；未知方案标记 TBD，重大决策走 ADR。测试策略只是未来计划，本轮没有执行测试。

每个能力先有独立任务与允许修改范围，提交基线、变更、测试环境、结果、风险与回退证据后置为 PENDING_ACCEPTANCE。ChatGPT 审查与用户确认之后才标记 ACCEPTED，状态同步到 PROJECT_STATUS。未验收依赖阻碍开发时，记录 BLOCKED、责任方和解除条件；不得借并行之名绕过。

若某能力不进入本期发布，必须显式修改获准范围并关闭相关入口，不能以“后续再做”声称整个 V2.0 已生产验收。GOV-001 只交付此文档体系，不包含 WS-00 配置或任何工作组代码实现。

## 5. GOV-002：独立窗口与交接（ACCEPTED）

每个工作组独立 ChatGPT 窗口；同组续窗按序命名并读取 `WS-XX-HANDOFF.md`。新窗口先读取总控、状态、规范、本索引、WS 大纲、最新任务/交付/验收及已有 HANDOFF，再确认范围与前置能力，由 Codex 只读核验 Git、实现和测试状态，ChatGPT 完成审查并下发已授权任务。各 WS 的大纲、执行、交付、验收和交接记录可按复杂度合并，保持扁平结构和历史可追溯。

本节和 [可复制启动、续窗、基线、交接及关账模板](WORKSTREAM-SESSION-TEMPLATE.md)为负责人正式批准的 GOV-002 交付；完整角色、授权与状态流转见 [开发规范](../DEVELOPMENT_RULES.md)。此处不替代具体任务的负责人授权或正式验收，也不改变既有工作组状态。
