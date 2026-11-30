# WS-05 Agent Runtime

更新日期：2026-11-30。状态：NOT_STARTED。本文是 GOV-001 的规划交付，不代表工作组已启动或能力已验收。事实证据分级见 [基线报告](../BASELINE_REPORT.md)，统一约束见 [开发规范](../DEVELOPMENT_RULES.md)，依赖见 [工作组索引](README.md)。

## 1. 工作组目标

将独立产品 Agent 工作流升级为可持久化、可恢复、可取消和可审计的 Runtime，并控制工具副作用与权限。

## 2. 当前系统基线

现有客服、导购、运营 LangGraph workflow 及 task/step/tool 日志；没有证明实现持久化 Checkpoint、长期 Memory、重启恢复或人工恢复语义。

## 3. 已有能力

已有 State、节点、条件边、Service 和工具封装；agent_task 等记录可辅助追踪。日志表存在不等于可从中安全重放任务。

## 4. 当前缺陷

运行状态与日志/业务写入边界需统一；Memory 与租户权限未建立已验证合同；工具重试、并发执行、取消和恢复可能重复副作用。

## 5. 本次开发范围

负责产品 Agent Runtime 的任务执行、Checkpoint、持久化、调度和恢复方案；范围还包括 LangGraph、Agent State、Memory、Tool Calling/权限/幂等、Human-in-the-loop、超时取消和 Agent Trace。

## 6. 明确不做的内容

不将本组当 Coding Harness；不实现 Supervisor 协作或擅自换框架，不默认开放工具执行；不在未决存储方案下创建新表，不把会话摘要称为已实现长期 Memory。

## 7. 目标技术架构

请求身份/预算 → 有界任务状态机 → Checkpoint 与任务生命周期 → 经授权工具 → 人工审批/恢复 → 输出与 Trace。状态、日志、业务副作用需要明确提交与恢复顺序。

## 8. 核心技术选型及理由

优先在现有 LangGraph 上评审；Checkpointer、Memory 保留/检索、任务执行基础设施和恢复一致性为 TBD。以可恢复性、租户隔离、兼容和运营成本比较，不单凭框架示例选型。

## 9. 相关代码模块

已存在 `backend/app/agents/customer_service/`、`shopping_guide/`、`operation_copilot/`、`tools/`、`models/agent.py`、`services/agent_task_service.py`、`services/agent_step_log_service.py`、`services/tool_call_log_service.py`。

## 10. 前置依赖

GOV-001、WS-01 提供并验收的隔离测试环境及基础设施合同、WS-02 工具权限与事务幂等、WS-03 稳定模型合同、WS-07 Runtime 评测协议；涉及知识工具另等 WS-04。产品任务执行、Checkpoint、持久化、调度和恢复方案由 WS-05 负责，重大选型经专项审查与 ADR 决策；WS-01 不替代该责任。

## 11. 下游依赖

WS-06 委派/共享状态必须依赖本组恢复、预算和 Trace；WS-07 获取步骤与任务指标；WS-08 获取重启恢复和人工处理手册。

## 12. 开发任务规划

1. 清点任务状态和副作用，设计运行/暂停/恢复/终止合同。
2. 审查 Checkpoint、Memory 与持久化方案并 ADR 决策。
3. 接入模型工具合同，实施授权、幂等、人工审批和有界重试。
4. 验证进程重启、取消竞争、恢复及 Trace，再交 WS-06 使用。

## 13. 测试策略

隔离环境模拟节点异常、进程中断、Checkpoint 写失败、工具成功后失联、人工拒绝/过期、取消与完成竞争、重复请求及跨租户恢复。断点重放不得重复业务副作用。

## 14. 验收标准

已确认完成/失败/取消/暂停可区分；恢复有明确边界和审计；未授权工具不可执行；重复执行无重复副作用；Memory 有租户隔离与清除合同；Agent Trace 可关联模型与工具。数值 SLA 待 WS-07 定义。

## 15. 交付物

Runtime 与状态合同、Checkpoint/Memory ADR、后续实现、工具权限/幂等清单、恢复与人工操作手册、故障评测记录。

## 16. 风险和遗留问题

恢复后的外部状态变化、日志与 Checkpoint 不一致、Memory 隐私、人工审批等待耗尽资源。持久化后端、执行器与新 schema 均 TBD，现有 agent_task 不被默认认定为满足所有需求。
