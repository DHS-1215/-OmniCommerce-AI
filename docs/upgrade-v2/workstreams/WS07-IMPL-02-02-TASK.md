# WS07-IMPL-02-02 Evaluation Usage / Cost / Latency 与统计完整性

项目负责人已在任务对话授权实施。范围依据 [启动审查](WS07-IMPL-02-02-STARTUP-REVIEW-01.md) 与 [上一任务交接](WS07-IMPL-02-01-HANDOFF.md)。

在现有 Run 查询中提供 Case 和 Run 级已记录调用统计。以同租户 Case Execution 关联 ModelCallLog，保留 Input、Output、Total 的独立已知小计和分母。保留零值，缺失值用 NULL 表达，失败调用纳入分母。没有独立预期调用登记时，Usage 有已知值为 PARTIAL，否则为 UNKNOWN。Trace 为 UNKNOWN，原因为 NO_EXPECTED_CALL_REGISTRY。Cost 为 UNKNOWN，金额和币种均为 NULL。

每条日志保留原始毫秒延迟。以 Execution 起止时间计算 Case 墙钟延迟，Run 只汇总有效样本并给出样本数。复用现有 Run 读取授权，保持 Result / Report 语义。

实施范围为 Evaluation Run Repository、Service、Schema、API、对应测试和任务文档。Gateway、Provider、SSE、ModelCallLog ORM、质量 Metrics Registry、数据库模型、迁移和 WS-02 合同均在本任务范围外。独立调用登记、真实账单、Streaming Usage、真实 Provider 和真实 PostgreSQL 专项验证另行推进。
