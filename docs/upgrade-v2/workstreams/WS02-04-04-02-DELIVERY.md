# WS02-04-04-02 Tool 业务事务和 Evaluation Case 事务

## 正式验收与关账

负责人已正式批准 P1-02 为 **ACCEPTED**，WS02-04-04-02 整体为 **ACCEPTED / CLOSED**；独立审查结论为 READY_FOR_OWNER_ACCEPTANCE。P1-01 的 ACCEPTED 状态及其验收 Commit 保持不变。状态同步日期为 2026-12-16；P1-02 代码当前尚未提交，负责人未指定其验收 Commit。以下 PENDING_REVIEW 和 IN_PROGRESS 为当时的历史交付状态，不改变本次正式验收结论。

WS-02 整体仍为 IN_PROGRESS，下一阶段按既定顺序为 WS02-05 Idempotency & Database。真实 PostgreSQL 提交边界、网络断连及连接归还尚未验证；共享连接池竞争 P1、普通转人工 `manual_handoff` 类别兼容问题、系统范围 Task 取消 P2 和后续跨请求幂等继续独立跟踪。历史 PostgreSQL 聚合及其他未验证事项继续保留。

## P1-02 无数据库阶段（PENDING_REVIEW）

2026-12-16 普通业务异常定向修复：客服 Service 直接调用和 BaseAppException HTTP 处理器合并调用级写 Tool 状态，保留异常类型、错误码、HTTP 状态和原始异常链；原 data 为字典时保留字段，为非字典时使用 `original_data`，无状态时保持原响应。新增 ASGI 替身测试覆盖三态、混合状态、原数据、并发隔离、AgentAuditError 和 ContextVar 恢复。相关无数据库联合回归 331 通过、0 失败、0 跳过；工作流及数据库均为替身。真实 PostgreSQL、网络断连和连接归还仍未验证。

2026-12-16 HTTP 最终编码故障修复：客服请求在 `request.state` 保存独立写 Tool 状态列表，Service 的调用级 ContextVar 复用该列表；最终响应编码异常时，通用 500 处理器只输出工具名和提交状态。ContextVar 在 Service 退出时恢复，请求状态随请求生命周期释放。已经发送响应头或部分响应体后的错误无法保证替换为 500。

真实 FastAPI TestClient 在最终成功响应 `JSONResponse.render` 注入失败，覆盖两种 Tool 的 COMMITTED / UNKNOWN、混合 NOT_COMMITTED 与 COMMITTED、混合 COMMITTED 与 UNKNOWN、无写入状态及并发请求；另验证 AgentAuditError 的 503 路径。数据库与工作流为替身。相关无数据库联合回归 324 通过、0 失败、0 跳过，1 条依赖弃用警告；compileall 和 git diff --check 通过。命令：`.venv-ws01/Scripts/python.exe -m pytest -q -p no:cacheprovider tests/test_customer_http_outcomes.py tests/test_customer_write_audit_outcomes.py tests/test_write_commit_outcome.py tests/test_evaluation_statistics_contract.py tests/test_evaluation_metrics.py tests/test_agent_workflow_tracking.py tests/test_agent_evaluation_terminal.py tests/test_evaluation_denial_chain.py tests/test_write_tool_transactions.py tests/test_evaluation_tool_policy.py tests/test_evaluation_case_transaction.py tests/test_tool_transaction_contract.py tests/test_agent_connection_lifecycle.py tests/test_agent_log_isolation.py tests/test_agent_terminal_audit.py tests/test_agent_task_mismatch.py tests/test_llm_gateway.py tests/test_model_transaction_unit.py tests/test_ws01_session_factory.py tests/test_sse_lifecycle.py tests/test_provider_stream_cleanup.py tests/test_rbac_dependencies.py tests/test_ws02_route_security.py tests/test_knowledge_acl.py`。最终独立审查尚待新 Reviewer，当前仅实施者自审。

2026-12-16 定向修复：客服 Service 在调用级状态仍有效时构造响应并预检 API envelope 的 JSON 序列化。构造或序列化异常且存在写 Tool 状态时，沿用 500 / INTERNAL_SERVER_ERROR，返回仅含工具名和提交状态的 `data.write_tool_outcomes`，以异常链保留内部原因；无写入状态时继续传播原异常。示例：`{"success":false,"code":"INTERNAL_SERVER_ERROR","message":"Internal server error","data":{"write_tool_outcomes":[{"tool_name":"create_aftersale_ticket","business_commit_status":"UNKNOWN"}]},"request_id":"r"}`。

