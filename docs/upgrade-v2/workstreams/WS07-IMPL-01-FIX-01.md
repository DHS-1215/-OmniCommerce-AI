# WS07-IMPL-01-FIX-01 修复记录

授权范围为 Evaluation 持久化执行入口、旧 HTTP 结果兼容以及 Metrics 版本规则。原 TASK 保持原始范围，验收状态为 PENDING_REVIEW。

公开的 RAG 和 Agent Service 方法统一调用版本化运行路径。旧的未版本化实现仅保留为内部 `_run_*_unversioned_compat` 回归路径，不由正式 API 使用。原有相关回归测试改为明确调用该内部路径，测试断言保留。公开方法和旧 HTTP 路由均增加对 Run 和快照关联的验证。

恢复输入和输出摘要的原 `_truncate` 语义，以及 `case_no`、`case_type`、`runner` 和 Agent 类型。运行配置的自定义 metadata 先合并，系统字段随后写入以防覆盖。完整 Case metadata 继续保存在版本快照中，不额外复制到结果 metadata。原请求和响应 Schema 不变。

指标定义变化须升级 definition_version，计算语义变化须升级 calculator_version。Run 保存清单，Result 保存实际版本。测试覆盖结果版本与 Run 清单一致，以及版本不匹配时拒绝启动。

最终验证在 backend 目录使用 .venv-ws01 的 pytest、SQLite 内存数据库及 Mock Evaluator，127 通过、0 失败、0 跳过，1 条 Starlette/AnyIO 弃用警告。具体命令见 DELIVERY。未连接真实 PostgreSQL 或 Provider。

仍待裁定的 P2 为同租户跨用户幂等键范围、Registry 版本人工维护，以及 WS-02 权限矩阵新增路由映射的归档责任。矩阵内容在本修复中保持不变。真实 PostgreSQL 提交边界和迁移验证仍由后续任务承担。
