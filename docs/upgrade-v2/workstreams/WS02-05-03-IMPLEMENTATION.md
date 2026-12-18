# WS02-05-03 实施记录

## P1-02 三态调用链迁移（2026-12-16）

本子项状态：PENDING_REVIEW；不代表 WS02-05-03 已验收。36 项原失败均已迁移并通过；原有测试没有删除或跳过。失败分类及逐项处理如下，方括号里的每一个组合均为一项：

- `test_write_outcome`：`[factory, begin, write, flush, rejected, close, convert, none] × [ticket, aftersale]`，共 16 项。原测试无可信租户、Key，且 Session 未实现幂等唯一键事务（A/B）；已使用实际 Tool → 适配器 → 幂等事务服务及 Session 替身。factory / begin 时历史同键尚未核实，三态由 NOT_COMMITTED 改为 UNKNOWN（C）；其余继续核验写入次数、回滚、提交及关闭。flush 故障实际注入在 `flush()`。提交阶段 SQLSTATE 23 明确约束拒绝原被归为 UNKNOWN（D），现仅在无其他异常上下文且存在对应 IntegrityError 时标为 NOT_COMMITTED，连接中断仍为 UNKNOWN。
- `test_disconnect_has_unknown_outcome_for_both_server_results[False/True-ticket/aftersale]`，共 4 项（A/B）：客户端收到相同断连时，无论替身模拟服务端是否提交，均断言 UNKNOWN、不重复业务调用和关闭。
- `test_actual_task_cancel_at_transaction_boundary[write/commit/close-ticket/aftersale]`，共 6 项（A/B）：在新调用链的真实等待点取消，分别断言 NOT_COMMITTED / UNKNOWN / COMMITTED、取消传播及资源清理。
- `test_cancel_during_commit_survives_close_error[ticket/aftersale]`，共 2 项（A/B）：断言提交期间取消、关闭异常的 cause、UNKNOWN 与调用次数。
- `test_real_tools_through_agent_coordinator[write/unknown/close/convert/audit/audit_unknown]`，共 6 项（A/B）：通过实际两个 Tool 与客服协调函数，继续断言先前提交、后续失败、禁止后续写入和审计异常状态。
- `test_real_tool_commits_before_audit_fails[ticket/aftersale]`，共 2 项（A/B）：通过实际 Tool、协调函数及审计替身，断言业务只执行一次、COMMITTED 和审计异常。

相关无数据库联合回归 305 通过、0 失败、0 跳过，10 条依赖弃用警告：包括原 36 项、Agent 节点与审计、HTTP 最终响应、幂等事务、四入口交叉重放、Evaluation、RBAC、ACL、认证、日志隔离及 Model Gateway。使用真实业务代码配合 Session、事务、Repository / 外部服务替身；SQLAlchemy / PostgreSQL 真实并发、真实断连、提交和连接池归还仍 NOT VERIFIED。全 `app` 与 `tests` 的 compileall 和 `git diff --check` 通过；后者不检查未跟踪文件。未连接 PostgreSQL、操作 Docker、运行迁移或创建 Commit。

## 六项首轮回归整改（2026-12-16）

状态 IN_PROGRESS，不标记 PENDING_REVIEW。首轮两项 Tool 失败是调用方替身缺少必需的根 Key，四项 HTTP 失败是请求替身缺少 headers；这六项在触及真实事务之前失败。原 Session 替身还不具备幂等事务的 SQL 和生命周期能力，因此补充 Key、请求头和单事务替身，并继续断言已提交业务效果、回滚次数及调用方 Session 未提交 / 回滚。源码中认证使用独立 Session；新增测试用真实无绑定 AsyncSession 核验业务 Session 在认证结束和创建入口前没有开启事务。测试不访问数据库。

发现幂等服务返回前抛出带业务状态的普通异常时，HTTP 通用错误处理器不能从异常属性读取状态；两个创建路由现在在异常边界将已知三态放入请求状态后重新抛出。真实 FastAPI TestClient 注入服务异常及提交成功后的响应序列化异常，验证最终 HTTP 500 返回安全状态且不重试创建。

