# WS02-05-05 其他写入口适配评估

## 总控最终责任矩阵

WS02-05-05 为 **ASSESSMENT_COMPLETED**，按本轮矩阵分配责任。接收回执仍为 **HANDOFF_PENDING**，转人工修复为 **TRANSFERRED_TO_WS05 / PENDING_WS05_ACCEPTANCE**。

| 业务领域 | 功能负责人 | WS-02 保留责任 |
| --- | --- | --- |
| Prompt | WS-02 | 权限、版本、激活、回滚、数据库事务 |
| Content | WS-05 | 数据库权限、事务、幂等及持久化合同 |
| Evaluation | WS-07 | 通用数据库事务与授权基础 |
| Knowledge / RAG | WS-04 | ACL、租户及数据库授权合同 |
| Agent Runtime | WS-05 | 数据库权限、事务及幂等基础 |
| 生产连接预算 | WS-08 | 无新增开发责任 |

Content 包含商品文案、活动文案、内容规则审核、内容资产版本及人工审批。WS-05 负责业务流程及 Agent 编排，WS-03 负责模型调用，WS-02 负责持久化、授权、事务和幂等合同。Knowledge 跨 PostgreSQL、MinIO、Qdrant、OpenSearch 的一致性、补偿与恢复由 WS-04 负责。Evaluation 业务语义由 WS-07 负责，Agent 执行由 WS-05 负责。Prompt 数据库治理留在 WS-02。

已覆盖工单 HTTP 创建、售后 HTTP 创建及其对应 Agent 写 Tool，包含同 Key 重放及冲突合同。尚未覆盖 Knowledge 跨存储上传、Content 其他写入口、Prompt 其他写操作、Evaluation 业务运行结果及其他尚未接入统一幂等服务的入口。

以下为裁定前评估及建议，按历史保留。


评估已完成。下表登记后续责任和验收边界。各项接收回执尚未找到，交接状态统一为 **HANDOFF_PENDING**。

| 入口 | 后续责任 |
| --- | --- |
| 工单、售后 HTTP 与对应客服 Tool | 已验收入口由 WS-02 维护，Agent 调度及人工介入由 WS-05 负责 |
| 知识文档上传、检索和问答 | WS-04 核对重复入库、跨存储补偿及检索授权边界 |
| 内容生成、审阅及资产状态变更 | 内容业务模块确认重复意图和状态转换，具体负责人待指派，WS-03 协作模型合同 |
| Prompt 管理、版本生命周期、渲染 | WS-03 核对版本及模型调用合同，WS-02 维护已验收的授权合同 |
| 评测 Case 与 RAG/Agent 运行 | WS-07 确认重跑、运行标识及重复结果处理 |
| Agent 对话、Tool 调度及人工转接 | WS-05 核对重试、任务恢复，并验收工作区内已获独立复核的转人工映射修复及两项既有定向测试 |
| LLM 聊天、Embedding、登录 | WS-03 核对模型调用及网关成本和重试边界，登录归 WS-02 认证 |
| 生产部署与全局连接容量 | WS-08 提供实际部署配置与生产容量签核，专属 Case 测试记录仅覆盖隔离环境 |

状态：ASSESSMENT_COMPLETED，待技术及负责人审查；WS-02 整体 IN_PROGRESS。2026-12-17。此评估不扩展 WS02-05-03 的既定范围，也不将未接入解释为已经具备幂等性。

| 入口及实际行为 | 重复提交影响 | 建议 |
| --- | --- | --- |
| `POST /tickets`、`POST /aftersales`、客服 Agent 对应写 Tool | 同一业务动作可能生成重复资源 | WS02-05-03 已验收同 Key 保护；真实提交断连等证据限制见 WS02-05-04 执行记录。 |
| `POST /knowledge/documents/upload` | 上传后涉及对象存储、向量库与数据库写入；重复操作和部分成功存在跨存储一致性风险 | 不复用仅 PostgreSQL 原子提交的现有实现；登记至知识入库/跨存储责任组，需业务操作身份及补偿设计。当前静态事实不足以证明具体重复故障，未判定新 P1。 |
| `POST /content/generate/*` | `ContentGenerationService` 创建 asset 并 commit，重复调用可能产生多个资源与模型成本 | 需产品确认重复生成是否视为新意图及是否需要重放；暂不引入通用幂等，记录后续合同。 |
| `POST /content/assets/{id}/submit-review`、`approve`、`reject` | 会修改内容状态和审阅记录；重复状态转换及竞争需要逐操作合同 | 后续由内容工作组结合状态机及并发规则评估；不能仅以是否 POST 推断安全或损坏。 |
| Prompt 模板及版本的创建、更新、启停、删除 | 创建可能出现重复版本；状态变更与并发依赖现有约束 | 后续 Prompt 责任组按版本冲突、状态转换和审计合同评估；不直接套用工单事务。 |
| Evaluation `/cases` 创建、修改、删除及 `/rag/run`、`/agents/run` | 可产生评测 Case 或结果；重试可能产生多条运行结果 | 保留现有 Case 事务合同；由评测工作组明确 run 身份、重跑与去重语义。 |
| Agent 导购及运营聊天 | 产生 Task / Step / Tool / ModelCall 审计记录，运营 SQL 工具具有独立安全边界 | 不将日志去重等同于业务幂等；写工具及执行范围依现有策略，后续由 Agent 工作组处理调度和恢复。 |
| `/knowledge/search`、`/knowledge/ask`、`/llm/chat`、`/llm/embeddings`、`/prompts/render`、`/content/review`、`/auth/login` | 非业务资源创建；部分会产生日志、模型成本或认证副作用 | 本次明确排除业务创建幂等改造；不表示其诊断、成本或认证风险不存在。 |

代码入口以 `backend/app/api/v1` 中路由为准；仓库中未发现订单创建 HTTP 路由，不能据此认定其他系统没有订单写入口。外部调用方、部署配置和实际业务影响 NOT VERIFIED。未连接数据库或运行测试，本报告为源码盘点。

本项 DoD：盘点各组入口、说明重复影响及去向、保留证据边界，并由负责人确认后续责任归属；本报告不授权开发跨存储补偿、通用幂等或其他工作组功能。