故障注入覆盖工单及售后 COMMITTED、UNKNOWN、COMMITTED 与 UNKNOWN 并存、无写入状态、响应 JSON 序列化失败和既有审计异常路径；调用真实 Service 和路由函数，工作流和数据库为替身。相关无数据库联合回归 315 通过、0 失败、0 跳过（1 条依赖弃用警告）。真实 PostgreSQL、真实网络断连与连接归还未验证。普通转人工 `manual_handoff` Schema 不兼容仍为既有独立 P1；成功状态回答措辞为 P2。

独立审查指出的最终回答和外层审计状态传播已定向修复。新增测试通过实际售后、转人工、回答和 Task 终态节点注入审计故障，并验证 COMMITTED / UNKNOWN 状态、503 结果及并发调用隔离；模型、持久化和工具执行使用替身。本轮联合无数据库回归 309 通过、0 失败、0 跳过，1 条依赖弃用警告。真实数据库、网络及连接回收仍未验证。

测试还发现已有转人工输入兼容问题：非投诉分支构造 `manual_handoff` 工单类别，但请求 Schema 的类别枚举未包含该值；此次转人工审计测试使用现有 Schema 接受的投诉分支。此问题未在本次事务审计验证中修复，须单独评估其业务影响。

工单和售后写 Tool 使用 NOT_COMMITTED、COMMITTED、UNKNOWN；提交阶段连接中断保持 UNKNOWN，提交返回后关闭或转换失败保留 COMMITTED。客服 Agent 汇总已提交操作，在 UNKNOWN 后阻止后续写入，并向调用方和审计失败异常传播状态。提交期间取消继续传播 CancelledError，附带提交状态。

无数据库联合回归 288 通过、0 失败、0 跳过（1 条依赖弃用警告）。覆盖两个 Tool 的事务阶段故障、同一连接异常下两种服务端模拟结果、实际 Task 取消、客服协调及独立审计失败；Service、Session、持久化和外部依赖使用受控替身，并非真实 PostgreSQL 验证。真实数据库提交、网络断连及资源清理仍待另行授权验证；共享连接池竞争 P1、系统范围 Task 取消 P2、真实 PostgreSQL 聚合验证继续保留。WS02-04-04-02 整体仍为 IN_PROGRESS。

此前状态：WS02-04-04-02 整体为 IN_PROGRESS；P1-01 已正式 ACCEPTED，下一项为 P1-02 Tool 提交状态分类与异常恢复。各次 PENDING_REVIEW 描述保留为历史记录，当前正式状态见上方。基线 Parent：`4188b8c5a5b8a4409050111999d23c5aa8d745d8`。本任务真实 PostgreSQL 集成验证尚未完成。

## P1-01 正式验收

负责人于 2026-12-15 正式批准 WS02-04-04-02 P1-01 为 ACCEPTED，最终验收 Commit：`7a2b37d53e52e666df55c28069cf5cbcfcce8e4f`。最新定向修复的独立代码审查结论为 READY_FOR_OWNER_ACCEPTANCE：未发现该修复新增阻断性 P0/P1。该结论不等于真实 PostgreSQL 集成验收，也不代表 WS02-04-04-02 或 WS-02 整体完成。

P1-01 验收时下一项为 P1-02 Tool 提交状态分类与异常恢复；后续正式验收见上方。共享连接池竞争 P1、Task 取消 P2、真实 PostgreSQL 聚合验证及历史数据库和仓库外扩展字段兼容性继续保留；原有证据和未验证事项见下文。

## 事务合同

- 客服工单、售后 Service 只执行查询和 Repository flush，不提交、回滚或关闭调用方 Session。两个 HTTP 创建入口各自拥有请求事务；两个写 Tool 各自以现有 Case-aware `AsyncSessionLocal` 创建事务，提交后才返回成功，并将调用方 `Session.info` 的认证上下文复制到独立 Session。
- Agent Task、Step、Tool 审计仍使用现有独立日志事务；写 Tool 成功后审计失败仍抛出 `AGENT_AUDIT_PERSISTENCE_FAILED` 和 `business_result=committed`。先前写 Tool 已提交而后续 Tool 失败时，客服终态记录失败并在 metadata 中列出已提交和失败工具。
- Evaluation 以每个 Case 的独立 Session 执行评测并提交其结果；后续 Case 的失败或结果提交失败不应回滚先前 Case。关键 Agent 审计异常向上传播。原 Case 加载的业务 Session 不由新增代码提交或回滚。

