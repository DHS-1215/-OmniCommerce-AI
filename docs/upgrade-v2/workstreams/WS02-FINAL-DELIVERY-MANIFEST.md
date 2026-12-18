# WS-02 精确 Git Allowlist

父基线 `7a2b37d53e52e666df55c28069cf5cbcfcce8e4f`，分支 `feature/v2-governance-foundation`。执行前暂存区为空，工作区有 30 个已跟踪修改和 111 个未跟踪文件。实际交付 Commit 以包含本清单的 Git 提交为准。

| 文件 | 归属 | 内容 | 纳入理由 | 其他工作组改动 | 提交方式 |
| --- | --- | --- | --- | --- | --- |
| `backend/app/agents/customer_service/service.py` | WS-02 | 业务、审计及幂等实现 | 构成交付运行路径 | 无其他组独立改动 | 整文件 |
| `backend/app/agents/customer_service/workflow.py` | WS-02 | 业务、审计及幂等实现 | 构成交付运行路径 | 无其他组独立改动 | 整文件 |
| `backend/app/api/v1/aftersales.py` | WS-02 | 业务、审计及幂等实现 | 构成交付运行路径 | 无其他组独立改动 | 整文件 |
| `backend/app/api/v1/agents.py` | WS-02 | 业务、审计及幂等实现 | 构成交付运行路径 | 无其他组独立改动 | 整文件 |
| `backend/app/api/v1/tickets.py` | WS-02 | 业务、审计及幂等实现 | 构成交付运行路径 | 无其他组独立改动 | 整文件 |
| `backend/app/core/config.py` | WS-02 | 业务、审计及幂等实现 | 构成交付运行路径 | 无其他组独立改动 | 整文件 |
| `backend/app/core/exceptions.py` | WS-02 | 业务、审计及幂等实现 | 构成交付运行路径 | 无其他组独立改动 | 整文件 |
| `backend/app/db/session.py` | WS-02 | 业务、审计及幂等实现 | 构成交付运行路径 | 无其他组独立改动 | 整文件 |
| `backend/app/main.py` | WS-02 | 业务、审计及幂等实现 | 构成交付运行路径 | 无其他组独立改动 | 整文件 |
| `backend/app/models/__init__.py` | WS-02 | 业务、审计及幂等实现 | 构成交付运行路径 | 无其他组独立改动 | 整文件 |
| `backend/app/schemas/agent.py` | WS-02 | 业务、审计及幂等实现 | 构成交付运行路径 | 无其他组独立改动 | 整文件 |
| `backend/app/services/agent_log_transaction.py` | WS-02 | 业务、审计及幂等实现 | 构成交付运行路径 | 无其他组独立改动 | 整文件 |
| `backend/app/services/model_call_log_service.py` | WS-02 | 业务、审计及幂等实现 | 构成交付运行路径 | 无其他组独立改动 | 整文件 |
| `backend/app/tools/aftersale_tools.py` | WS-02 | 业务、审计及幂等实现 | 构成交付运行路径 | 无其他组独立改动 | 整文件 |
| `backend/app/tools/base.py` | WS-02 | 业务、审计及幂等实现 | 构成交付运行路径 | 无其他组独立改动 | 整文件 |
| `backend/app/tools/ticket_tools.py` | WS-02 | 业务、审计及幂等实现 | 构成交付运行路径 | 无其他组独立改动 | 整文件 |
| `backend/app/agents/customer_service/write_outcomes.py` | WS-02 | 业务、审计及幂等实现 | 构成交付运行路径 | 无其他组独立改动 | 整文件 |
| `backend/app/core/idempotency_command.py` | WS-02 | 业务、审计及幂等实现 | 构成交付运行路径 | 无其他组独立改动 | 整文件 |
| `backend/app/core/idempotency_contract.py` | WS-02 | 业务、审计及幂等实现 | 构成交付运行路径 | 无其他组独立改动 | 整文件 |
| `backend/app/core/idempotency_runtime.py` | WS-02 | 业务、审计及幂等实现 | 构成交付运行路径 | 无其他组独立改动 | 整文件 |
| `backend/app/models/idempotency.py` | WS-02 | 业务、审计及幂等实现 | 构成交付运行路径 | 无其他组独立改动 | 整文件 |
| `backend/app/services/idempotency_transaction_service.py` | WS-02 | 业务、审计及幂等实现 | 构成交付运行路径 | 无其他组独立改动 | 整文件 |
| `backend/app/services/idempotent_customer_creation.py` | WS-02 | 业务、审计及幂等实现 | 构成交付运行路径 | 无其他组独立改动 | 整文件 |
| `backend/app/tools/write_transaction.py` | WS-02 | 业务、审计及幂等实现 | 构成交付运行路径 | 无其他组独立改动 | 整文件 |
| `backend/tests/test_agent_log_isolation.py` | WS-02 | 授权事务、幂等或双池回归 | 验证交付合同 | 无其他组独立改动 | 整文件 |
| `backend/tests/test_agent_logs_postgres.py` | WS-02 | 授权事务、幂等或双池回归 | 验证交付合同 | 无其他组独立改动 | 整文件 |
| `backend/tests/test_write_tool_transactions.py` | WS-02 | 授权事务、幂等或双池回归 | 验证交付合同 | 无其他组独立改动 | 整文件 |
| `backend/tests/test_ws01_session_factory.py` | WS-02 | 授权事务、幂等或双池回归 | 验证交付合同 | 无其他组独立改动 | 整文件 |
| `backend/tests/test_audit_pool_isolation.py` | WS-02 | 授权事务、幂等或双池回归 | 验证交付合同 | 无其他组独立改动 | 整文件 |
| `backend/tests/test_audit_pool_postgres.py` | WS-02 | 授权事务、幂等或双池回归 | 验证交付合同 | 无其他组独立改动 | 整文件 |
| `backend/tests/test_customer_http_outcomes.py` | WS-02 | 授权事务、幂等或双池回归 | 验证交付合同 | 无其他组独立改动 | 整文件 |
| `backend/tests/test_customer_write_audit_outcomes.py` | WS-02 | 授权事务、幂等或双池回归 | 验证交付合同 | 无其他组独立改动 | 整文件 |
| `backend/tests/test_idempotency_commands.py` | WS-02 | 授权事务、幂等或双池回归 | 验证交付合同 | 无其他组独立改动 | 整文件 |
| `backend/tests/test_idempotency_primitives.py` | WS-02 | 授权事务、幂等或双池回归 | 验证交付合同 | 无其他组独立改动 | 整文件 |
| `backend/tests/test_idempotency_transaction_service.py` | WS-02 | 授权事务、幂等或双池回归 | 验证交付合同 | 无其他组独立改动 | 整文件 |
| `backend/tests/test_idempotent_customer_entrypoints.py` | WS-02 | 授权事务、幂等或双池回归 | 验证交付合同 | 无其他组独立改动 | 整文件 |
| `backend/tests/test_write_commit_outcome.py` | WS-02 | 授权事务、幂等或双池回归 | 验证交付合同 | 无其他组独立改动 | 整文件 |
| `infra/test-safety/ws02_dual_pool_probe.py` | WS-02 | 专属 Case 探针或运行预检 | 追溯隔离验收记录 | 无其他组独立改动 | 整文件 |
| `infra/test-safety/ws020504_case_probe.py` | WS-02 | 专属 Case 探针或运行预检 | 追溯隔离验收记录 | 无其他组独立改动 | 整文件 |
| `infra/test-safety/ws020504_fault_matrix.py` | WS-02 | 专属 Case 探针或运行预检 | 追溯隔离验收记录 | 无其他组独立改动 | 整文件 |
| `infra/test-safety/ws020504_pg_matrix.py` | WS-02 | 专属 Case 探针或运行预检 | 追溯隔离验收记录 | 无其他组独立改动 | 整文件 |
| `infra/test-safety/ws020504_runtime_launch.py` | WS-02 | 专属 Case 探针或运行预检 | 追溯隔离验收记录 | 无其他组独立改动 | 整文件 |
| `infra/test-safety/ws020504_runtime_preflight.py` | WS-02 | 专属 Case 探针或运行预检 | 追溯隔离验收记录 | 无其他组独立改动 | 整文件 |
| `infra/test-safety/test_ws020504_runtime_preflight.py` | WS-02 | 专属 Case 探针或运行预检 | 追溯隔离验收记录 | 无其他组独立改动 | 整文件 |
| `docs/upgrade-v2/workstreams/WS-02-SECURITY-DATABASE.md` | WS-02 / 治理 | 状态、验收或交接证据 | 归档正式裁定 | 无其他组独立改动 | 整文件 |
| `docs/upgrade-v2/workstreams/WS-08-DEPLOYMENT.md` | WS-08 / 总控交接 | 生产容量移交登记 | 记录总控指定接收方 | 无其他组独立改动 | 整文件 |
| `docs/upgrade-v2/workstreams/WS02-04-04-02-DELIVERY.md` | WS-02 / 治理 | 状态、验收或交接证据 | 归档正式裁定 | 无其他组独立改动 | 整文件 |
| `docs/upgrade-v2/workstreams/WS02-05-03-IMPLEMENTATION.md` | WS-02 / 治理 | 状态、验收或交接证据 | 归档正式裁定 | 无其他组独立改动 | 整文件 |
| `docs/upgrade-v2/workstreams/WS02-05-04-EXECUTION.md` | WS-02 / 治理 | 状态、验收或交接证据 | 归档正式裁定 | 无其他组独立改动 | 整文件 |
| `docs/upgrade-v2/workstreams/WS02-05-04-RUNTIME-PREFLIGHT.md` | WS-02 / 治理 | 状态、验收或交接证据 | 归档正式裁定 | 无其他组独立改动 | 整文件 |
| `docs/upgrade-v2/workstreams/WS02-05-04-TEST-DESIGN.md` | WS-02 / 治理 | 状态、验收或交接证据 | 归档正式裁定 | 无其他组独立改动 | 整文件 |
| `docs/upgrade-v2/workstreams/WS02-05-05-WRITE-ENTRY-ASSESSMENT.md` | WS-02 / 治理 | 状态、验收或交接证据 | 归档正式裁定 | 无其他组独立改动 | 整文件 |
| `docs/upgrade-v2/workstreams/WS02-POOL-CONTENTION-CLOSEOUT.md` | WS-02 / 治理 | 状态、验收或交接证据 | 归档正式裁定 | 无其他组独立改动 | 整文件 |
| `docs/upgrade-v2/workstreams/WS02-FINAL-DELIVERY-MANIFEST.md` | WS-02 / 治理 | 状态、验收或交接证据 | 归档正式裁定 | 无其他组独立改动 | 整文件 |
| `backend/app/agents/customer_service/nodes.py` | WS-02 / WS-05 | 写结果与审计 | 保留三态和协调逻辑 | 有，排除转人工类别改动 | 仅暂存 WS-02 内容 |
| `docs/upgrade-v2/PROJECT_STATUS.md` | WS-02 / 共享治理 | WS-02 当前裁定与索引 | 同步整体状态 | 有，其他工作组及旧段落留在工作区 | 仅暂存 WS-02 内容 |
| `docs/upgrade-v2/workstreams/README.md` | WS-02 / 共享治理 | WS-02 当前裁定与索引 | 同步整体状态 | 有，其他工作组及旧段落留在工作区 | 仅暂存 WS-02 内容 |
| `backend/alembic/versions/f14_idempotency_records.py` | WS-02 | f14 幂等记录表 | 持久化同 Key 合同 | 无其他组独立改动 | 整文件 |

`backend/app/db/session.py` 的未提交差异为独立 Engine、Pool 及 Session Factory。沿用父提交的 WS-01 Case 身份与连接校验。逐块核对后整文件纳入。`backend/pyproject.toml` 的依赖上界、Python 工具链及测试依赖分组归环境依赖工作，整文件排除，`backend/.python-version` 和 `backend/uv.lock` 同样排除。

WS-05 的 `manual_handoff` 类别映射及 `backend/tests/test_customer_handoff_ticket.py` 仍在工作区。WS-01 的恢复入口、生命周期、恢复测试及其余基础设施、Secret Broker 和 OpenSearch 文件留在工作区。历史恢复证据仍可随正式记录查阅，重放独立恢复时需相应 WS-01 制品。协议故障代理及其试验测试只作历史实验，留在工作区。其余无关资产、压缩包、原技术报告、临时材料与凭据均不在清单内。
