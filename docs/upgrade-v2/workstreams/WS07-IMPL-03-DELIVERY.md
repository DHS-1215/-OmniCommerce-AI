# WS07-IMPL-03 执行记录

**ACCEPTED / CLOSED**。ChatGPT 技术复审通过，项目负责人已正式批准。最终真实 PostgreSQL 定向回归 **7 passed / 0 failed / 0 skipped**，Chat / Embedding Mock E2E 通过，专属 Case 为 **CLEANUP_COMPLETED**。[正式验收](WS07-IMPL-03-ACCEPTANCE.md)

### 专属环境与迁移

复用 Run `ws01st0d0efa4885b0164c3bfc2428`、Case `ws07preflight03`、集群 `7720956473079636002:16384`。再次通过 WS-01 Case verify，并在 Owner 事务前核对容器、网络、卷、Bootstrap 身份及集群。数据库为 `ws01_db_86d9c1e64ac5537222618d77c0fe5ffb4a31ddb2`（OID 16402），Owner 为 `ws01_owner_86d9c1e64ac5537222618d77c0fe5ffb4a31ddb2`（OID 16400），Runtime 为 `ws01_rt_86d9c1e64ac5537222618d77c0fe5ffb4a31ddb2`（OID 16401）。

初始实际状态为 BASE。用 Alembic 生成至 f16 的离线 SQL，按隔离事务切换为专属 Owner 后执行整条链。核验经过 `f14_idempotency_records → f15_evaluation_runs → f16_evaluation_case_execution`，实际 revision 为 `f16_evaluation_case_execution`。数据库目录查得三个 Evaluation 触发器和预期的已验证外键、唯一约束与 CHECK。受限 Runtime 真实连接可读取 revision 并执行应用读写，无 `app` schema CREATE 权限。

### 真实 PostgreSQL 与 Mock E2E

- 实际 Runtime 数据写入验证 Dataset Version UPDATE / DELETE 拒绝、非成员 Snapshot 拒绝、跨租户和跨 Run 关联拒绝、无效状态及缺失 logical ID 拒绝、重复 logical ID 拒绝。独立 Session 读回历史 Result 和 ModelCallLog 的合法 NULL。
- 通过进程内 ASGI 使用正式登录、Evaluation HTTP、Run Service 和 Case Execution。合成 Evaluator 通过真实 Gateway 执行 MockProvider 的 Chat 与 Embedding。独立审计 Session 在模型调用前可读到已提交的 RUNNING Execution。独立业务 Session 读回两个关联日志和对应 Result。Run Statistics 的 Usage 为 PARTIAL，Cost 和 Trace 为 UNKNOWN。
- 同一 Run 尚在执行时的第二次 HTTP 启动返回 409。两个租户的独立 Run 并发使用同一 request ID 后，独立查询确认日志仍按其 Execution 和租户关联。
- Result flush 后注入异常，以及使用测试专用延迟外键在真正的 PostgreSQL COMMIT 阶段确认 SQLSTATE 23503。两条路径均无已提交 Result 或成功计数，Execution 转为 UNKNOWN，两个已提交审计日志仍可见。ASGI Task 取消时，Execution 保留 RUNNING，独立审计日志仍可见。

| 路径 | 业务池 checkout / checkin | 审计池 checkout / checkin |
|---|---:|---:|
| 成功 | 11 / 11 | 3 / 3 |
| Result flush 后异常 | 11 / 11 | 3 / 3 |
| COMMIT 阶段延迟外键拒绝 | 11 / 11 | 3 / 3 |
| ASGI Task 取消 | 9 / 9 | 3 / 3 |

新增 [真实 PostgreSQL 测试](../../../backend/tests/test_ws07_postgres.py)。测试在 Case 专属网络中以受限 Runtime 运行，入口返回 `RUNTIME_PREFLIGHT_VERIFIED`。重新运行提交故障用例时，须在专属 Case 由 Owner 建立探针 `CREATE TABLE app.ws07_commit_probe (run_id uuid REFERENCES app.evaluation_run(id) DEFERRABLE INITIALLY DEFERRED)`。首次启动缺少 Run 环境变量，四项在 fixture 处退出。调整后曾有目录类型断言错误（PostgreSQL 内部 `char` 以 bytes 返回），以及 Runtime 无 TEMP 权限导致故障注入未到 COMMIT。最终改用目录类型显式转换及 Owner 建立的专属探针。最终 7 项全部通过，确认的提交拒绝并非网络断连。提交确认丢失和完整进程崩溃仍为 NOT VERIFIED。

### 清理及遗留

正式 `case … cleanup` 返回 **CLEANUP_COMPLETED**。独立按数据库及角色名和 OID 核验，数据库 / 角色 / 活动 Session 均为 **0 / 0 / 0**，Case 凭据目录和辅助容器均不存在。测试探针与合成数据随 Case 数据库删除。启动阶段已有的 Run 底座保留 RUN_READY，未清理其他 Run。

未发现新的实质性 P0/P1。P2 保留进程取消后 RUNNING 和原 FAILED_UNKNOWN Run 的资源处置。由于提交断连未测试，本轮没有可判定为提交结果 UNKNOWN 的断连样本。真实 Provider、Streaming Usage 和真实账单仍不在本轮验证范围内。

