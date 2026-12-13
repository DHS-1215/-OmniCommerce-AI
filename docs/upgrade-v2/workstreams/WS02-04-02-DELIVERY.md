# WS02-04-02 ModelCallLog 与 Knowledge 入库事务边界

2026-12-13，状态 PENDING_REVIEW。基线为 `c70ea0ee25f02a69384b4ee24b0af14793e38551`。

## 事务合同

ModelCallLog 是独立持久化的模型调用记录。`ModelCallLogService` 使用 `app.db.session.AsyncSessionLocal` 创建并关闭专属 AsyncSession，flush、refresh、commit 和 rollback 只作用于日志事务。调用方不再向日志服务传入业务 Session。工厂保留当前 WS-01 Case 的身份校验和连接配置，未新增 Engine 或回退路径。

`model_call_log.prompt_template_id`、`prompt_version_id` 均存在指向 Prompt 表的外键。ContentAsset 的 `model_call_log_id` 指向模型日志。当前 RAG 和内容生成读取已有 Prompt，Knowledge Embedding 不传 Prompt ID。独立日志事务先检查引用在该事务中可见，未提交或不存在的 Prompt 被拒绝，不丢弃关联，也不提交调用方事务。已提交模板和版本均通过真实数据库关联测试。调用方必须先提交 Prompt，再发起带关联的模型调用。对并发删除等竞争尚未专项验证。

成功模型调用的日志失败仍会导致调用失败。模型本身失败且失败日志也失败时，Gateway 记录两类异常，保留原模型异常及其错误码。独立日志成功后业务失败，日志仍然保留。

Knowledge 上传的事务所有者是明确选择所有权的顶层调用者。HTTP 上传入口传入 `owns_transaction=True`，内部直接调用必须显式声明同一前提。调用方须将该 Session 交给本上传用例作为事务所有者，不可将其用于同时包含其他业务未提交写入的嵌套事务。认证读取引发的 autobegin 不被额外 `begin()` 覆盖。没有授权所有权时在外部写入前拒绝。KnowledgeRepository 不提交或回滚。

上传顺序为 MinIO 上传、文档和 Chunk flush、独立模型日志及 Embedding、Qdrant、状态 flush、OpenSearch、构建响应、数据库提交。提交前失败回滚业务数据库并尽力删除 MinIO 原文。日志事务不受影响。提交过程抛错时结果可能不确定，返回 `KNOWLEDGE_COMMIT_OUTCOME_UNKNOWN` 并保留原文。提交后 refresh 失败时使用提交前已构建的响应并记录警告，不回滚已提交业务或删除原文。Qdrant 和 OpenSearch 不由数据库 rollback 撤销。

## 测试与证据

最终执行 85 项，0 失败，0 跳过。重复运行仅计最终结果。

| 分类 | 数量 | 说明 |
| --- | ---: | --- |
| 无数据库单元及替身 | 54 | 模型日志 Session、失败异常、Gateway、Content 辅助逻辑、ACL、WS02-02 路由认证、RBAC 和认证 Service |
| 隔离 PostgreSQL，数据库断言 | 18 | 15 项认证、RBAC、Prompt 及真实回滚回归，1 项 ACL 数据库读写，2 项日志事务及 Prompt 外键 |
| 隔离 PostgreSQL 加模型或外部服务替身 | 12 | 真实日志失败加模型替身 1、Content 和 Agent Gateway 模型替身 1、LLM API 模型替身 1、Knowledge 上传 7、ACL 搜索及上传 2 |
| 依赖隔离 Case fixture 的调用前置测试 | 1 | 验证未显式声明事务所有权时上传拒绝，测试主体无需业务数据库写入 |

无真实模型、MinIO、Qdrant 或 OpenSearch 请求。Content 与 Agent 测试覆盖各自 Gateway 接线，不代表完整内容生成或 Agent 工作流验收。旧内容和 Agent API 测试使用固定本地 HTTP 目标，未运行。

真实 PostgreSQL 的独立回读确认模型日志提交时业务用户记录不可见。回滚业务后日志仍存在。日志插入触发数据库字段长度异常后，业务 Session 仍可提交并由独立连接读到。真实日志数据库错误与模拟模型错误同时发生时，原模型异常对象和错误码保留。

Knowledge 上传在真实 PostgreSQL 和外部替身下的结果如下。每次都在 Embedding 返回后通过独立连接确认文档不可见、模型日志可见。