## Evaluation 副作用分类

服务端 `ContextVar` 作用于一次 Agent Evaluation，工具实例以方法白名单约束；未知类或方法默认拒绝。客户端字段、metadata、提示词和工具参数不控制该上下文。写工单、写售后无条件拒绝；**本轮不提供真实写工具测试开关**，因此即使 `APP_ENV=test` 或缺失 Case 身份也不能放行。无需配置测试租户来开启写入。

已检查 Agent 注册和调用入口：

| Agent / Tool | Evaluation 可调用方法 | 拒绝 |
| --- | --- | --- |
| 客服 ProductTools | list_products、get_product_detail、list_product_skus、get_sku_detail、list_product_reviews | 未分类方法 |
| 客服 OrderTools | list_orders、get_order_detail | 未分类方法 |
| 客服 AftersaleTools | list_aftersales、get_aftersale_detail | create_aftersale_ticket、未分类方法 |
| 客服 TicketTools | list_tickets、get_ticket_detail | create_customer_service_ticket、未分类方法 |
| 客服 KnowledgeTools | search_knowledge、ask_policy | 未分类方法 |
| 导购 RecommendationTools | parse_user_need、recall_product_candidates、compare_product_skus、ask_shopping_knowledge | 未分类方法 |
| 运营 BITools | list_metrics、get_metric_definition、build_metric_query、guard_sql | execute_readonly_sql、未分类方法 |

运营 SQL 执行虽名为只读，但现有 SQL Guard 依赖文本匹配，不能证明任意 SQL 无副作用，因此 Evaluation 不执行它；这可能使依赖真实 BI 查询的运营评测无法得到原有结果。非 Evaluation 的运营业务不受此策略影响。

## 测试与证据

本轮无数据库联合回归：**169 通过、0 失败、0 跳过**，1 个 Starlette 弃用警告。测试使用内存 Session、Repository、模型或外部服务替身，不是 PostgreSQL 验证。一次新增测试首次执行因错误引用 EvaluationService 的实例而失败，改为替换 API 中使用的类方法后重跑通过。上轮审计测试的 Session 替身缺少 `info` 已修复。

| 验收 | 测试证据 |
| --- | --- |
| T01–T05 | 两个真实 Tool→Service 调用均以事务和 Repository 替身验证；先成功后失败的两种顺序保留第一个提交；客服终态标识部分成功；直接 Service 不提交或回滚调用方。 |
| T06 | 既有独立审计替身测试验证结果审计失败时抛出 committed 标记。 |
| T07–T08 | Case 独立 Session 替身验证后续 Case 失败及结果提交失败；此前提交保留且失败向外传播。 |
| T09–T12 | 写工具与未知方法拒绝、HTTP 额外字段和恶意 Prompt 不开启权限；无 Case 的 test 环境仍拒绝。没有放行真实写入的配置。 |
| T13–T16 | 关键审计异常、ModelCallLog、Case-aware 工厂、认证、RBAC、ACL 回归通过；Tool Session 替身检查相同 `AuthorizationContext` 身份和租户。 |

compileall 在系统临时缓存目录执行；`git diff --check` 通过。历史 5 个已跟踪修改和 71 个未跟踪文件受保护，本提交只包含本任务文件。

## 修改文件和调用链

`backend/app/services/{ticket_service,aftersale_service,evaluation_service}.py`、`backend/app/api/v1/{tickets,aftersales}.py`、`backend/app/tools/{ticket_tools,aftersale_tools,evaluation_policy}.py`、`backend/app/evaluations/agent_eval.py`、三个 Agent Service、客服 Agent 节点；相关测试为 `test_agent_log_isolation.py`、`test_tool_transaction_contract.py`、`test_evaluation_case_transaction.py`、`test_write_tool_transactions.py`、`test_evaluation_tool_policy.py`。

写入链为 API → 请求事务 → Service → Repository，或 Agent → Tool 独立事务 → Service → Repository → 提交 → 独立审计。评测链为 Evaluation → Case 独立 Session → Agent / 只读 Tool → 独立结果提交；Agent 日志继续独立。

## 未验证和遗留风险

