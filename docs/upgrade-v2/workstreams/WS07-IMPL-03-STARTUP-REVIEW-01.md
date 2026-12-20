# WS07-IMPL-03 PostgreSQL 与 Mock E2E 启动审查

**PENDING_IMPLEMENTATION_AUTHORIZATION**。本报告为静态审查与候选测试方案。WS07-IMPL-01、IMPL-02-01、IMPL-02-02 已正式验收，WS-07 为 IN_PROGRESS。IMPL-03 尚未授权实施。

## 1. PostgreSQL 测试基础设施

| 能力 | 静态证据与当前结论 |
|---|---|
| 隔离 Run / Case | WS-01 V3 设施定义 Run、Case、数据库、Owner、Runtime 身份及生命周期。WS-01 已正式验收。历史验收不能证明当前服务可用。[设施记录](WS-01-INFRASTRUCTURE.md) · [PostgreSQL Case](../../../infra/test-safety/postgres_case.py) |
| 数据库创建、身份和权限 | Case 生命周期建立独立数据库与角色，并绑定数据库和角色 OID。应用连接代码校验 Run / Case 标识、数据库名、角色名及 OID。需在执行前核验目标、可销毁资源、当前状态和授权。[连接合同](../../../backend/app/db/ws01_case.py) · [V3 实现](../../../infra/test-safety/postgres_v3_case.py) |
| Bootstrap 与清理 | V3 状态机包含 provision、revoke、cleanup 及身份和清理范围检查。历史 WS-02 专用 Case 记录了数据库、角色、连接和凭据清理证据。本轮未检查现存资源，也未操作 Bootstrap。[状态机](../../../infra/test-safety/v3_case.py) · [历史记录](WS02-04-04-01-POSTGRES-INTEGRATION.md) |
| Session 与连接池 | 业务与审计是独立 engine / Session 工厂，同一 Case 身份；已有连接归还、取消和事务隔离的 PostgreSQL 测试源码。Evaluation 特定路径仍需专项验证。[Session](../../../backend/app/db/session.py) · [连接池测试](../../../backend/tests/test_audit_pool_postgres.py) |
| 测试客户端 | `ws02_case` fixture 要求有效 Case 身份，`case_client` 使用进程内 ASGI、生成测试身份并登录，可作为复用基础。[fixtures](../../../backend/tests/conftest.py) |
| 迁移 | Alembic 支持在线迁移和离线 SQL。历史 WS-02 记录由 Case Owner 将专属数据库迁移至当时 revision。需在授权的独立 Case 中确认 f14→f15→f16 的 Owner 执行方式、Runtime 权限及 revision；本轮未执行。[Alembic](../../../backend/alembic/env.py) · [历史迁移证据](WS02-04-04-01-POSTGRES-INTEGRATION.md) |
| 当前可用性 | Docker、PostgreSQL、凭据投递、Bootstrap 和 Case 当前状态均 **NOT VERIFIED**。静态设施支持构建独立环境，不能据此断定本次运行具备可用数据库。 |

工程规范要求执行前证明环境隔离、身份、可销毁边界和清理路径，失败时拒绝目标。单靠 `APP_ENV=test` 或随机 ID 不足以证明隔离。[开发规范](../DEVELOPMENT_RULES.md)

## 2. 数据库约束

以下为迁移代码中已定义的静态证据，实际应用、PostgreSQL 行为及并发结果仍为 **NOT VERIFIED**。