本轮相关回归：180 通过、0 失败、0 跳过，10 条弃用警告，包含原六项、两个资源的 HTTP / Agent 双向同键重放、同键不同指纹、不同键、缺失 Key、认证会话、上述 HTTP 故障及 Agent / Evaluation 回归。测试使用 Session、Repository、模型及外部服务替身。一次包含原 `test_write_commit_outcome.py` 的扩展运行出现 36 失败、177 通过；这些测试仍以旧非幂等 Tool、无租户对象和无 Key 的替身触发当前调用链，且部分取消测试等待未进入的旧故障点。不能把它们作为已通过的三态回归，必须按新调用链补齐等价故障覆盖后重跑。真实 PostgreSQL 事务、锁竞争、网络断连和连接归还仍为 NOT VERIFIED。

## 四入口接入进行中（2026-12-16）

状态 IN_PROGRESS，尚未满足 PENDING_REVIEW。已开始接入 HTTP 工单、售后与对应客服 Tool：请求 Key 经请求 Session 上下文传递，Tool 使用幂等 Session 适配器，共用 `create_idempotently`；新增配置项保存 HMAC 密钥版本及历史密钥，不设默认密钥。客服节点构造业务 metadata 时移除了由服务端生成的会话和 Task 标识，保留用户 metadata。当前接入是未完成的工作区草稿，尚未证明完整异常传播、认证重放和所有既有合同。

本轮初次无数据库回归（`test_idempotency_transaction_service.py`、`test_idempotency_primitives.py`、`test_idempotency_commands.py`、`test_write_tool_transactions.py`）为 39 通过、6 失败；失败的旧测试未提供现已要求的幂等 Key / 请求头，且其事务替身基于旧 API 事务所有权，需按新合同补齐，不得将失败视为通过。新增 `test_idempotent_customer_entrypoints.py` 两项通过，使用 Session / 存储替身验证两个资源的 HTTP 创建到 Agent 同键重放；不代表真实 PostgreSQL 验证。

剩余：完成四入口真实调用链故障注入、冲突与授权拒绝、Agent 审计和 UNKNOWN、HTTP 最终响应失败、历史密钥、原有三态及完整相关回归；核验并解决六项失败。当前草稿的定向 compileall 与 `git diff --check` 已通过，后者不覆盖未跟踪文件。密钥部署、真实 PostgreSQL 并发和网络断连仍为 NOT VERIFIED；未连接数据库、未执行迁移。

## 两项 P1 定向整改（2026-12-16）

状态：IN_PROGRESS，等待独立审查。前置校验不能证明历史同键操作未提交：前置错误保守保留 `business_commit_status=UNKNOWN`，并以 `attempt_commit_status=NOT_COMMITTED` 和 `historical_commit_status=UNKNOWN` 区分本次尝试与历史结果。Tool Session 创建失败也按历史未知处理。唯一键冲突未插入时立即进入 `existing_unverified`，随后恢复 lock_timeout、查询或验证失败不会声称历史操作未提交；已取得创建权后的提交前失败仍按 NOT_COMMITTED 处理。不同 Key 仍代表不同业务意图。

事务退出失败可能遮盖业务回调的 `CancelledError`。服务现在识别异常上下文中的取消，保留对应事务阶段的状态并继续抛出原取消，清理异常保留为 cause；Tool 适配器继续传播取消，不自动重试。故障注入覆盖前置密钥缺失 / 编码失败、历史密钥不可用、冲突后超时设置恢复失败、历史查询失败、原 UNKNOWN 同键恢复、会话工厂失败，以及直接服务和 Tool 适配器在写入或提交期间取消、事务退出成功或 DBAPIError 的组合，并核对业务创建次数、状态、异常链和会话关闭。

本轮实际执行：`backend/.venv/Scripts/python.exe -B` 启动 pytest（`-p no:cacheprovider`），运行 `test_idempotency_transaction_service.py`、`test_idempotency_primitives.py`、`test_idempotency_commands.py`、`test_write_commit_outcome.py`、`test_write_tool_transactions.py`、`test_agent_terminal_audit.py`、`test_agent_log_isolation.py`、`test_agent_evaluation_terminal.py`、`test_evaluation_statistics_contract.py`、`test_evaluation_tool_policy.py`、`test_evaluation_case_transaction.py`、`test_evaluation_denial_chain.py`：207 通过、0 失败、0 跳过，10 条弃用警告。测试进程临时追加本机既有 uv 包缓存的路径；未安装依赖或连接服务。此前直接使用现有虚拟环境运行前五个文件为 74 通过、13 失败，原因是缺少 `opensearchpy`，失败发生在导入时。compileall（缓存写入系统临时目录）和 `git diff --check` 通过；后者不检查尚未跟踪文件。