以下为正式执行前的恢复记录。

**RECOVERY_READY_FOR_CHATGPT_REVIEW**（RECOVERY-03）。新 Run `ws01st0d0efa4885b0164c3bfc2428` 已通过正式 `create-only`（CREATED_VERIFIED）、启动（RUN_READY）及专属 Case `ws07preflight03` 的 provision 与 verify（VERIFIED，Runtime 读写通过）。正式迁移和 Evaluation 测试待审查。

新 Run 容器 `22cf3e3b6af0ae8c192e146dc20ce7ab877da3f3c52136b4290ce66a56dad874`，网络 `ba7123cc3f042bc534a7ed467e07b3a03cdcc431ff4b27aee4d872fbcbaecbc8`，卷 `ws01st0d0efa4885b0164c3bfc2428_test_postgres_data`。启动后的实际 Bootstrap 挂载是同一文件的 Desktop Linux 映射，目标 `/run/ws01/postgres/bootstrap.password`，bind、只读、rprivate。Bootstrap ACL、普通文件、同文件身份及 Git 忽略在创建前核验通过。

正式 Case 验证确认数据库 `ws01_db_86d9c1e64ac5537222618d77c0fe5ffb4a31ddb2`（OID 16402）、Owner `ws01_owner_86d9c1e64ac5537222618d77c0fe5ffb4a31ddb2`（OID 16400）、Runtime `ws01_rt_86d9c1e64ac5537222618d77c0fe5ffb4a31ddb2`（OID 16401）。正式权限和 Runtime 读写校验通过。本次 verify 未配置 peer，也未做凭据轮转。

原 Run `ws01st65462a20b516af1df8ceeb28` 经修复后的快照和有效运行配置校验复核，保持 FAILED_UNKNOWN，容器保持 Created，保留状态及资源现场。新 Run 由正式流程独立创建。根因、代码差异和回归证据见 [RECOVERY-03 FIX](WS07-IMPL-03-RECOVERY-03-FIX.md)。

以下为恢复前的执行历史。

**BLOCKED**。复查确认 `desktop-linux` Engine 已恢复，版本为 `29.4.0`。WS-01 状态目录检查通过，正式生命周期为本任务准备了 Run `ws01st65462a20b516af1df8ceeb28`。本轮在建立该 Run 专属 Bootstrap 文件前执行了 `create-only`，安全校验以 `CONFIG_DRIFT / MOUNT_CONFIG_INVALID` 拒绝。随后只读检查确认该 Run 的 Bootstrap 文件和凭据目录均不存在。首次尝试因 Engine 命名管道不存在而停止，未进入 Run 准备阶段。

RECOVERY-02 按 WS-01 既有独立 Run 流程生成本 Run 专属 Bootstrap。普通文件、ACL、`gate.same_path` 身份以及 Git 忽略检查均通过。重试正式 `create-only` 后返回 **SECRET_MOUNT_MISMATCH**，Run 状态为 **FAILED_UNKNOWN**，诊断阶段 CREATE_ONLY。实际已创建但未启动容器 `ca457638673b`、网络 `e146c6659bbb` 和卷 `ws01st65462a20b516af1df8ceeb28_test_postgres_data`。Bootstrap 文件仍在，资源保留待检查。未读取或输出凭据。

此错误在 Docker 实际挂载验证阶段，具体不匹配原因尚未核验。PostgreSQL 未启动，尚无数据库 / Owner / Runtime 名称、OID、权限及连接身份验证。资源创建不构成 PostgreSQL 测试通过。不得绕过 WS-01 校验。

| 验证项 | 实际结果 |
|---|---|
| PostgreSQL 环境和身份 | NOT VERIFIED。未建立数据库连接。数据库名及 OID、Owner / Runtime 及 OID、连接目标、环境、可销毁范围、Bootstrap 状态和失败清理路径均未核实。 |
| f14 → f16 与实际 Alembic revision | NOT EXECUTED。实际 revision 未知。 |
| 约束、触发器和历史 NULL | NOT VERIFIED。 |
| 独立审计事务和 Result 故障 | NOT VERIFIED。未注入故障，无提交结果可判定。 |
| 并发与租户隔离 | NOT VERIFIED。 |
| Session 和连接池 checkout / checkin | NOT VERIFIED。无计数证据。 |
| PostgreSQL + Mock Provider E2E | NOT EXECUTED。未新增测试文件。 |
| 测试数量 | 通过 0、失败 0、跳过 0。测试执行器未启动。 |
| 清理和资源回收 | 首次尝试未创建资源。RECOVERY-02 已创建上述容器、网络、卷及 Bootstrap，保留现场，尚未执行清理。Case、数据库及角色未创建。 |

P0 和实质性 P1 缺陷尚无运行证据可裁定。当前阻断为环境预检失败。P2 沿用 [启动审查报告](WS07-IMPL-03-STARTUP-REVIEW-01.md) 的遗留事项，本轮无新增执行证据。

工作区分支 `feature/v2-governance-foundation`，HEAD `b578efc893204c502d1547b14c3ac797cb7fe914`，暂存区为空。已跟踪修改为 48 个，未跟踪项由 110 增至 114，新增项为本任务四份文档。
