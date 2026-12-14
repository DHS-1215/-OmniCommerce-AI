# WS02-04-04-01 Task 终态审计 P1 修复

状态：PENDING_REVIEW。基线：`3d37a7facfe9c29d9d0815e5be97bb9ce052a2e3`。

三个正式 Agent 调用链均创建 Task，终态更新为必要操作。客服 Agent 的 Task ID 缺失或按租户查询不到 Task 时返回 `AGENT_AUDIT_PERSISTENCE_FAILED`；导购和运营 Agent 对缺失 ID、Task、服务或 ID 不匹配同样失败关闭。创建异常及终态异常保留原始异常链；日志服务的提交失败继续传播，不回滚业务 Session。Evaluation 保留已有的 Agent 审计异常直接传播合同。

无数据库回归最终 121 项通过、0 失败、0 跳过；1 条既有 Starlette/AnyIO 弃用警告。测试包括三个 Agent 的缺失 ID、Task 不存在、日志提交失败、正常终态、Service/API 传播和 Evaluation 传播。日志 Session 和账户身份均为替身，不构成真实数据库验证。首次 API 测试替身缺少 `info` 导致 1 项失败，补齐替身后通过。

静态核对：AgentLogSessionFactory 即 Case-aware `AsyncSessionLocal`；业务和日志 Session 共用该 Engine。当前工厂显式设置 `pool_pre_ping=True`，未显式设置 pool_size 或 max_overflow；实际池类型、容量和部署配置尚未验证。并发认证请求可能在持有业务连接时等待同池日志连接，应在经授权的专属 WS-01 PostgreSQL Case 中验证池饱和、超时、失败传播及 checkout/checkin 恢复；本轮没有操作 PostgreSQL、Docker 或迁移。