- 连接池资源竞争 P1 保留：业务 Session 和独立日志 Session 共享有限连接池。不能以替身测试宣称关闭。
- PostgreSQL 真实提交、失败回滚、外键可见性、并发和 Case 清理均 NOT VERIFIED，须另行授权专属 WS-01 Case 后验收。
- 原 Session 的 Case 加载查询可能在 Agent 执行期间持有连接；本任务没有扩大到连接池或 Evaluation 调度架构。
- 真实模型与外部服务未测试；测试没有调用真实模型 API、PostgreSQL、Docker 或迁移。

## P1-01 与 P2 定向修复记录

P1-01 定向修复提交待独立审查；P1-02 的 Tool 提交状态分类尚未完成，WS02-04-04-02 整体不可视为 ACCEPTED。

- Evaluation 查询本次 Agent 返回的 Task ID 和租户，以已持久化 Task 终态判定执行结果；保留原 intent、交接、必选及禁止工具的期望评分，执行失败不得判成功。Task 为 handoff 且未声明交接期望时记录 `EVALUATION_OUTCOME_UNDETERMINED`；现有 Case 模型没有独立未知状态，因此以 failed 保存并保留原因，不声称业务执行失败。
- 每次 Agent Service 调用使用独立 Task 跟踪器。工作流抛异常后仅在 Task 已创建且仍为 running 时尝试记录 failed；原始异常继续传播，终态审计失败按 AgentAuditError 处理。并发跟踪不共享 Task 引用。
- 客服评测拒绝 Tool 保留独立审计和工具结果；审计失败阻止继续执行。P1-02 未改动。
- 无数据库联合回归 201 通过、0 失败、0 跳过，1 个弃用警告。新增测试包含真实 LangGraph 最小工作流和三个真实 Agent Service 的工作流替身；Task 查询、日志和 Case 持久化均为替身。不是三个完整生产图的真实外部服务验证。
- 已有连接池竞争 P1 保留。真实 PostgreSQL 事务、Task 查询并发与清理待新授权验证。

## P1-01 二次整改记录

- `total` 保留原始 Case 数；`attempted_count` 等于原始数量，`evaluated_count=success_count+failed_count`，`undetermined_count` 单列。成功率和失败率以 evaluated_count 为分母，分母为零时为 null。单次运行、汇总报告及比较报告均排除无法判定结果；SQL 聚合还排除历史记录中可能已有的零分。
- handoff 缺少期望的结果仍使用原有 failed 存储状态和 `EVALUATION_OUTCOME_UNDETERMINED` 原因，但综合分和任务成功率保存为 null；不是 Agent 业务执行失败。
- 本地正式交接文档使用 `expected_tools`，源码兼容历史 `tool_names`；未发现正式 `required_tools` 使用。Agent 评测对 `required_tools` 和未知期望字段明确报错，不静默忽略。`expected_tools` 与 `tool_names` 同时非空且内容冲突时拒绝；类型错误也拒绝。历史数据库内容及仓库外调用方 NOT VERIFIED，需检查后再部署。
- 无数据库回归 **216 通过、0 失败、0 跳过**。Repository 测试检查 PostgreSQL 方言 SQL 编译及替身结果，不能证明真实数据库执行；运行统计与比较聚合使用 Session/Repository 替身。未连接 PostgreSQL、操作 Docker 或执行迁移。
- 测试命令（backend 目录，`PYTHONDONTWRITEBYTECODE=1`）：`.venv-ws01/Scripts/python.exe -m pytest -p no:cacheprovider tests/test_evaluation_statistics_contract.py tests/test_evaluation_metrics.py tests/test_agent_workflow_tracking.py tests/test_agent_evaluation_terminal.py tests/test_evaluation_denial_chain.py tests/test_write_tool_transactions.py tests/test_evaluation_tool_policy.py tests/test_evaluation_case_transaction.py tests/test_tool_transaction_contract.py tests/test_agent_connection_lifecycle.py tests/test_agent_log_isolation.py tests/test_agent_terminal_audit.py tests/test_agent_task_mismatch.py tests/test_llm_gateway.py tests/test_model_transaction_unit.py tests/test_ws01_session_factory.py tests/test_sse_lifecycle.py tests/test_provider_stream_cleanup.py tests/test_rbac_dependencies.py tests/test_ws02_route_security.py tests/test_knowledge_acl.py`。
- Task Tracker 的取消状态 P2、连接池竞争 P1 和 Tool 提交结果分类 P1-02 均未在本轮处理。PENDING_REVIEW 仅表示二次整改待审，不代表整个 WS02-04-04-02 已验收。

## P1-01 统计与请求校验后续整改

