# WS07-IMPL-02-02 交付

**ACCEPTED / CLOSED**。ChatGPT 独立技术验收通过，项目负责人于 2026-12-19 正式批准。正式验收状态见 [验收记录](WS07-IMPL-02-02-ACCEPTANCE.md)。

现有 `GET /api/v1/evaluations/runs/{run_id}` 可通过 `include_statistics=true` 返回 `data.statistics`。默认响应和 Result / Report 的既有字段语义保留。复用同一路由的身份、RBAC 和租户校验，权限矩阵无需调整。统计仅读取日志 ID、逻辑 ID、操作、状态、延迟和 Token 数，响应中的调用明细只包含 ID、操作、状态和延迟。

Repository 以 Run 下的 Case Execution 为主表，按租户和 Case Execution ID 左连接 ModelCallLog。每条日志只归到一个 Execution。运行中和无日志 Execution 仍计入，缺失 Execution 从已发布快照识别，历史 Result 保持原样。成功、失败和未知计数仅表示已记录日志。失败计数含 failed、timeout，取消及其他状态归入未知计数，明细保留其原状态。

Input、Output、Total 独立统计已记录调用的小计和已知/未知条数。可信的已知值包括零，有已知值为 PARTIAL，无已知值为 UNKNOWN。负数按未知处理。Cost 固定 UNKNOWN，金额和币种为空。Trace 固定 UNKNOWN，原因为 NO_EXPECTED_CALL_REGISTRY，无独立预期总数。Case 墙钟由 Execution 起止时间得到。Run 仅对有效样本计算平均值并返回样本数。调用延迟保持原始值，各调用测量边界不同，响应仅列明细。

本次修改范围如下。

- `backend/app/repositories/evaluation_run_repository.py`，增加同租户日志和 Execution 读取。
- `backend/app/services/evaluation_run_service.py`，在原 Run 读取路径接入可选统计。
- `backend/app/services/evaluation_statistics_service.py`，新增只读聚合逻辑。
- `backend/app/schemas/evaluation_run.py`，新增 Case / Run 统计响应。
- `backend/app/api/v1/evaluations.py`，接收已有 Run 查询的可选参数。
- `backend/tests/test_evaluation_run_persistence.py`，新增通过公开 Run API 的 SQLite 回归。
- 本任务的 TASK、DELIVERY、ACCEPTANCE、HANDOFF 四份文档。

最终定向回归 **118 passed / 0 failed / 0 skipped**，1 条 Starlette / AnyIO 弃用警告。新增用例覆盖多 Case、多条日志、真实零值与缺失值、失败、流式缺失、费用预留字段、时钟异常、有效样本均值、缺失 Execution、租户与 Run 隔离及默认响应。定向套件含原有 HTTP Result / Report 回归。测试证据来自 SQLite、Mock 和进程内 ASGI。

```powershell
.\.venv-ws01\Scripts\python.exe -B -m pytest -q -p no:cacheprovider --tb=short tests/test_evaluation_run_persistence.py tests/test_evaluation_statistics_contract.py tests/test_ws02_route_security.py tests/test_evaluation_case_transaction.py tests/test_evaluation_metrics.py
```

Git 分支 `feature/v2-governance-foundation`，HEAD `b578efc893204c502d1547b14c3ac797cb7fe914`。暂存区起止均为空，跟踪修改起止均为 48，未跟踪文件 104 → 109。

P0 和阻断性 P1 均未发现。P2 和边界包括调用延迟测量窗口差异、统计查询读取整个 Run 的调用明细、WS-03 接线确认留痕。Trace 闭合证据、可信费用、真实 Provider、Streaming Usage 及真实 PostgreSQL 均为 NOT VERIFIED。真实 PostgreSQL 留给 IMPL-03。
