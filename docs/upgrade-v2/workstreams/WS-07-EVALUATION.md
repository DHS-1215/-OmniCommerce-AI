# WS-07 Evaluation 与可观测性

当前状态：**WS-07 PHASE-1 COMPLETED / CLOSED**，WS-07 整体保持 **IN_PROGRESS**。负责人已批准 **WS07-IMPL-01 ACCEPTED**、**WS07-IMPL-02-01、WS07-IMPL-02-02 和 WS07-IMPL-03 ACCEPTED / CLOSED**。暂停 WS-07 后续扩展，不启动新的 IMPL 任务。成果仍在工作区，未指定验收 Commit。[IMPL-01 验收](WS07-IMPL-01-ACCEPTANCE.md) · [IMPL-02-01 验收](WS07-IMPL-02-01-ACCEPTANCE.md) · [IMPL-02-02 验收](WS07-IMPL-02-02-ACCEPTANCE.md) · [IMPL-03 验收](WS07-IMPL-03-ACCEPTANCE.md)

真实提交断连与首次 Run 启动同时竞争为 NOT VERIFIED，取消后 Execution 状态为 P2。原 FAILED_UNKNOWN Run 的 Bootstrap 凭据文件仍存在，撤销状态 NOT VERIFIED。[交接](WS07-IMPL-03-HANDOFF.md)

以下为 2026-11-30 GOV-001 历史规划，原状态 NOT_STARTED。事实证据分级见 [基线报告](../BASELINE_REPORT.md)，统一约束见 [开发规范](../DEVELOPMENT_RULES.md)，依赖见 [工作组索引](README.md)。

## 1. 工作组目标

建立横向质量证据，覆盖模型、Prompt、RAG、Agent 和 Multi-Agent，并关联 Trace、性能和 Token 成本，支撑选型与验收。

## 2. 当前系统基线

已有 RAG/Agent 评测执行、用例结果持久化和确定性词法指标；不代表具备语义 Judge、A/B 或完整遥测。observability 当前仅初始化文件。

## 3. 已有能力

已有 evaluation models/service/API、metrics、rag_eval、agent_eval，及 request_id/模型/检索/步骤日志。现有实现可做基线，但未在本轮运行。

## 4. 当前缺陷

词法相关性/忠实性指标可能虚高；评测测试可能写入应用数据；数据集版本、独立留出、统计误差、真实成本和跨链 Trace 未得到验证。

## 5. 本次开发范围

模型评测、Prompt Evaluation、RAG/Agent/Multi-Agent Evaluation、测试数据集、自动化、LLM Judge、A/B Testing、OpenTelemetry、Trace、Token 成本及性能指标。

## 6. 明确不做的内容

不以 LLM Judge 作为唯一真值，不用训练/调参集冒充留出集，不未经授权流量分组或调用付费模型，不在 GOV-001 运行评测或采集真实用户内容。

## 7. 目标技术架构

先定义版本化数据集、指标与结果合同；提供可独立运行的检索/运行时评测工具，再随 WS-03/04/05/06 接入。遥测通过受控脱敏采样关联 request/trace/model/tool，最终形成可比较报告。

## 8. 核心技术选型及理由

保留确定性指标作可复现基线，补人工标注及校准后的 Judge；Judge 模型、数据集存储、OpenTelemetry 后端和 A/B 分流方式为 TBD。以可信度、漂移、隐私、成本和可重复性选型。

## 9. 相关代码模块

已存在 `backend/app/evaluations/`、`services/evaluation_service.py`、`repositories/evaluation_repository.py`、`models/evaluation.py`、`api/v1/evaluations.py`、`core/middleware.py`、`services/model_call_log_service.py`、`observability/`。

## 10. 前置依赖

GOV-001 后可设计合同；执行/持久化评测等待 WS-01 隔离和 WS-02 数据访问合同；真实 Judge 等待 WS-03 对应能力与调用授权。协议/工具不依赖业务组最终实现，系统结果随组验收后接入。

## 11. 下游依赖

WS-03 模型选型、WS-04 检索优化、WS-05 Runtime、WS-06 协作需要本组分阶段合同与工具；WS-08 需要汇总质量/性能/成本和生产监测标准。

## 12. 开发任务规划

1. 定义数据许可、版本、划分、人工标注和验收阈值流程。
2. 交付检索评测工具及 Agent/协作合同，用标注样例验证计算口径。
3. 随模型、RAG、Runtime、协作能力分批接入；校准 Judge 并审查 A/B。
4. 接入 OpenTelemetry/Trace 和成本指标，形成留出集对比与发布报告。

## 13. 测试策略

使用确定标注验证指标计算，检测数据泄漏、Judge 偏差和版本漂移；重复运行报告误差、缺失值、样本量与失败率。遥测验证脱敏、采样、关联和监测失效；付费评测有预算和独立标签。

## 14. 验收标准

各能力有数据集版本、模型/Prompt 版本、基线及留出结果；指标含定义和误差；Judge 与人工一致性经校准；Trace 贯通且无秘密；延迟分位数、失败率、Token/成本可追溯。数值门槛先评审后填写，当前 TBD。

## 15. 交付物

评测合同、数据集管理和标注规范、分阶段工具、Judge 校准报告、遥测方案及后续实现、质量/成本/性能验收报告。

## 16. 风险和遗留问题

隐私/版权、偏置、指标投机、样本不足与遥测高开销；真实 A/B 有业务风险需独立审批。微调必要性仅在此处对 Prompt/RAG 等替代方案比较后形成建议，不能提前决定。
