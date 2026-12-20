# WS07-IMPL-01-FIX-04 修复记录

状态为 PENDING_REVIEW。负责人已授权本任务，范围为 Evaluation 摘要中的通用异常字段过滤和有限自检。

字段名先拆分常见驼峰及连续大写边界，再统一分隔符和大小写。按完整语义 token 识别 error、exception、traceback、stacktrace，以及相邻 stack / trace。受控的 error_code 仍由原白名单处理。匹配字段的完整值在递归过程中替换，发生在 flatten 和原有 800 字符截断之前；普通 answer、Agent 状态及业务 metadata 保留。此规则不是完整 PII 脱敏。

公开客服 Agent API 使用合成标记验证 aftersale_error_message 不进入数据库 output_summary、Result 和 Report。额外测试覆盖多种字段命名、大小写、深层对象与数组、普通字段及错误代码。既有定向回归覆盖 FAILED/UNKNOWN、指标内存计算、Run/Snapshot 关联与独立事务。

在 backend 目录使用 .venv-ws01 的 pytest 执行 DELIVERY 所列九个定向测试文件，166 通过、0 失败、0 跳过，1 条 Starlette/AnyIO 弃用警告。使用 SQLite 内存、Mock、进程内 ASGI。未连接真实 PostgreSQL 或 Provider。

有限自检检查了本次 token 匹配、递归、元数据和错误码保留、摘要截断、API 测试以及版本化调用边界，未发现新的实质性 P0/P1。真实 PostgreSQL 与 Provider、历史数据治理、完整 PII 脱敏、latency null 兼容、幂等键作用域、指标版本维护及 WS-02 矩阵归档责任按原记录延期。