- 运行统计、普通报告与比较报告统一：`total=attempted_count+skipped_count`、`attempted_count=evaluated_count+undetermined_count`、`evaluated_count=success_count+failed_count`。比例以 evaluated 为分母，零分母为 null。skipped 和带历史错误前缀的 undetermined 均不参加平均分；未知状态拒绝生成汇总。
- 比较报告逐 target 使用与普通报告相同的全量 SQL 聚合；最近 100 条限制只保留在普通报告明细中。
- Case 创建与更新仅对顶层误放的评测期望字段拒绝；嵌套 required_tools 与冲突别名拒绝。`expected_output_json` 的 `metadata`、`metadata_json`、`extensions` 和 `x_` 前缀作为非评分扩展保留，其余未识别评测键仍拒绝。历史 JSON、仓库外调用方和扩展命名约定均 NOT VERIFIED。
- 无数据库回归 **237 通过、0 失败、0 跳过**；测试命令（backend 目录，`PYTHONDONTWRITEBYTECODE=1`）：`.venv-ws01/Scripts/python.exe -m pytest -p no:cacheprovider tests/test_evaluation_statistics_contract.py tests/test_evaluation_metrics.py tests/test_agent_workflow_tracking.py tests/test_agent_evaluation_terminal.py tests/test_evaluation_denial_chain.py tests/test_write_tool_transactions.py tests/test_evaluation_tool_policy.py tests/test_evaluation_case_transaction.py tests/test_tool_transaction_contract.py tests/test_agent_connection_lifecycle.py tests/test_agent_log_isolation.py tests/test_agent_terminal_audit.py tests/test_agent_task_mismatch.py tests/test_llm_gateway.py tests/test_model_transaction_unit.py tests/test_ws01_session_factory.py tests/test_sse_lifecycle.py tests/test_provider_stream_cleanup.py tests/test_rbac_dependencies.py tests/test_ws02_route_security.py tests/test_knowledge_acl.py`。
- 首轮旧汇总替身因新增字段及全量聚合路径发生 3 项失败，按新接口更新替身；HTTP 反例初次发现既有验证异常处理器无法序列化 ValueError，改用可序列化 Pydantic 错误后通过。大于 100 条与多目标测试编译并检查 SQL、使用预计算替身返回统计，不证明数据库聚合计算；真实 PostgreSQL 与历史数据验证需另行授权。
- Task 取消 P2、共享连接池竞争 P1、Tool 提交状态 P1-02 保留；本轮不连接 PostgreSQL、不操作 Docker、不执行迁移。

## 比较报告最佳目标定向修复

- `best_target_id` 仅选择排序后首个 `avg_score` 非 null 的目标；没有有效评分时为 null。原有列表排序及平分顺序保持不变。
- `expected_output_json` 内支持约定的 `metadata`、`metadata_json`、`extensions` 和 `x_` 扩展；顶层 `metadata_json` 为现有正式字段，其他未知顶层扩展不保证持久化。历史数据库和仓库外调用方 NOT VERIFIED。
- 无数据库联合回归 **245 通过、0 失败、0 跳过**；测试以 Repository 汇总替身检查 Service 最终返回，包括空列表、全 skipped、全 undetermined、全部空评分、部分评分、多目标竞争及平分。真实 PostgreSQL 聚合 NOT VERIFIED。
- 命令（backend 目录，`PYTHONDONTWRITEBYTECODE=1`）：`.venv-ws01/Scripts/python.exe -m pytest -p no:cacheprovider tests/test_evaluation_statistics_contract.py tests/test_evaluation_metrics.py tests/test_agent_workflow_tracking.py tests/test_agent_evaluation_terminal.py tests/test_evaluation_denial_chain.py tests/test_write_tool_transactions.py tests/test_evaluation_tool_policy.py tests/test_evaluation_case_transaction.py tests/test_tool_transaction_contract.py tests/test_agent_connection_lifecycle.py tests/test_agent_log_isolation.py tests/test_agent_terminal_audit.py tests/test_agent_task_mismatch.py tests/test_llm_gateway.py tests/test_model_transaction_unit.py tests/test_ws01_session_factory.py tests/test_sse_lifecycle.py tests/test_provider_stream_cleanup.py tests/test_rbac_dependencies.py tests/test_ws02_route_security.py tests/test_knowledge_acl.py`。
- Task 取消 P2、连接池竞争 P1 和 Tool 提交状态 P1-02 保留；未连接 PostgreSQL、操作 Docker 或执行迁移。状态 PENDING_REVIEW。
