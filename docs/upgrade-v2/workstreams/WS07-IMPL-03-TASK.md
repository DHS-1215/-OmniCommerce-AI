# WS07-IMPL-03 PostgreSQL 隔离验证与 Mock E2E

项目负责人已在任务对话确认授权。测试目标为 WS-01 专属 PostgreSQL Case，执行范围包括环境预检、f14 → f16 升级、约束与并发隔离、独立审计事务、连接归还、Mock E2E 和专属资源清理。详见 [启动审查报告](WS07-IMPL-03-STARTUP-REVIEW-01.md)。

经身份和隔离核验后，以现有 ASGI 客户端执行 Evaluation HTTP → EvaluationRunService → CaseExecution → Mock Evaluator → Gateway → MockProvider → ModelCallLog → EvaluationResult → Run Statistics。覆盖 Chat 和 Embedding、提交失败后审计日志保留，以及正常、异常和取消时的连接归还。提交结果不能确认时记为 UNKNOWN。

授权限于任务书约定的测试、验证和文档范围。若专属目标未经证实，按任务停止条件停止。实际执行状态见 [交付记录](WS07-IMPL-03-DELIVERY.md)。
