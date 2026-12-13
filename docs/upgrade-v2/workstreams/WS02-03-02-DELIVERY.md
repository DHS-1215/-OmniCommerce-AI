# WS02-03-02 统一资源授权合同与 KnowledgeDocument ACL

2026-12-13 · PENDING_REVIEW · 基线 `6b7cba6ff7b7a7575b152b0c3fda5169affb7def`

## 实现与边界

- `backend/app/api/v1/resource_context.py` 的 bind_principal 从 require_current_user 获取数据库校验过的 CurrentUser，通过请求共用的 AsyncSession.info 传给 Knowledge、Agent、评测及下游工具，finally 清除。后台调用仅提供 tenant_id 或 user_id 时拒绝。没有新增服务身份或改变 WS02-02。
- `backend/app/core/resource_authorization.py` 中 AuthorizationService.allows 依次检查用户、租户、基础角色、ACL、软删除和检索状态。read 支持现有 admin、operator、viewer。user 的 subject_id 与 CurrentUser.user_id 的 UUID 字符串匹配。没有 Owner 特权。写入先检查 admin，已有文档状态变更还要求可读。grant 只表达 read。
- `backend/alembic/versions/9c9c22e1cf47_create_core_data_models.py` 已有可空 JSONB。历史 NULL、{} 读取时兼容，不回写。旧的非空 roles 对象不符合 v1，拒绝访问。KnowledgeService.upload_document、seed_core_data.py 和 KnowledgeDocument.before_insert 在新建时使用 creation_acl。无 ACL 时持久化 `{"schema_version":1,"visibility":"tenant","grants":[]}`。受控内部上传可写 restricted。HTTP 不接收 ACL 管理指令。未新增路由、DDL 或回填。ORM 事件不约束直接 SQL 或批量 Core 写入。
- `backend/app/repositories/knowledge_repository.py` 在统计、分页前应用授权。详情与列表保留既有元数据可见性，parser_status 可空。检索和切片只接受 indexed、active，双重核对父子租户和软删除。批量接口 get_chunks_with_documents_by_ids。新建入库期间直接写本次新建的切片与状态，避免为上传者赋予后续读取权限。
- `backend/app/services/knowledge_service.py` 在检索前读取允许的文档和切片 ID 对。search 与 ask 只让匹配的候选进入重排、日志、返回和问答上下文。KnowledgeTools 在调用前验证同一主体。

## 权限反例矩阵

| 场景 | 预期与实测 | 证据 |
| --- | --- | --- |
| 匿名、无主体的内部调用 | HTTP 401，工具返回 UNAUTHORIZED | PostgreSQL、单元 |
| 同租户共享、历史 NULL 和 {} | 可读，历史值不变，新建空值规范化 | PostgreSQL |
| 跨租户且 grant 匹配 | 租户参数不符 403，外租户 ID 不返回 | PostgreSQL、单元 |
| 未知基础角色、未知 action | 拒绝，grant 不提升角色 | 单元 |
| Restricted 用户、角色 | 仅匹配者可见，未授权 admin 同样不可见 | PostgreSQL |
| 版本、字段、主体、动作非法 | 整份 ACL 拒绝，含混合有效与无效 grant | 单元、旧 roles 对象实库 |
| deleted_at 非空 | 文档或对应切片不可用 | PostgreSQL |
| disabled | 可列元数据，不可参与正常检索 | PostgreSQL、模拟候选 |
| 修改状态 | viewer 拒绝，admin 仅更新可读文档，独立查询确认 ACL 不变 | PostgreSQL |
| 列表、批量、搜索、工具 | 总数和分页只含可见行，拒绝未授权父文档，忽略冒报用户 | PostgreSQL、模拟候选 |
| 上传 | viewer 拒绝，HTTP 无法指定 ACL，内部 restricted 持久化，创建者无自动读取权限 | PostgreSQL、外部替身 |

