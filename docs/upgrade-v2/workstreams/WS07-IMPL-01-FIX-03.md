# WS07-IMPL-01-FIX-03 修复记录

状态为 PENDING_REVIEW。修复 Evaluation output_summary 的递归动态异常字段过滤。

字段名统一处理大小写、分隔符及常见驼峰形式。在字典、数组及其嵌套对象中，对 error、error_*、*_error、exception、exception_*、*_exception、traceback、stack_trace 和 stacktrace 对应字段的整个值替换为占位符。受控 error_code 继续由既有白名单处理。过滤发生在 flatten 和 800 字符截断之前，普通 answer、状态和 metadata 保留。

公开 Agent API 测试覆盖 shopping_guide 和 operation_copilot 两类入口，使用合成异常标记检查数据库 output_summary、Result 与 Report。另覆盖顶层、metadata、深层数组、大小写、字符串／对象／数组字段值、正常字段保留及固定错误代码。既有测试继续覆盖 UNKNOWN/FAILED、指标与版本化 Run、独立 Case 事务。

使用 backend/.venv-ws01 的定向 pytest 回归，149 通过、0 失败、0 跳过，有 1 条 Starlette/AnyIO 弃用警告。测试为 SQLite 内存、Mock 和进程内 ASGI，不代表真实 PostgreSQL 或 Provider 验证。完整命令见 DELIVERY。

摘要截断与字段过滤不构成完整 PII 脱敏。历史 EvaluationResult 未修改。真实 PostgreSQL、真实 Provider 与历史数据治理仍为 NOT VERIFIED。
