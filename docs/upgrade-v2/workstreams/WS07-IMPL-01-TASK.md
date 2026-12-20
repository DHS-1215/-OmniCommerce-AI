# WS07-IMPL-01 Dataset / Run / Metrics 核心持久化

负责人授权状态为 AUTHORIZED / READY_TO_IMPLEMENT。ChatGPT 已完成技术方案审查。实施基线为 `feature/v2-governance-foundation` 上的 `b578efc893204c502d1547b14c3ac797cb7fe914`。工作区原有改动受保护。

授权范围包括 Dataset、不可变版本与完整 Case 快照、可追溯同步 Run 与独立 Case Result、版本化 Metrics、兼容迁移、新增 API、针对性自动化测试及任务记录。GOV-002 独立验收证据仍为 NOT VERIFIED。已读规则未规定该证据是本任务的强制门禁。

交付检查项：

- 完整 Case 快照与递增版本同事务发布，保存内容哈希，原 Case 更新不改变发布版本。
- 新 Run 固定版本、执行配置与指标清单，禁止重复启动。Run 与每条 Case 的统计一致，批次部分失败保留已提交结果。
- 认证、管理员写权限、租户隔离、Knowledge ACL 和 WS-02 独立事务语义得到继承。旧记录保留并可由原 API 查询。
- Alembic 单链增量迁移，针对性 SQLite、Mock 和静态验证，四份工程记录齐备。

Gateway、Provider、ModelCallLog 关联、Trace 脱敏、Agent Runtime、RAG/Agent 专项和真实服务验证超出本任务范围。真实 PostgreSQL 验证由 WS07-IMPL-03 单独授权。Git Commit 和 Push 不在授权内。
