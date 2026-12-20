# WS07-IMPL-01-FIX-02 修复记录

状态为 PENDING_REVIEW。任务针对旧 HTTP 失败信息兼容和新 Result 数据最小化。

Evaluator 已知固定失败原因与稳定代码通过受控映射持久化，包括缺少 question、工具禁止、期望不匹配和无法判定。附带的动态文本不可信，不直接写入；未知 Evaluator 失败使用通用诊断，未知异常保留 UNKNOWN 并使用通用描述。错误代码依据 Evaluator 返回的受控前缀判定。既有 AgentAuditError 的传播合同保持不变。

新 Result 的 result_payload 采用枚举白名单，仅允许已知 Agent 终态和已知评测错误代码。模型回答、工具调用参数和返回体不会作为完整 payload 保存。计算器仍在内存中读取完整响应。output_summary 保持原来的 flatten 和 800 字符截断规则，在截断前移除工具字段、凭据字段及不可信错误详情。摘要可能仍包含回答或输入的前 800 字符，这不是完整脱敏合同。Dataset 快照、历史 Result 和历史 payload 不回填、不清理。

RAG、Agent 的公开 HTTP 测试覆盖缺失 question、禁止工具、期望不匹配、未知异常、Result/Report 查询、合成秘密标记、长回答、工具 Payload 和指标使用完整内存回答。最终结果为 134 passed、0 failed、0 skipped，1 条 Starlette/AnyIO 弃用警告。SQLite、Mock 和进程内 ASGI 不代表 PostgreSQL 集成验证。初次新增测试因替身方法签名错误产生 2 项失败，修正后回归通过。

latency_ms 在未知时为 None，EvaluationResultResponse 的可空字段允许该值；旧消费者可能观察到从 0 到 null 的变化。真实 PostgreSQL、Provider 和历史数据的安全治理仍为 NOT VERIFIED。
