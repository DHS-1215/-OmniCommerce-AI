# WS02-04-04-01 PostgreSQL 集成验证

状态：BLOCKED，未达到 PENDING_ACCEPTANCE。基线：`189776411c1ca530a13fdd8348d008c5b1df4bbc`。连接池边界存在 P1 资源竞争，需技术设计审查。

## 身份与隔离

- 全新 WS-01 V3 Run `ws01st0de02c4b7e07d1f3cb934f7b`，Case `ws02agent`，Docker Context `desktop-linux`，Engine `48b806ba-e30d-48a2-be42-ae75c0bb41ec`。创建前核验项目资源冲突、Bootstrap 凭据 ACL 及资源身份。
- Container `41a9e0aa9ea30a3324382e3d3972e8e51244911d0f9ada559cb82717c7428f77`，Network `08704018245f5b878fb2f0683633c01cbf502d794ce17d1cc8d15e84318108fd`，专属卷 `ws01st0de02c4b7e07d1f3cb934f7b_test_postgres_data`。
- Runtime 实际连接经正式 Case 凭据验证 current_database、current_user、数据库/Owner/Runtime OID 为 `16402/16400/16401`，数据库注释匹配 Run/Case，Runtime 对 app schema 的 CREATE 为 false。确认身份后，专属 Case Owner 应用既有 Alembic 迁移至 `e13_create_auth_account`；未扩大权限。

## 结果

- PASS：无数据库回归 123 项通过，含两个新增 Task ID 不匹配测试。替身测试不代表真实服务。
- PASS：真实 PostgreSQL 隔离及 FK 两项专项：业务未提交时第三 Session 读取业务/Task/Step/Tool 为 `0/1/1/1`；业务回滚后业务/Tool 为 `0/1`。非法 Task 和 Step 外键拒绝且无错误日志残留。通过字段长度约束触发真实日志失败，异常链保留数据库异常，业务 Session 可继续提交，独立回读业务 1、错误日志 0。
- PASS：其他 18 项 PostgreSQL 相关回归；其中 7 项本轮总计为真实 PostgreSQL 而无模型/外部服务替身（含上述两项专项），12 项使用真实 PostgreSQL 加模型、MinIO、Qdrant 或 OpenSearch 替身，1 项为依赖 Case fixture 的前置测试。涵盖 ModelCallLog、认证、RBAC、Prompt、ACL、历史 NULL/{} 与 Chunk 父文档授权；替身不代表真实外部服务。
- FAIL：总计 21 项 PostgreSQL 相关测试中 20 通过、1 失败、0 跳过。项目框架版本 FastAPI 0.115.14 / Starlette 0.41.3；1 条警告。连接池实际 size=5、max_overflow=10、capacity=15、pool_timeout=30 秒、pre_ping=true。2 和 5 个同时持有业务连接并写 Task/Step/Tool 的工作项分别于 0.08 和 0.14 秒通过。
- P1：15 个业务 Session 同时占满 15 个连接，各自等待同池的独立 Agent 日志连接；有界测试在 4.01 秒由测试 deadline 取消，不能称为已触发 SQLAlchemy 的 30 秒 pool_timeout。所有子任务取消并等待完成后 checkedout=0，checkout/checkin=43/43，事件 connect/close=19/15（事件采集结束时池中可保留空闲连接，不能据此声称物理关闭数相等）。这是共享有限资源导致的结构性等待，不能简单归因于测试环境。
- 首次边界测试在等待子任务清理前读取 checkedout，得到 10 并失败；补齐对子任务的等待后重新测试得到上述稳定结果。两次辅助容器均经身份核验移除。
- NOT VERIFIED：真实模型、实际生产流量和部署连接池配置；本轮不修改应用事务或池架构。解决容量竞争可能涉及连接持有或准入合同，需 ChatGPT 设计及负责人确认。

## 清理

正式 Case Cleanup 两次均返回 CLEANUP_COMPLETED。独立 SQL 核验数据库、Owner/Runtime Role、活动连接和未完成控制记录均为 0。复核 Engine、Run、资源 ID、独占网络/卷及 Bootstrap 身份后，按现有精确清理函数移除本 Run 容器、网络、卷及 Bootstrap；独立检查容器、网络、卷、辅助容器和临时凭据均不存在。