## 最终测试记录

各套件按最后一次执行计数，合计 55 通过、0 失败、0 跳过。

| 分类 | 通过 | 证据范围 |
| --- | ---: | --- |
| 单元和静态合同 | 32 | test_knowledge_acl 21、test_rbac_dependencies 6、test_auth_service 3、test_ws02_route_security 配置与路由矩阵 2 |
| 无数据库的替身测试 | 5 | 缺主体的 Service 与 Tool 1，路由 fixture 4 |
| 隔离 PostgreSQL | 16 | test_knowledge_acl_postgres 的 storage_and_access 1、auth_api 4、rbac_api 4、prompt_api 4、prompt_service 2、ws02_postgres 1 |
| 隔离 PostgreSQL 加外部替身 | 2 | search_boundary 模拟检索候选，upload_acl 模拟对象存储、Embedding 与索引，实际解析、分块、SQL 写入和独立回读 |
| 其他真实服务 | 0 | 未调用模型、MinIO、Qdrant 或 OpenSearch |

本地 37 项通过，有一条 Starlette 使用 AnyIO 已弃用别名的警告。Case 最终 18 项通过。上传测试初次将原始文本与含标题切片作全等比较失败，按 ParsedSection.to_text_block 行为改为验证正文后缀，仍精确检查两行 ACL 与 indexed 状态。Prompt 回归包括 UPDATE 后数据库异常回滚及重复激活。

## PostgreSQL 与清理

- WS-01 V3 PostgreSQL 单服务 Run / Compose Project `ws01std0f9c6575d9cb627242ffd28`，Case `ws02acl`。desktop-linux 引擎 `48b806ba-e30d-48a2-be42-ae75c0bb41ec`，集群 `7718596134808117282:16384`。
- 数据库、Owner、Runtime 分别使用 ws01_db_、ws01_owner_、ws01_rt_ 加后缀 `c1eabbfc5bb22dce16571c7f686b738a69419cd3`。OID 依次为 16402、16400、16401。正式 provision 与 verify 成功。核对资源、数据库注释、系统标识及 OID 后，事务内切换至 Case Owner，在 app 执行现有 Alembic 离线 SQL 至 e13_create_auth_account。Runtime 实测 current_database、current_user、OID、注释和 revision 匹配，app CREATE 为 false。未扩大权限。
- 仅挂载只读源码测试副本和本 Case 固定凭据。首次辅助容器因路径校验器仅适配仓库盘符，在启动前停止。核对精确路径与身份后移除，后续核对路径和文件同一性。未使用常规数据库 URL 连接。
- 正式 case cleanup 两次返回 CLEANUP_COMPLETED。独立查询按名及 OID 核对数据库、角色、活动连接、未完成控制记录，结果为 `0|0|0|0`。
- 复核 attested、release_docker、remove_bootstrap 的实现与归属检查，核对独占网络和卷、引擎、文件身份后精确释放。容器 `1f7b81900b426307165bc5f315c889101a78dc8b91819f4ac05cca8a7c4bedbb`，网络 `7e6231c06677c520ae8c05c98780eca12e746debdabc6fc2a0c90f3207b97d3c`，卷为 Run 名加 `_test_postgres_data`。独立检查容器、辅助容器、网络、卷、Bootstrap、临时凭据、锁及 intent 均无残留。保留历史记录，Case 为 CLEANED，Run manifest 仍为 RUN_READY，资源状态以独立检查为准。

## 后续边界

列表需扫描租户内符合查询的行，检索快照随切片数量增长，未做规模压测。检索期间并发撤权、索引内容与数据库不同步、过滤后不足 top_k 的情况仍需 WS-04 在索引过滤、HybridRetriever 接入、命中后数据库复核与评测中处理。本轮未验证真实索引、真实问答和完整 Agent 执行。WS-01 既有本地测试基础设施未纳入提交。等待技术审查和项目负责人验收。
