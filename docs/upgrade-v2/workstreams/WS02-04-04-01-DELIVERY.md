# WS02-04-04-01 Agent Log Transaction Isolation

状态：PENDING_REVIEW，真实 PostgreSQL 集成验收待授权。基线：`acafdaacb30c38053aa543d317989da615369bb1`。本子任务不代表 WS02-04-04 整体验收。

## 事务和失败合同

- AgentLogSessionFactory 复用 `app.db.session.AsyncSessionLocal`，包括 WS-01 Case-aware Engine；不创建 Engine 或连接池。Task、Step、Tool 日志的创建和更新各有独立 Session、commit/rollback 和关闭；传入 Agent 的业务 Session 不再传给日志服务。
- Task 创建、终态及 Step 生命周期为关键记录。Shopping Guide 和 Operation Copilot 在节点工作前创建 running Step，完成后更新同一记录；客服工作流保留原有 Step 起止记录。关键持久化错误使用 `AGENT_AUDIT_PERSISTENCE_FAILED`，不静默降级。
- 写工具使用已有 AgentStepLog 的 running 状态登记调用开始，再写入关联的 ToolCallLog 并更新 Step；开始记录失败时不执行工具。业务服务已确认成功后若结果审计失败，错误包含 `business_result=committed`，不回滚业务并中止后续 Agent 节点。未引入新状态、数据库表或迁移。
- Shopping Guide 和 Operation Copilot 的只读工具诊断为可选记录；写入失败记录服务端错误和 metadata 后继续。关键 Task 和 Step 不采用此降级策略。
- Evaluation 执行 Agent 时对关键 AgentAuditError 直接传播并停止后续 Case，不将其转换成普通评测失败；其他 Evaluation Case 的事务行为不变。
- 既有 ModelCallLog 独立事务及底层 Tool 业务事务未改变。Evaluation 逐 Case 事务、Tool 业务事务、Agent Runtime 和幂等仍为后续任务。

## 证据与限制

- 无数据库自动化回归 95 项通过、0 失败、0 跳过，含 1 条既有 Starlette/AnyIO 弃用警告。测试使用模拟 Session 验证日志提交、回滚和关闭边界、业务 Session 待提交数据不被日志提交、关键失败阻断、已提交写工具结果的审计错误、可选诊断失败、Evaluation 审计异常传播和工作流 Step 起止；另运行既有 SSE、认证、ACL 和 ModelCallLog 定向回归。测试替身不代表真实数据库。
- 没有连接 PostgreSQL、启动 Docker、执行迁移或调用真实模型。真实 PostgreSQL 外键、事务隔离、失败窗口及 Case 身份需要新建专属 WS-01 V3 Case 并取得本轮集成验收授权后验证。
- 写工具成功但结果审计持久化失败时，开始 Step 可能保留 running；业务已提交，需按错误及审计记录人工核对。数据库 commit 结果不确定时不能据此断言业务或日志已回滚。