上述是实际服务代码配合 Session、事务及外部服务替身的编排验证，不是真实 PostgreSQL 证据。真实唯一键竞争、事务清理异常、提交结果和连接归还仍为 NOT VERIFIED；四个业务入口未接入、迁移未执行。共享连接池竞争等既有遗留事项继续保留。

## 事务所有权适配（待技术审查）

状态仍为 IN_PROGRESS，不标记 PENDING_REVIEW 或 ACCEPTED。基于批准的“现有业务 Session 中完成幂等记录与业务资源原子提交”合同，新增 `execute_idempotent_write_tool`：适配器创建、关闭独立 Tool Session，并复制调用方授权上下文；`IdempotencyTransactionService` 独自开始和结束事务，创建幂等记录、业务资源与结果快照后一次提交。服务拒绝已有活动事务，不嵌套事务。适配器根据事务服务结果或异常保留 NOT_COMMITTED / COMMITTED / UNKNOWN，不自动重试。旧 `execute_write_tool` 和四个业务入口保持原行为，新适配器尚未接入入口。

当前工单 HTTP 与售后 HTTP 均由 FastAPI 依赖创建并关闭请求 Session，API 的 `db.begin()` 开始和结束事务；现有两个 Tool 均由各自工厂创建 / 关闭独立 Session，旧包装器 `session.begin()` 管理事务。后续 HTTP 接入需要让幂等服务替代现有 API 事务边界；Tool 接入需使用本次会话适配器，不能在旧包装器已开启的事务中嵌套调用。

本轮最终业务代码修改后执行完整无数据库联合回归：354 通过、0 失败、0 跳过，1 条依赖弃用警告。测试采用 Session、事务和数据库替身，覆盖单一事务所有者、单次提交、快照异常原子回滚、提交未知、提交后关闭失败及同键重放。未连接 PostgreSQL、未执行迁移；真实唯一索引竞争、锁等待、断连提交状态及连接归还仍为 NOT VERIFIED。密钥部署与四个入口接入亦未完成。

统一事务服务阶段：IN_PROGRESS，尚未宣布完成。新增 `IdempotencyTransactionService` 草案：调用方提供空闲 Session，服务拥有单个事务，通过 PostgreSQL `ON CONFLICT DO NOTHING` 竞争唯一键，同事务创建业务资源及成功快照，重放前调用授权读取；提交期间异常保守标识 UNKNOWN。模型和新迁移草案补充 `result_json`；迁移未执行。

无数据库替身测试覆盖首次创建、重放、指纹冲突、不同 Key、模拟并发、等待超时、回滚、提交未知、历史密钥及授权拒绝；这些不证明真实 PostgreSQL 锁等待或提交结果。初次联合回归 348 通过、0 失败、0 跳过，1 条依赖弃用警告。当前 Agent Tool 已验收包装器在调用业务回调前已经开启事务，而新服务要求空闲 Session 并自行拥有事务，二者不能直接嵌套；下一阶段须设计并测试保持 P1-02 三态的事务适配。Tool 与幂等状态端到端一致性及真实数据库验证尚未完成。

随后调整数据库不可用时的保守 UNKNOWN 分类；最终定向回归 60 通过、0 失败、0 跳过，含统一服务、指纹及既有 Tool 三态测试。compileall 和 git diff --check 通过；此前 348 项联合回归发生在该最后调整之前。

状态：IN_PROGRESS，尚未达到 PENDING_REVIEW。负责人已澄清不同 Key 是不同业务意图，UNKNOWN 恢复必须沿用原 Key；用户业务 metadata 纳入指纹，可信审计信息单独传递。当前已增加未接入业务的 Domain Command、版本化键 / 指纹基础、幂等记录模型及新 Alembic revision 草案。尚未实现 HTTP / Agent 接入、唯一约束竞争服务、结果重放、密钥部署或 UNKNOWN 恢复；不得将当前实现视为业务幂等保护。迁移没有执行。

原阻断已由负责人澄清：服务端仅保证同 Key 去重，不承诺跨 Key 去重；首次请求前调用方持久化原始 Key。现有 Agent metadata 分离仍须实际接入并通过测试，不能通过字段名过滤用户 metadata。

本次无数据库联合回归 340 通过、0 失败、0 跳过，1 条依赖弃用警告；新增测试只验证 Domain Command 和模型唯一约束定义，不验证数据库事务或业务幂等。没有真实 PostgreSQL、网络断连或连接归还证据；未执行迁移。WS02-04-04-02 已验收状态不变。共享连接池竞争 P1、普通转人工类别兼容、Task 取消 P2 继续保留。
