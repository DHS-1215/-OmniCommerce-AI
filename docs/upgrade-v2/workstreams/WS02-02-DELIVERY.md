# WS02-02 认证与路由安全交付报告

状态为 PENDING_REVIEW，等待技术审查及项目负责人验收。分支 feature/v2-governance-foundation，基线 c7b2a3e94cdd50545464ca8f07429d7187d96984。

## 代码审查要点

- AUTH_ENABLED 默认开启，prod 和 staging 拒绝关闭。启动前须注入独立 JWT_SECRET_KEY，登录仍会签发令牌，因此所有环境拒绝空值及项目 change_me 系列占位值。
- 业务 Router 和根路径强制认证。校验 HS256、exp、账户与用户标识、租户及角色。数据库账户须有效，用户未软删除。角色依赖即使在本地关闭认证也必须有身份。UserProfile.status 的登录控制语义待确认。
- [权限矩阵](WS02-API-PERMISSION-MATRIX.md)覆盖 64 个方法与路径组合。注册表测试核查路径、重复项及两项公开声明。逐路由匿名测试覆盖其余 62 项。角色和租户列依据依赖和调用链，未逐项进行真实授权成功测试。
- Prompt 激活保留唯一管理员入口，校验租户后调用原 activate_version。未修改历史迁移、WS-01 核心或 Prompt Service。

## 测试证据

| 类别 | 通过 | 失败 | 跳过 | 范围 |
|---|---:|---:|---:|---|
| A 单元及进程内检查 | 38 | 0 | 0 | 认证、RBAC、配置、矩阵、响应、异常、中间件、指标、SQL 防护、内容审核 |
| B Mock | 10 | 0 | 0 | 替代账户查询、健康依赖、订单调用、LLM FakeProvider 等 |
| C 真实 PostgreSQL | 15 | 0 | 0 | auth_api 4、rbac_api 4、prompt_api 4、prompt_service 2、ws02_postgres 1 |
| D 其他真实服务 | 0 | 0 | 0 | 未运行 |

按最终分组去重，A/B 分组选出的互补用例不计为跳过。Starlette TestClient 出现 AnyIO 弃用警告。停用账户在 B 组验证。未调用真实模型或旧固定地址。C 组用 WS-01 隔离网络中的当前应用源码和 pytest 9.0.3，ASGI 进程内请求，真实 SQLAlchemy 写入与独立会话回读。未替换 Prompt Service 或数据库。后续仅调整矩阵、非 Case 的 pytest 密钥初始化和本地路由测试，A/B 已重跑。

## PostgreSQL 身份与状态

- Run 及 Compose Project 为 ws01st70fc1e45b999e358a0ab4379，Case 为 ws02prompt。desktop-linux，Engine 48b806ba-e30d-48a2-be42-ae75c0bb41ec，集群 7718288019565649954，控制库 OID 16384。
- current_database() 为 ws01_db_d853ad57df28658e21766c5c20550052c96d4966，OID 16402。current_user 为 ws01_rt_d853ad57df28658e21766c5c20550052c96d4966，OID 16401。Owner 为 ws01_owner_d853ad57df28658e21766c5c20550052c96d4966，OID 16400。
- 数据库注释匹配 Run 与 Case。使用正式凭据机制，未回退普通连接。核验后由 Case Owner 在事务内应用现有 Alembic 离线 SQL 至 e13_create_auth_account。运行角色对 app 的 CREATE 权限实测为 false。
- 两个租户、三个模板、九个版本。目标模板从 active / draft / draft 变为 inactive / active / draft，重复激活结果相同。回读目标 ID、激活标志和状态，其他模板保持原状。
- 匿名 401，viewer、operator 和租户参数不符均 403，其他租户版本 ID 及不存在的版本均 404。跨租户停用也被拒绝。每次拒绝后快照不变。真实 UPDATE 影响一行后注入 SQL 除零错误，响应 500，回读确认回滚。

## 清理核验

正式 V3 Case cleanup 连续两次返回 CLEANUP_COMPLETED，本地回执 CLEANED。移除容器前按名称和 OID 查询，数据库、Owner 与 Runtime 角色、关联会话、未完成 Case 的计数均为零。

静态审查 attested、release_docker、remove_bootstrap 和调用链后，持锁复核引擎、资源快照、网络和卷独占性、凭据文件身份与 ACL。精确释放下列资源。

- 容器 8e1bb64b4660b3f70ab0c7cc009045b1b67e05e7b54bb8c0c47d6daf6c45d5ff
- 网络 efc0d8d5677492d303a88d7ef008dd63be3f10d58d0a7729579df11a1bee9ff4
- 卷 ws01st70fc1e45b999e358a0ab4379_test_postgres_data

独立进程按引擎、ID、卷名、Run 及 Compose 标签复查，专属资源和辅助容器均不存在。凭据、Bootstrap 目录、意图文件及锁不存在。保留生命周期清单、回执、compose.yml 和 environment.example。

## 交付边界

未发现本任务未解决的 P0/P1。资源所有权及同租户细分授权留给 WS02-03。当前仓库未见前端代码，商品目录按认证处理，商品后台与评测用例写入限管理员，自动文档关闭，需复核客户端兼容性。真实回归依赖工作区已有的 WS-01 Case 支持，单独检出本提交需另行具备该基础设施。保留原有 5 个跟踪文件修改及 72 个未跟踪文件。

## 本次文件清单

- `backend/.env.example`
- `docker-compose.yml`
- `backend/app/api/v1/aftersales.py`
- `backend/app/api/v1/agents.py`
- `backend/app/api/v1/content.py`
- `backend/app/api/v1/evaluations.py`
- `backend/app/api/v1/knowledge.py`
- `backend/app/api/v1/llm.py`
- `backend/app/api/v1/orders.py`
- `backend/app/api/v1/products.py`
- `backend/app/api/v1/prompts.py`
- `backend/app/api/v1/router.py`
- `backend/app/api/v1/tickets.py`
- `backend/app/api/v1/users.py`
- `backend/app/core/auth_dependencies.py`
- `backend/app/core/config.py`
- `backend/app/core/security.py`
- `backend/app/main.py`
- `backend/app/services/auth_service.py`
- `backend/tests/conftest.py`
- `backend/tests/test_auth_api.py`
- `backend/tests/test_prompt_api.py`
- `backend/tests/test_prompt_service.py`
- `backend/tests/test_rbac_api.py`
- `backend/tests/test_rbac_dependencies.py`
- `backend/tests/test_ws02_postgres.py`
- `backend/tests/test_ws02_route_security.py`
- `docs/upgrade-v2/workstreams/WS02-API-PERMISSION-MATRIX.md`
- `docs/upgrade-v2/workstreams/WS02-02-DELIVERY.md`
