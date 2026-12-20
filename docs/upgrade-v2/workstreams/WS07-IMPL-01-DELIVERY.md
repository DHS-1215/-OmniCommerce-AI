# WS07-IMPL-01 交付记录

## 正式验收

2026-12-19，ChatGPT 完成最终技术验收，项目负责人正式批准 **WS07-IMPL-01 = ACCEPTED**。最终定向回归 166 passed、0 failed、0 skipped，使用 SQLite 内存、Mock 和进程内 ASGI；真实 PostgreSQL、真实 Provider 和生产环境未因此验证。历史结果与 P2 遗留事项保留。代码和交付文件仍未提交，未指定验收 Commit；WS-07 整体为 IN_PROGRESS。

下列各阶段待审描述为历史记录。

## FIX-04 补充

Evaluation 摘要按完整异常语义 token 递归过滤字段，覆盖 aftersale_error_message 及多种命名形式，保留受控 error_code、正常业务 metadata 和 800 字符截断。有限自检未发现新的实质性 P0/P1，建议 READY_FOR_CHATGPT_ACCEPTANCE，正式验收仍待 ChatGPT 和负责人裁定。[修复记录](WS07-IMPL-01-FIX-04.md)

最终定向回归 166 passed、0 failed、0 skipped，1 条 Starlette/AnyIO 弃用警告。使用 SQLite 内存、Mock 和进程内 ASGI，真实 PostgreSQL 和 Provider 未验证。在 backend 目录执行：

```powershell
.\.venv-ws01\Scripts\python.exe -B -m pytest -q -p no:cacheprovider --tb=short tests/test_evaluation_run_persistence.py tests/test_evaluation_case_transaction.py tests/test_evaluation_metrics.py tests/test_evaluation_statistics_contract.py tests/test_evaluation_tool_policy.py tests/test_evaluation_denial_chain.py tests/test_ws02_route_security.py tests/test_agent_evaluation_terminal.py tests/test_agent_log_isolation.py
```

## FIX-03 补充

Evaluation 摘要递归过滤 error／exception 命名的动态详情与堆栈字段，覆盖此前发现的 llm_polish_error 和 operation_report_generation_error。受控错误码、正常业务 metadata、已有截断规则和版本化事务合同保留。详情见 [FIX-03 修复记录](WS07-IMPL-01-FIX-03.md)。

最终定向回归 149 passed、0 failed、0 skipped，1 条 Starlette/AnyIO 弃用警告。使用 SQLite 内存数据库、Mock 和进程内 ASGI；真实 PostgreSQL 和 Provider 未验证。

```powershell
.\.venv-ws01\Scripts\python.exe -B -m pytest -q -p no:cacheprovider --tb=short tests/test_evaluation_run_persistence.py tests/test_evaluation_case_transaction.py tests/test_evaluation_metrics.py tests/test_evaluation_statistics_contract.py tests/test_evaluation_tool_policy.py tests/test_evaluation_denial_chain.py tests/test_ws02_route_security.py tests/test_agent_evaluation_terminal.py tests/test_agent_log_isolation.py
```

## FIX-02 补充

保留已知 Evaluator 稳定错误代码和安全固定原因，未知失败及异常使用通用描述并保留 FAILED/UNKNOWN 区别。新 Result 默认只保存白名单内的非敏感结构化状态，摘要继续使用原截断规则并剔除工具数据、凭据字段和不可信错误详情。历史记录和已有数据不变。详情见 [FIX-02 修复记录](WS07-IMPL-01-FIX-02.md)。

`EvaluationResultResponse.latency_ms` 允许 None；执行耗时未知时返回 null，与旧异常路径使用 0 存在兼容性变化。摘要不是完整脱敏，真实数据安全仍需独立处理。

最终定向回归 134 passed、0 failed、0 skipped，1 条 Starlette/AnyIO 弃用警告。使用 SQLite 内存数据库、Mock 和进程内 ASGI；未连接真实 PostgreSQL 或 Provider：

```powershell
.\.venv-ws01\Scripts\python.exe -B -m pytest -q -p no:cacheprovider --tb=short tests/test_evaluation_run_persistence.py tests/test_evaluation_case_transaction.py tests/test_evaluation_metrics.py tests/test_evaluation_statistics_contract.py tests/test_evaluation_tool_policy.py tests/test_evaluation_denial_chain.py tests/test_ws02_route_security.py tests/test_agent_evaluation_terminal.py tests/test_agent_log_isolation.py
```

## FIX-01 补充

独立审查提出的两个 P1 已完成定向修复，等待再次审查。公开 Service 执行统一创建版本化 Run，旧非版本化流程隔离为内部兼容回归方法。旧 RAG/Agent HTTP 结果恢复截断摘要和系统 Case 元数据，用户 metadata 不可覆盖系统字段。指标版本规则和版本一致性测试已补充。详细范围、限制和历史回归处理见 [FIX-01 修复记录](WS07-IMPL-01-FIX-01.md)。

FIX-01 最终针对性回归在 `backend` 目录执行，共 127 passed、0 failed、0 skipped，1 条 Starlette/AnyIO 弃用警告。新 API 测试使用进程内 ASGI、隔离内存 SQLite 和 Mock Evaluator。真实 PostgreSQL、真实 Provider 以及并发提交故障验证仍为 NOT VERIFIED。