| 注入位置 | 文档 | Chunk | 模型日志 | MinIO 原文替身 |
| --- | --- | --- | --- | --- |
| 成功 | indexed | 1 | 1 | 未删除 |
| Embedding 数量异常 | 无 | 0 | 1 | 调用补偿 |
| 向量写入失败 | 无 | 0 | 1 | 调用补偿 |
| 关键词写入失败 | 无 | 0 | 1 | 调用补偿 |
| 业务提交边界 PostgreSQL 除零错误 | 无 | 0 | 1 | 保留，提交结果按未知处理 |
| 提交成功后回调异常 | indexed | 1 | 1 | 保留，提交结果按未知处理 |
| 提交成功后 refresh 异常 | indexed | 1 | 1 | 未删除 |

首次 create-only 因专属 Bootstrap 文件尚未创建返回 `MOUNT_CONFIG_INVALID`，未创建 Docker 资源。核对 Run 状态、Engine 和资源无冲突后，按 WS-01 已验收准备步骤创建本 Run 专属凭据，再重试成功。密钥未输出。

## PostgreSQL 身份与清理

本轮使用两个独立的 WS-01 V3 PostgreSQL Run，均只包含 Case `ws02tx`。首次 Run `ws01st2330fa939978a14b8591f2c7`，集群 `7718607717793964066:16384`，数据库和角色名称后缀 `1136a006bf9f9cd2963a1d6eab133a08ae69899b`。最终验证使用 Run `ws01st4fedcbcb0960b8c79ede5c32`，集群 `7718609637509435426:16384`，名称后缀 `2dee8e545ce3d4b1dcd22cb2765185d8918ca282`。两次 Engine 均为 `48b806ba-e30d-48a2-be42-ae75c0bb41ec`，各自数据库、Owner、Runtime OID 依次为 16402、16400、16401。专属名称分别使用 `ws01_db_`、`ws01_owner_`、`ws01_rt_` 前缀。

核对 Run、Case、Engine、容器、网络、卷、集群、数据库注释和 OID 后，按批准的受控事务切换 Case Owner，在本 Case 应用现有 Alembic 离线 SQL 至 `e13_create_auth_account`。业务使用 Runtime Role。已有身份回归读取 current_database、current_user、OID、数据库注释、revision 和 app schema CREATE 权限，CREATE 为 false。

每个 Run 的正式 Case Cleanup 两次均返回 `CLEANUP_COMPLETED`。独立按数据库和角色名称及 OID 核验数据库、角色、连接、未完成控制记录，结果均为 `0|0|0|0`。精确核验 Engine、容器、网络、卷、独占关系和 Bootstrap 文件身份后调用已验收的 `attested`、`release_docker`、`remove_bootstrap`。独立检查确认容器、辅助容器、网络、卷、Bootstrap、Case 凭据、锁及 intent 均无残留。Case 记录为 CLEANED，Run manifest 保留历史 RUN_READY 状态。

首次容器 ID `71fbd4293c06a379269c1db7b1c057560b9bef3ea0ac0579d7c51ec60f65a18a`，网络 ID `5de27afc4ee23d52266ce1d5878166242e0aa3d89ba95e6cedc9c8f149d154d9`。最终容器 ID `813582e4e7bb6f48dcfd662a75ff34ee0841245264c019bab0d9956952780f6b`，网络 ID `955c654343c66122fe9226fa85a4e81c44b73283cbdf738de26202f15fedcec9`。各自卷名为 Run 名加 `_test_postgres_data`。

## 遗留与范围

- SSE 流式 Session 生命周期由 WS02-04-03 承接。模型日志改用独立 Session，不表示流式生命周期已经验收。
- Agent Task、Step、Tool 和 Evaluation 的整体事务合同，以及 Content Generation 全面事务管理，不在本轮。Gateway 接线已有定向回归。
- Qdrant、OpenSearch 已写入数据的回收、重试和一致性由 WS-04 承接。MinIO 删除是 best-effort，失败可能有残留。
- 数据库 commit 遭遇连接中断时可能出现提交结果不确定。当前保留原文并报告未知，需要后续对账或人工处理。真实网络中断尚未验证，已在真实 PostgreSQL 上验证提交前数据库异常和提交成功后回调异常。
- 上传内部调用必须显式声明并遵守事务所有权，不能混入调用方其他未提交业务写入。独立日志对未提交 Prompt 关联拒绝，调用方须先提交关联 Prompt。
- 完整 Agent 与内容生成流程、真实外部索引、真实模型、连接中断和生产环境未验证。Starlette TestClient 有 AnyIO 弃用警告。
