# WS07-IMPL-02-01 交付

**ACCEPTED / CLOSED**：ChatGPT 独立技术验收通过，项目负责人于 2026-12-19 正式批准。正式验收证据为 279 passed / 0 failed / 0 skipped，P0：0，阻断性 P1：0。[正式验收](WS07-IMPL-02-01-ACCEPTANCE.md)

Case 开始前独立提交 Case Execution。每次 Gateway 逻辑调用分配 UUID，最终日志在原 AuditSessionLocal 事务中同时写入逻辑调用 ID 和 Case Execution ID。可见的 Case Result、计数和 Execution 终态由原 Case 事务提交。Result 写入失败后尽力将仍处于 RUNNING 的 Execution 标为 UNKNOWN，保留原异常和独立提交的模型日志。进程中断或数据库不可达仍可能留下 RUNNING。

WS-07 变更包括 Evaluation ORM、Repository、Run Service、迁移及测试。WS-03 接线包括 Gateway 内部调用、请求私有属性、作用域绑定和 ModelCallLog Service/ORM。现有公开请求复用 Gateway Pydantic 模型，Internal ID 用 PrivateAttr 支持服务端携带。RAG 和 Agent 内部各自构造请求，使用单个标准库 ContextVar 在 Case 调用期间传递，Gateway 绑定副本并检查租户和生命周期，退出时复位。调用方 JSON 无法写入该属性。未改 Router、Provider、公开 API 或流清理实现。

复用日志 provider、model_name、call_type 分别保存实例 ID、上游模型和操作。路由元数据保存内部模型、能力/策略版本、选择来源并补充 provider_type。供应商报告模型单独记录，无报告时不填；Evaluation 审计仅保留受控元数据并省略输入输出摘要和动态错误详情，坐标关联不复制 Prompt、回答或 Tool 内容。

迁移为 `f15_evaluation_runs → f16_evaluation_case_execution`。复合外键约束 Execution 与 Run、Result 与 Execution、同租户日志与 Execution。Execution 复用 f15 的版本成员触发器函数。唯一逻辑调用 ID 和可空关联列保留历史行。回退会移除新关联信息，实际执行应以单独授权的恢复方案为准。静态核查业务与审计工厂由同一个数据库目标配置生成，连接池彼此独立。

定向执行 **279 passed，0 failed，0 skipped，1 条 Starlette/AnyIO 弃用警告**。SQLite 共享内存、多连接独立读回、Mock Provider 和进程内 ASGI 覆盖并发 Run 复用 request_id、每 Case 两种调用、租户和无效 ID 拒绝、Result 事务失败后审计存留、公共 Schema、Gateway 错误与 SSE 回归。Alembic 检查单一 Head，PostgreSQL 升降级 SQL 离线生成通过。真实 PostgreSQL 的 FK、触发器、连接故障和并发锁行为 **NOT VERIFIED**，由 IMPL-03 验证；真实 Provider 未调用。成功日志的既有 retry_count=0 不作为真实重试计量。

在 backend 以合成 JWT、不可连接的 PostgreSQL 目标和空 LLM_API_KEY 执行：

```powershell
.\.venv-ws01\Scripts\python.exe -B -m pytest -q -p no:cacheprovider --tb=short tests/test_evaluation_run_persistence.py tests/test_llm_gateway.py tests/test_model_transaction_unit.py tests/test_provider_stream_cleanup.py tests/test_sse_lifecycle.py tests/test_ws03_parameter_boundary.py tests/test_ws02_route_security.py tests/test_evaluation_case_transaction.py tests/test_evaluation_tool_policy.py tests/test_evaluation_denial_chain.py tests/test_evaluation_statistics_contract.py tests/test_agent_evaluation_terminal.py tests/test_agent_log_isolation.py tests/test_evaluation_metrics.py
```

Git 起止为 `feature/v2-governance-foundation`、`b578efc893204c502d1547b14c3ac797cb7fe914`，暂存区为空。`git diff --check` 通过。跟踪文件修改 46 → 48，未跟踪文件 97 → 103。新增状态条目为 ModelCallLog ORM 和 Service 两处跟踪修改，以及迁移、内部上下文模块和四份任务文档。其余任务编辑落在已有工作区修改中。