```powershell
.\.venv-ws01\Scripts\python.exe -B -m pytest -q -p no:cacheprovider --tb=short tests/test_evaluation_run_persistence.py tests/test_evaluation_case_transaction.py tests/test_evaluation_metrics.py tests/test_evaluation_statistics_contract.py tests/test_evaluation_tool_policy.py tests/test_evaluation_denial_chain.py tests/test_ws02_route_security.py tests/test_agent_evaluation_terminal.py tests/test_agent_log_isolation.py
```

## 持久化与迁移

- 新增 `EvaluationDataset`、`EvaluationDatasetVersion`、`EvaluationRun`。通过原子更新 Dataset 版本号，在同一事务插入包含完整 Case 快照的版本记录。哈希基于规范化 JSON，并保留来源 Case ID。PostgreSQL 触发器拒绝发布版本的更新和删除。
- 复用 `EvaluationResult`，新增可空的 Run、版本内 Case 标识、执行状态、完整结果内容及指标明细。版本内 Case 通过原始 Case ID 定位，唯一键限制每个 Run 一条 Case 结果，复合外键限制租户，触发器校验版本成员关系。无历史数据回填。
- 单链迁移从 `f14_idempotency_records` 前进到 `f15_evaluation_runs`。升级保留旧行；回退仅对未创建 Dataset 的环境开放。已有数据时采用经审查的归档或恢复方案。已离线生成 PostgreSQL 升降级 SQL，未应用迁移。

## 路由与事务

- 在 `/api/v1/evaluations` 下增加 Dataset 创建/读取、版本发布/读取、Run 创建/读取/启动以及 Run Result 列表。写入限 admin，启动限 Run 创建者，所有资源按租户查询。请求绑定的 principal 复制到各 Case Session，现有 Knowledge ACL 仍在业务路径生效。
- 原 RAG/Agent 同步运行 API 保留请求与响应结构并接入持久化流程。旧调用可通过 `Idempotency-Key` 获得重放保护，不带该头时每次请求仍表示一次执行。Run 创建接口要求幂等键，按租户/创建者唯一，配置不一致返回 409。
- Run 固定请求配置及 RAG 默认 top_k，通过条件更新从 PENDING 进入 RUNNING。每个 Case 独立提交结果与计数，最后以独立短事务收束为 COMPLETED、PARTIAL_FAILED、FAILED 或 UNKNOWN。关键审计异常保存未知并继续抛出。进程中断或 Case 结果提交异常可留下 RUNNING 和已提交进度。重复启动不会继续执行该批次。重新评测创建新 Run。Provider 和业务知识库仍使用各自运行时合同。
- 完整运行内容按结果持久化，新增和原有查询响应只返回兼容字段、摘要或指标。旧表中的历史摘要保留。原调用方 Session 仅用于读取授权上下文。

## Metrics

代码内 Registry 记录稳定 ID、定义、定义版本和计算器版本。Run 冻结定义清单，Result 保存带版本的指标值、状态和原因。现有启发式计算器、指标字段和聚合保留。状态为 SUCCEEDED、NOT_EVALUATED、FAILED、UNKNOWN，零值为有效值。定义变更应提高相应版本。旧 PENDING Run 的定义与当前实现不符时拒绝启动。

## 验证及风险

- 使用既有 `backend/.venv-ws01` 的 pytest 执行任务专项与评测/路由回归，最终 **77 通过、0 失败、0 跳过**，1 条 Starlette/AnyIO 弃用警告。新持久化用例使用独立内存 SQLite、Mock Evaluator 与进程内 ASGI 请求。真实 PostgreSQL、真实 Provider 与完整外部服务链路为 NOT VERIFIED。
- 首轮收集发现 ORM 缺少 datetime 导入，已修正。后续发现测试默认临时目录权限问题、兼容诊断文本与 SQLite 时间戳往返差异，分别通过内存数据库、保留诊断文本和回读修正。
- P0 暂无已发现阻断项。P1 由 IMPL-03 验证 PostgreSQL 触发器、并发锁竞争、提交边界及独立回读。完整快照和结果仍有敏感数据治理要求，当前验证使用合成数据。P2 包括 RUNNING 人工核对及 GOV-002 独立验收证据未定位。

在 `backend` 下执行的最终测试命令：

```powershell
.\.venv-ws01\Scripts\python.exe -B -m pytest -q -p no:cacheprovider --tb=short tests/test_evaluation_run_persistence.py tests/test_evaluation_case_transaction.py tests/test_evaluation_metrics.py tests/test_evaluation_statistics_contract.py tests/test_evaluation_tool_policy.py tests/test_evaluation_denial_chain.py tests/test_ws02_route_security.py
```

起止分支与 HEAD 相同，暂存区均为空。工作区由 32 个跟踪文件修改、82 个未跟踪文件，增加为 40 个跟踪文件修改、92 个未跟踪文件。新增状态条目均属于本任务。开始和结束时的跟踪文件 diff 统计分别为 +988/-248 和 +1169/-250，均不计未跟踪文件。