| 合同 | 静态定义 | 真实数据库重点 |
|---|---|---|
| 迁移链 | f14 基于 e13，f15 基于 f14，f16 基于 f15。f14 幂等记录按 tenant / principal / operation / key 唯一。 | 在隔离 Case 执行升级并读取实际 revision、约束和触发器。 |
| Dataset / Version | 版本按租户和 Dataset 复合外键、版本号唯一。版本 JSON 包含 Case 快照，UPDATE / DELETE 触发器拒绝变更。 | 实际直接 SQL 修改和删除均拒绝，原 Case 修改不影响版本快照。 |
| Run / Result | Run 引用同租户 Dataset Version，Run 状态 CHECK 和租户、创建者、幂等键唯一。Result 有 Run / snapshot 一致性 CHECK、同租户 Run 外键和 Run / snapshot 唯一约束。 | 跨租户 / 跨版本拒绝，重复请求及并发唯一约束生效，NULL 历史行可读。 |
| Execution / Snapshot | Execution 对同租户 Run 有复合外键、状态 CHECK，并复用 f15 成员校验触发器。 | 不属于版本的 snapshot 及跨租户引用均拒绝，正常成员写入成功。 |
| Result / Execution | Result 使用 tenant、run、snapshot、execution 四列复合外键，关联存在时 CHECK 要求 Run 和 snapshot 非空。 | 任一字段不匹配拒绝，历史 NULL 兼容。Execution 可空仅为历史兼容，正式路径关联由应用维护。 |
| ModelCallLog | tenant / case_execution 复合外键，logical_call_id 唯一。关联 Execution 时要求 logical ID 非空。 | 跨租户和无效 Execution 拒绝，重复 logical ID 拒绝；多条历史 NULL 可存在。 |

[f14](../../../backend/alembic/versions/f14_idempotency_records.py) · [f15](../../../backend/alembic/versions/f15_evaluation_runs.py) · [f16](../../../backend/alembic/versions/f16_evaluation_case_execution.py)。f15 downgrade 对已有 Dataset 有拒绝保护，f16 downgrade 删除新增关联列；实际回退和数据处置需在具体授权与恢复方案内进行。

## 3. 事务、并发和连接

- Execution 在调用 evaluator 前以独立 Session 事务提交，审计事务可读取其 RUNNING 状态。Result、Execution 终态与 Run 计数在 Case Session 中提交；Result 提交异常时回滚，并尽力用独立事务将仍为 RUNNING 的 Execution 标为 UNKNOWN。[执行路径](../../../backend/app/services/evaluation_run_service.py)
- ModelCallLogService 通过独立 AuditSessionLocal 写入、提交及回滚，不以业务事务提交代替审计。应从另一个真实连接验证日志已提交后 Result 写失败时仍可读，并区分明确回滚和提交结果未知。[审计服务](../../../backend/app/services/model_call_log_service.py)
- Run 启动条件更新和计数更新具备数据库原子更新代码；需真实并发验证同 Run 重复启动、独立 Case 计数、幂等冲突、跨 Run / Tenant 关联拒绝。数据库复合外键和触发器的并发有效性不能由 SQLite 替代。
- 常规路径使用上下文管理器关闭 Session，但 Evaluation 在异常、Task 取消及执行中断时的真实池归还尚未验证。取消可能不经过普通 `Exception` 分支，可能遗留 RUNNING。测试应如实观察状态与连接，不预设自动恢复；恢复平台不属于本审查方案。
- 多条统计查询可能经历并发状态变化。统计按 Execution 到日志的租户约束读取，真实 PostgreSQL 下需验证隔离和不重复；Trace 没有预期调用登记，保持 UNKNOWN。[统计 Repository](../../../backend/app/repositories/evaluation_run_repository.py)

## 4. Mock E2E 可复用组件

可复用 WS-01 专属 Case 和身份验证、`case_client` 的登录及 ASGI、Evaluation Dataset / Version / Run / Result API、`include_statistics=true`、EvaluationRunService、Gateway 与 MockProvider，以及已有独立日志和连接池测试模式。现有 Evaluation SQLite 测试使用合成 evaluator 和 MockProvider，提供关联、失败和统计断言参考，但不是实际 PostgreSQL 的完整链路。[Evaluation 测试](../../../backend/tests/test_evaluation_run_persistence.py) · [WS-02 日志测试](../../../backend/tests/test_ws02_04_postgres.py)

建议新增专用 PostgreSQL 集成用例，在受控测试中使 Mock Evaluator 真正调用 Gateway 的 MockProvider，分别经过 chat / embedding，并通过 HTTP 创建版本化 Run、启动、读取 Result 和统计。分别用独立数据库 Session 读回 Execution、ModelCallLog、Result 和计数。不能只 mock 掉 Gateway 或手工插入日志后称为端到端。外部知识检索及真实模型均用受控替身，测试认证和 tenant 上下文仍走正式 API。

## 5. 最小测试场景

1. 在验明身份的专属 Case 以获准 Owner 执行 f14→f16 升级，验证 revision、约束及触发器存在；使用受限 Runtime 执行测试。验证失败不回退到默认开发数据库。
2. 发布 Dataset Version，验证原 Case 更新后快照不变，以及直接 UPDATE / DELETE 版本遭拒；验证非成员 snapshot、跨版本和跨租户 Execution / Result / Log 被拒。
3. 验证 Run 幂等键范围、重复 logical_call_id、Result 重复、状态 CHECK 与复合外键；预置历史 NULL 行并验证兼容。并发事务覆盖同键创建和同 Run 启动，按实际提交结果判断。
4. 走完整 ASGI→Run→Execution→Mock Evaluator→Gateway→MockProvider→ModelCallLog→Result→统计链，对每 Case 多调用进行独立读回，检查关联与 Tenant / Run 隔离、Usage 已知值和 NULL、Cost / Trace UNKNOWN、Case 墙钟与原始调用延迟。
5. 控制 Case 的 Result 写入或提交前失败，确认已提交的先前 Case 结果和独立模型日志仍存在，计数与结果一致，失败传播和 Execution 状态符合实际事务结果。提交期间断连如无法确定结果，记录 UNKNOWN，不以异常直接断定回滚。
6. 两租户、多 Run 并发 Case，复用 request_id，验证依据 Execution 关联且无重复聚合。测试数据库对跨租户、跨 Run 及非成员 snapshot 并发写入的拒绝。
7. 控制取消与异常，记录业务池和审计池 checkout / checkin，检查 Session 关闭及连接归还。验证 Case 清理、凭据撤销和独立资源不存在的回执；未完成则如实保留失败现场。

## 6. 最小文件范围和风险

建议优先新增 `backend/tests/test_ws07_postgres.py`，复用现有 `backend/tests/conftest.py` 与 WS-01 设施。若现有 fixture 无法安全表达专属 Case 或 Owner 迁移，先在获准任务中明确最小测试支撑修改和所属工作组；不修改已验收业务合同。交付另建 IMPL-03 任务、证据、验收与交接文档。当前报告不授权任何代码、迁移、数据库、容器或清理操作。

- P0：本次静态范围未发现新的 P0。
- P1：当前独立数据库与运行身份尚未验证可用；未经目标和资源校验不得执行。Evaluation f15/f16 真正的触发器、外键、并发及独立审计事务行为尚无本专项 PostgreSQL 证据。
- P2：取消或进程中断可能遗留 RUNNING；恢复另行跟踪。既有调用延迟窗口、WS-03 接线留痕、真实 Provider / Streaming Usage / 实际账单和 Trace 闭合仍按既有交接处理。

## 7. IMPL-03 最小 DoD 建议

1. 获得具体环境、操作及清理授权后，证明独立目标、Run / Case、数据库及 Owner / Runtime 身份、OID、权限和可销毁边界；记录迁移 revision 与资源回收证据。
2. 在真实 PostgreSQL 通过上述约束、触发器、历史 NULL、事务故障、并发与连接归还的关键正负场景，并从独立 Session 核验提交状态。
3. 通过真实 PostgreSQL 和进程内 HTTP 的 Mock E2E，Gateway / MockProvider 与独立 ModelCallLog 实际执行，Result 和 Run Statistics 可追溯；不得将 Mock Usage 表述为真实 Provider 数据。
4. 报告实际通过、失败和跳过数、故障注入边界、连接和清理结果；真实断连、提交未知或异常恢复若未执行明确标 NOT VERIFIED。
5. 保护既有工作区与已验收合同；交付后保持待审状态，等待 ChatGPT 和负责人裁定。

本轮未运行测试、连接 PostgreSQL、启动 Docker、调用 Provider 或读取真实密钥。Git 开始时分支 `feature/v2-governance-foundation`，HEAD `b578efc893204c502d1547b14c3ac797cb7fe914`，已跟踪修改 48、未跟踪文件 109、暂存区为空。
