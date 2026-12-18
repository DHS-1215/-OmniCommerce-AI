# WS02-05-04 执行记录

## 正式验收（2026-12-17）

负责人正式批准 **WS02-05-04 = ACCEPTED**，并接受下方最终矩阵所列的 NOT VERIFIED 和残余风险。原始测试证据和历史阶段状态保留；本次验收不将未验证项标为 PASS，也不关闭独立的共享连接池竞争 P1。WS-02 整体仍为 IN_PROGRESS。

## 最终验证矩阵与验收建议（2026-12-17）

**建议：READY_FOR_OWNER_ACCEPTANCE。** 基于下列实际证据，本次收尾未发现新的、具体可复现的 P0/P1；这一建议不代表未验证故障已经通过，也不等于负责人已经 ACCEPTED。下方各阶段的 BLOCKED 是当时的历史状态，保留原文。

| 范围 | 结果 | 实际证据及边界 |
| --- | --- | --- |
| 真实 PostgreSQL 同 Key 并发、重放、不同指纹冲突、不同 Key | PASS | 工单及售后分别进行真实数据库验证，核对业务及幂等记录数。 |
| 幂等记录与业务写入原子回滚、原 Key 再执行 | PASS | 工单和售后分别在插入后注入回调异常，独立读取双表结果；不等于提交期间断连验证。 |
| 唯一键等待与超时 | PASS | 真实 PostgreSQL 竞争时第二请求返回 IN_PROGRESS / UNKNOWN，创建回调未执行；首事务结束后原 Key 重放。 |
| HTTP / Agent 双向重放 | PARTIAL | 两类资源使用真实路由、Tool、Service 和数据库；认证依赖为替身，HTTP 使用进程内 ASGI，不代表真实网络或权限撤销验证。 |
| 提交成功后响应丢失 | PARTIAL | 真实数据库和 ASGI 测试仅丢弃已完整接收的响应，原 Key 重试仅一条业务及幂等记录；真实传输中断 NOT VERIFIED。 |
| COMMIT 期间连接中断、两种服务端结果与 UNKNOWN 恢复 | NOT VERIFIED | 未进行真实数据库断连和独立持久化核验；本地协议模拟器不是 PostgreSQL 证据。 |
| 授权撤销后重放 | NOT VERIFIED | 代码路径有认证及按租户 / 资源检查；真实账户或资源授权撤销、HTTP 和 Agent 行为未验证。 |
| SQLSTATE 23 在提交阶段拒绝 | NOT VERIFIED | 无数据库异常替身不能证明真实驱动的提交异常链与回滚分类。 |
| 取消及事务清理异常 | NOT VERIFIED | 有无数据库取消替身测试；未观察真实等待、提交或清理期间的驱动行为。 |
| 连接池资源归还 | PARTIAL | 实际测试路径分别 checkout/checkin 35/35、8/8，结束 checkedout 0；真实断连及取消路径未验证。 |
| 专属 Case 清理 | PASS | 历史记录中的三个专属 Case 均返回 `CLEANUP_COMPLETED`；移除容器前独立查询数据库、角色和活动连接均为零，并确认容器、网络、卷及凭据不存在；本轮未重新操作 Docker。 |

残余风险：COMMIT 断连、SQLSTATE 23 分类、真实响应丢失、授权撤销及取消清理均有潜在事务或安全影响，但当前没有可复现的本轮新 P0/P1 证据，状态保留 NOT VERIFIED，不能降格成已验证。池事件只证明上述已执行路径；既有共享连接池竞争 P1 仍独立开放。普通 `manual_handoff` 类别兼容 P1、系统范围 Task 取消 P2、跨请求幂等部署及相关后续风险继续按既有事项跟踪。

按负责人范围冻结要求停止扩展 `ws020504_fault_proxy.py`：实验代理尚未完成专属 Runtime 网络、真实上游身份和 Case 绑定，且本地模拟器不能证明服务端提交事实。保留原型及其测试作为历史材料，**不得将其用于真实 Case**，也不因停止扩展而把缺失证据标记为 PASS。

## 最小驱动协议观察（2026-12-17）

状态 **BLOCKED**。本阶段没有连接 PostgreSQL、操作 Docker、创建 Case 或运行迁移。没有修改业务实现和 f14。

- 本机现有版本：SQLAlchemy 2.0.49、asyncpg 0.31.0。新增 `test_ws020504_driver_observation.py`，用本地 PostgreSQL 协议模拟器分别驱动真实 asyncpg 事务和真实 SQLAlchemy AsyncEngine 事务适配器；两者观察到的事务消息为 Simple Query `Q: BEGIN;`、`Q: COMMIT;`。SQLAlchemy 方言初始化被跳过，并通过适配器内部方法触发事务开始，因此这不是完整应用或真实数据库路径的证明。
- 同一模拟器与现有仅回环 `CommitFaultProxy` 组合，测试直接 asyncpg 和 SQLAlchemy 两种路径的正常情况、转发前断连、模拟服务端 COMMIT 确认后抑制客户端响应：六项通过。模拟器记录到前一种场景无 COMMIT，后一种场景有 COMMIT；这些仅是模拟器证据，不证明 PostgreSQL 实际持久化。
- 测试命令：`backend/.venv/Scripts/python.exe -B -m pytest -p no:cacheprovider --basetemp=<独立系统临时目录> infra/test-safety/test_ws020504_fault_proxy.py infra/test-safety/test_ws020504_pg_protocol.py infra/test-safety/test_ws020504_commit_proxy.py infra/test-safety/test_ws020504_driver_observation.py infra/test-safety/test_ws020504_runtime_preflight.py -q`，**47 passed**。调试时 SQLAlchemy 适配器属性访问错误导致首次观察测试 1 failed / 1 passed，修正测试后重跑通过。
- Runtime 接入未完成：正式 Case-aware 工厂和预检固定目标 `postgres:5432`，现有实验代理只允许 `127.0.0.1` 模拟器，尚没有经过核验的专属网络路由、上游白名单和代理身份绑定。不能仅替换 DNS、改写工厂或放宽预检来证明安全，也不能将实验代理用作 Case 工具。应先制定并独立验证专属网络中代理监听别名与真实 PostgreSQL 容器 ID / 网络绑定方案，再运行第三 Case。若无法保证此绑定，应继续保留真实提交故障 NOT VERIFIED。
- 真实 PostgreSQL COMMIT 前/后断连、持久化事实与原 Key 恢复均未验证。此次未引入通用协议扩展，也未改变 WS-01 或幂等合同。

## 协议感知转发实验（2026-12-17）

状态：**BLOCKED，核心尚未完成，不得用于 Runtime 或真实数据库**。在 `ws020504_fault_proxy.py` 增加仅允许 `127.0.0.1` 上游的实验性 `CommitFaultProxy`，在帧边界解析并关联简单查询及部分 Parse/Bind/Execute、追踪 CommandComplete，支持 COMMIT 前断连及确认后屏蔽响应。真实 asyncpg 0.31.0 通过回环模拟器覆盖 Simple Query、具名 prepared statement 和 portal 的两个故障方向；确认后模式在模拟器发送 CommandComplete 但尚未发送 idle ReadyForQuery 时，客户端操作仍未完成、代理未记录成功事件。模拟器发出 idle 后客户端收到断连而非成功。上述 SERVER_COMMIT_CONFIRMED 仅指模拟器返回的协议消息，不能作为真实提交证据。

命令：`backend/.venv/Scripts/python.exe -B -m pytest -q -p no:cacheprovider infra/test-safety/test_ws020504_commit_proxy.py infra/test-safety/test_ws020504_driver_observation.py infra/test-safety/test_ws020504_pg_protocol.py infra/test-safety/test_ws020504_fault_proxy.py`，**23 passed**；未连接数据库。SQLAlchemy AsyncEngine 端到端未验证。

限制：尚未完成 SSLRequest 协商、完整 Bind 内容验证、statement/portal 的确认和错误状态生命周期、流水线及多个 Execute 的完整关联，也缺少覆盖错误响应、重复触发、超时和取消的协议代理集成测试。禁止根据目前实验状态判断生产安全性。没有完成 Case 身份与上游白名单设计，因此没有 Runtime 安全接线；现有固定工作目录、挂载校验、Case-aware Engine 和管理连接隔离保持原样。未创建 Run/Case，未启动 Docker/PostgreSQL，未连接数据库，未修改已验收业务及 f14。真实数据库提交和断连仍为 NOT VERIFIED。

## 第二阶段驱动观测（2026-12-17）

状态：**BLOCKED，第二阶段未完成**。本次使用本地回环协议模拟器和真实客户端，不连接 PostgreSQL。当前 `backend/.venv` 中 asyncpg 为 0.31.0、SQLAlchemy 为 2.0.49；后者 asyncpg 方言通过 asyncpg transaction 的 start/commit 方法提交。真实 asyncpg transaction 发出 Simple Query `BEGIN;`、`COMMIT;`；模拟器分别返回 CommandComplete 后跟 ReadyForQuery（事务中 T，提交后 I）。对 `prepare('COMMIT').fetch()`，实际观察到 Parse、Describe、Flush、Bind、Execute、Sync，Bind 引用 Parse 的具名 statement，Execute 引用 Bind 的 portal。服务端响应均为模拟器构造，不能证明真实 PostgreSQL 行为；该测试没有驱动完整 SQLAlchemy Engine，也没有验证所有准备语句变体。

新增 `infra/test-safety/test_ws020504_driver_observation.py`；与现有协议和代理测试一起运行 **19 passed**，均为无数据库回环模拟。初次扩展测试错误预期 Parse 后出现 Sync，实际为 Flush；已按真实观察修正并通过。

代理仍未将协议解析接入转发器；场景 A、B 均 **未完成**，未产生 COMMIT 故障注入证据。现有解析器的 statement/portal 生命周期、响应关联、异常与流水线仍不完整，尚未完成非目标 Case 拒绝和 Runtime 安全接线，不能用于第三 Case。固定工作目录、Case 身份、源码和 Case-aware Engine 原有预检没有修改。未创建 Run/Case、启动 Docker/PostgreSQL、连接数据库或更改已验收业务和迁移。真实数据库 COMMIT、断连和连接归还 **NOT VERIFIED**。

## PostgreSQL 协议故障代理原型（2026-12-17）

状态：**BLOCKED**。仅实现无数据库协议解析原型，尚未完成 COMMIT 代理或接入 Runtime，不得用于第三轮 Case 故障注入。

- Case 工厂 `connect_case` 固定连接 `postgres:5432`、`ssl=False`，并在连接后校验 Case 数据库与角色 OID；现有 Runtime Preflight 同样固定检查目标。将代理插入时必须核验专属网络、别名和真实上游，不能通过更改该目标或移除验证绕过正式检查。
- 在现有 `ws020504_fault_proxy.py` 增加分帧和实验性状态解析：支持 StartupMessage、普通 frontend/backend 帧、分包和粘包，以及受限的 Simple Query 和 Parse/Bind/Execute 关联；SSLRequest 等非明文 v3 启动拒绝。该原型不是完整 PostgreSQL 协议实现，也没有接入现有字节转发器。
- 尚未实现：Parse/Bind 错误、prepared statement / portal 生命周期、Sync 和流水线消息与 backend 响应的可靠关联；场景 A 截断及场景 B CommandComplete / ReadyForQuery 的缓冲与阻断；事件日志、双侧连接关闭证据；专属 Case 目标证明、代理与 Runtime 的安全接线和对应预检。因此不能声称已可靠识别线上 COMMIT 或能够证明服务端已提交。
- 测试：`backend/.venv/Scripts/python.exe -B -m pytest -p no:cacheprovider --basetemp=<独立系统临时目录> infra/test-safety/test_ws020504_fault_proxy.py infra/test-safety/test_ws020504_pg_protocol.py infra/test-safety/test_ws020504_runtime_preflight.py -q`：**37 passed**。首次不指定独立临时目录时 18 passed、19 errors，原因是系统 pytest 临时目录权限；更换临时目录后重跑通过。均为模拟协议或无数据库预检。
- 下一步先完成以上解析与证据边界、使用协议模拟器覆盖错误及并发，再设计并审查只允许专属网络的代理接线；所有前置验证通过并获得单独资源授权后，才能创建第三个新 Case。真实 PostgreSQL 专项验证仍为 NOT VERIFIED。

## 第三轮准备：传输故障工具（2026-12-17）

状态仍为 **BLOCKED**，等待单独授权新建第三轮 Case。本阶段没有创建 Run/Case、操作 Docker、执行迁移或连接数据库。

- 实际代码分析：`IdempotencyTransactionService` 在提交阶段发生连接类异常时保守报告 UNKNOWN，原 Key 再次执行时通过 PostgreSQL 唯一约束竞争并核验历史记录；SQLSTATE 23 的 NOT_COMMITTED 分支依赖真实驱动抛出的异常及异常链，尚无真实提交期证据。取消通过 `CancelledError` 和异常上下文处理，但真实等待、清理及连接池行为仍待验证。本轮没有发现经充分证据确认的新增生产缺陷，也没有修改业务实现。
- 授权链：HTTP 每次经过 `require_current_user`，读取账户当前状态；Agent Tool 使用调用上下文中的 `AuthorizationContext`；重放查询限定当前租户、资源 ID 和未删除状态。现有工单/售后资源权限以租户为边界，不应将软删除简单宣称为用户授权撤销。账户禁用、角色变化及 Agent 新请求重新认证仍需在真实 Case 验证，不能仅凭代码推断通过。
- 新增 [ws020504_fault_proxy.py](../../../infra/test-safety/ws020504_fault_proxy.py)：仅监听回环地址，由调用者提供目标，可延迟布防并在单方向指定字节数后断连，关闭时等待所持任务。6 项回环无数据库测试通过：`.\\backend\\.venv\\Scripts\\python.exe -B -m pytest -p no:cacheprovider infra/test-safety/test_ws020504_fault_proxy.py -q`。这只是字节传输工具：无法识别 PostgreSQL COMMIT、TLS 消息或证明服务端事务结果；尚未接入 Case Runtime，不能据此声称提交边界注入已具备或已验证。
- 无数据库定向回归：`backend/.venv/Scripts/python.exe -B -m pytest -p no:cacheprovider tests/test_idempotency_transaction_service.py -q`（在 backend 目录，APP_ENV=test、PYTHONDONTWRITEBYTECODE=1）30 passed；使用 Session 和 Repository 替身，不是 PostgreSQL 验证。未重复 305 项全量回归。

### 第三轮专属 Case 补测清单

1. 取得新授权后，用 `python -B infra/test-safety/lifecycle.py prepare --context desktop-linux --service postgres --authorize-local-postgres` 创建新 Run；按 WS-01 已验收入口 provision 新 Case、核验 OID、只读挂载与 Runtime Preflight，再由专属 Owner 将现有迁移链执行至 f14。不得复用 `fault02`。
2. 准备可判定 COMMIT 发送/响应阶段的同步机制：若无法在不绕过 Case-aware 身份校验的前提下安全定位断点，记录 NOT VERIFIED；分别在服务端已提交和未提交的情况下独立查询真实业务、幂等记录并以原 Key 竞争恢复，记录创建调用次数和池事件。不能依据代理字节数推断服务端结果。
3. HTTP 与 Agent 各在首次创建后通过真实认证路径撤销账户或适用的资源权限，以同 Key 重放；核对无快照泄露、创建次数不增加和数据库记录数。明确区分账户禁用、跨租户、资源删除及是否存在资源级 ACL。
4. 使用专属 Case 中真实可延迟约束或现有约束，证明 SQLSTATE 23 **发生于提交阶段**而非 flush；不得修改 f14 或创建未经授权的永久对象；记录原异常链、双表回滚和原 Key 再获执行权。不能可靠构造则 NOT VERIFIED。
5. 在真实唯一键等待、业务执行、提交阶段分别取消，必要时有限注入清理异常；分别核验 CancelledError、创建次数、双表状态和 checkout/checkin。不可安全定位的阶段记 NOT VERIFIED。
6. 通过实际 TCP 传输在数据库提交后、HTTP 响应完整送达客户端之前断连，原 Key 重试并核对双表。尚需将代理与受控 HTTP 服务及 Case 身份联接；无法证明时保留 NOT VERIFIED。
7. 无论结果如何，通过正式 `lifecycle ... case ... cleanup` 获得 CLEANUP_COMPLETED，独立确认数据库、角色和活动连接为零，再精确清除本 Run 容器、网络、卷及凭据；不得全局清理。

## 第二轮专属故障补测（2026-12-17）

结论：**BLOCKED**。本轮仅补齐售后插入后回滚及一项响应丢失近似验证；其余故障尚无真实证据，不能提交负责人验收。未修改已验收业务代码，也未创建 Commit。

- 前置：分支 `feature/v2-governance-foundation`、HEAD `7a2b37d53e52e666df55c28069cf5cbcfcce8e4f`，暂存区空；执行前 21 个已跟踪修改、96 个未跟踪文件。检查上轮 CLEANUP_COMPLETED 记录，未复用旧 Case。Context `desktop-linux`，Engine `48b806ba-e30d-48a2-be42-ae75c0bb41ec`；`python -B infra/test-safety/lifecycle.py check-state-root` 返回 STATE_ROOT_VERIFIED。f14 SHA-256 `78e38d67ec0c53a6d588c3dc4c172f92dee818891e3718cfc145e80b5f027223`，parent e13。
- 专属 Run `ws01st40dd8f5351fe5eb7907409f0`、Case `fault02`，容器 `95b059a4b374d74a6b5934ab3e190d3eb9a2332df9e3b0ff0f6b1f8cff2563be`，数据库 `ws01_db_206e6951e099087b7f557bc53f3b9a5330980ffe`、Owner `ws01_owner_206e6951e099087b7f557bc53f3b9a5330980ffe`、Runtime `ws01_rt_206e6951e099087b7f557bc53f3b9a5330980ffe`，OID 依次 `16402/16400/16401`。通过 lifecycle `prepare`、`create-only`、`start` 和 `case ... provision` 创建；Runtime 预检与实际 connect_case 验证通过，工作目录 `/opt/case`，两模块路径均在 `/opt/case/app/db/`，session SHA-256 `c333708e2c326d8dccef173d005bb1926239165afcab40f08a6421a2827624ed`，case 模块 SHA-256 `a576000c890a766da48515ee80e60ec0fb2b030c1881b200562d76dcca06a5b2`。Owner 运行现有离线生成迁移 SQL 至 f14；Runtime 无 schema CREATE。
- PASS：售后创建回调调用真实 Service，插入后主动抛出异常。独立查询售后业务记录与幂等记录均为 0；同 Key 重试成功创建。此前故障回调调用次数 1；真实数据库，故障通过回调抛出，并非网络故障。
- 部分验证：真实数据库及 ASGI 路由上，首次提交返回 201 后客户端忽略已完整接收的响应，再用原 Key 请求返回 200，业务与幂等记录均为 1。**NOT VERIFIED**：真正响应发送途中丢包或客户端断开；该近似场景不能认定为网络丢失通过。认证依赖使用替身。
- NOT VERIFIED：提交期间真实断连下服务端已提交与未提交两种结果及原 Key UNKNOWN 恢复；资源授权撤销后重放；SQLSTATE 23 提交时拒绝；事务等待取消及清理异常。这些项目本轮未执行，不能据已有替身或上轮锁等待推断通过。
- 连接池：本轮所执行路径 checkout/checkin `8/8`、结束 checkedout 0；未验证取消或网络断连路径的归还。
- 实际命令：`python -B infra/test-safety/lifecycle.py prepare --context desktop-linux --service postgres --authorize-local-postgres`，随后 `create-only`、`start --authorize-start`，以及正式 `lifecycle.main()` 的 `case ... provision` / `case ... cleanup`；Owner 使用 `.venv` 的 `python -B -m alembic upgrade f14_idempotency_records --sql` 生成 SQL，在已核验的专属容器内通过专属 Owner 执行。Runtime 由 `build_runtime_args`、只读挂载及 `ws020504_runtime_preflight.py` 启动 [ws020504_fault_matrix.py](../../../infra/test-safety/ws020504_fault_matrix.py)，测试脚本 SHA-256 `a64274910bdac0a3be5a2f2db354114170112763838993067a57db530dd6776e`。首次离线生成因缺少 JWT 配置失败，未写入数据库；仅为进程提供临时测试配置后重试成功。
- 清理：正式 Case 返回 `CLEANUP_COMPLETED`；独立数据库、角色及活动连接查询为 `0|0|0`，专属凭据目录不存在。精确移除容器、网络 `1c5007c580c4e058a9c2462cd043da196c67d015a39bf761832afbfbbfe1f37f`、卷 `ws01st40dd8f5351fe5eb7907409f0_test_postgres_data` 和 Bootstrap；逐一 inspect 确认不存在。未清理其他 Run。
- Git 结束：21 个已跟踪修改、97 个未跟踪文件，暂存区空；新增未跟踪故障测试脚本一项，保留原有工作区。`git diff --check` 通过，仅有已有行尾警告。

## 专属 Case 执行与清理（2026-12-17）

### 新专属 Case 验证记录（2026-12-17）

本次结论：**BLOCKED**。已取得部分真实 PostgreSQL 证据，但故障矩阵尚未全部执行，不能进入负责人验收。下方旧 Case 记录保留为历史，不代表本次结果。

- 环境：`desktop-linux`，Engine `48b806ba-e30d-48a2-be42-ae75c0bb41ec`；正式生命周期新建 Run `ws01st9f06b75e5a71c59ffea8fdb3`、Case `idempotency04`；Compose Project 为该 Run。容器 `f33e154db02cd38a9b1e933176067a034cca4e498efbbd23250161ba68d4be5e`。数据库 `ws01_db_2258f2e36d12083d9d20328fe5d3391998afadc4`（OID 16402），Owner `ws01_owner_2258f2e36d12083d9d20328fe5d3391998afadc4`（OID 16400），Runtime `ws01_rt_2258f2e36d12083d9d20328fe5d3391998afadc4`（OID 16401）。
- PASS：Runtime 预检测试 19 项通过。真实辅助容器验证工作目录 `/opt/case`、Case-aware 模块 `/opt/case/app/db/session.py` 与 `/opt/case/app/db/ws01_case.py`、Case 身份及 Runtime OID；对应 SHA-256 分别为 `c333708e2c326d8dccef173d005bb1926239165afcab40f08a6421a2827624ed`、`a576000c890a766da48515ee80e60ec0fb2b030c1881b200562d76dcca06a5b2`。首次预检因受控环境缺少应用配置而拒绝，未连接数据库；补齐仅供该 Case 的临时配置后通过。源码以只读方式挂载，没有启用普通 DATABASE_URL 回退。
- PASS：核对 f14 的 parent 为 e13；通过专属 Owner 执行现有 Alembic 链至 `f14_idempotency_records`，Runtime 独立读取 revision、唯一约束 `uq_idempotency_scope`、主键索引和 JSONB `result_json`，确认 Runtime 无 `app` schema CREATE 权限。
- PASS：真实 PostgreSQL 上对工单和售后分别执行两个相同 Key 并发请求，各仅得到一条业务记录及一条幂等记录，重复请求重放；同 Key 不同指纹返回冲突；两个不同 Key 并发后各业务与幂等记录总数均为三。执行时间分别约 57 和 78 ms。
- PASS：工单业务插入后故障使业务记录和幂等记录同时回滚，创建回调仅调用一次；随后使用原 Key 可重新取得执行权。真实唯一键锁竞争中，第二个请求在 250 ms 等待期限后返回 `IDEMPOTENCY_IN_PROGRESS` / `UNKNOWN`，未调用其创建回调；首事务释放后原 Key 可重放。
- PASS（边界）：工单、售后均执行 HTTP→Agent Tool 和 Agent Tool→HTTP 双向重放，HTTP 首次 201、重放 200；使用真实路由、Tool、Service 和 PostgreSQL，认证依赖为进程内替身，HTTP 为 ASGI transport，未验证真实外部网络。未单独执行权限撤销或资源删除后的重放拒绝测试。
- PASS（本次已执行路径）：池参数 size 5、overflow 10、timeout 30 秒、pre-ping 开启；SQLAlchemy 池事件 checkout/checkin 35/35，结束 checkedout 0，connect/close 2/2。该证据不覆盖尚未执行的取消、真实网络故障和高并发容量边界。
- NOT VERIFIED：真实提交期间网络断连及服务端持久化事实核对、UNKNOWN 后原 Key 恢复、SQLSTATE 23 在提交阶段的明确拒绝、取消及事务清理异常、服务端成功提交但真实 HTTP 响应丢失、租户或资源授权撤销后的重放、售后插入后回滚。不能将锁超时 UNKNOWN 或 ASGI 交叉重放等同于上述项目通过。
- PASS：正式 Case Cleanup 返回 `CLEANUP_COMPLETED`；移除服务器之前独立查询数据库、Owner/Runtime 角色、该数据库活动连接数量为 `0|0|0`。核验无未完成辅助容器及 Case 凭据后，按专属身份精确移除容器、网络 `8e7957ad56ee6930260db63f87f25e2a3e932dac9121167d563cd278c893348e`、卷 `ws01st9f06b75e5a71c59ffea8fdb3_test_postgres_data` 和 Bootstrap 凭据；再次按精确 ID 查询均不存在。生命周期审计状态保留。
- 证据程序：`infra/test-safety/ws020504_case_probe.py`、`infra/test-safety/ws020504_pg_matrix.py`。未修改已验收业务实现，未创建 Commit。

状态：BLOCKED。负责人随后已明确批准本轮专属 Case 迁移至 f14，故下方 2026-12-16 的授权阻断记录仅保留为历史。实际执行信息：

- PASS：重新确认 `f14_idempotency_records` 的 parent 为 `e13_create_auth_account`。Docker Context `desktop-linux`，Engine ID `48b806ba-e30d-48a2-be42-ae75c0bb41ec`。正式生命周期准备 Run `ws01st3113a4b579ae2fefa4a0c8ca`；首次 create-only 因专属 Bootstrap 尚未建立而返回 `MOUNT_CONFIG_INVALID`，未创建 Docker 资源。随后按照既有 WS-01 流程仅为该 Run 建立 Bootstrap、验证 ACL，重试后 Run 达到 RUN_READY。
- PASS：正式生命周期创建并验证 Case `ws020504`，专属容器 `ce4f395375a7fd61cd1647e851be188d1f1c9e85c391f2525de9fef4c6743582`；Database OID 16402、Owner OID 16400、Runtime OID 16401。正式 Case verify 返回 VERIFIED 和 Runtime read_write；验证时 Runtime 无 schema CREATE。迁移前在专属数据库连接内再次检查数据库 / 角色 OID、数据库注释和权限，以 `SET ROLE` 专属 Owner 执行 Alembic 离线生成的现有迁移链，最终查询 revision 为 `f14_idempotency_records`。未使用普通 DATABASE_URL 进行迁移连接。
- FAIL / P1 测试隔离：首次应用 Runtime 辅助容器未成功加载已验收的 Case-aware 应用，实际尝试连接辅助容器自己的 `::1` / `127.0.0.1:5432`，连接被拒绝；未连接目标数据库。运行镜像工作目录为 `/app`，本次源码挂载在 `/opt/case/app`；工作目录中的镜像旧应用优先于 PYTHONPATH 是可能原因，尚未通过重新运行确认。该意外回退违反本轮隔离合同，发现后停止了业务测试，不能把它记为数据库测试通过。后续需要固定工作目录及源码来源，并在允许任何连接前断言模块路径、CaseIdentity 与 Case-aware engine；在新专属 Case 重做验证。
- NOT VERIFIED：真实幂等表 / 唯一约束的独立 SQL 核验；Runtime 在 f14 后的实际权限；同 Key / 不同 Key 并发、回滚、响应丢失、提交断连及 UNKNOWN、SQLSTATE 23、锁等待、取消、连接池归还、HTTP / Agent 双向重放。未执行这些业务故障矩阵；不得将无数据库替身证据记为真实 PostgreSQL 通过。
- PASS：正式 Case Cleanup 返回 `CLEANUP_COMPLETED`。移除容器前独立 SQL 查询确认专属数据库、Owner / Runtime Role 和活动连接计数为 `0|0|0`；验证专属 Case 凭据目录已不存在及无未解决辅助容器后，使用既有精确资源清理函数移除已核验的专属容器、网络 `e1e68981ba97a755b71503d22a753b09d938ae2796a5274d9611d36771d255cb` 和卷 `ws01st3113a4b579ae2fefa4a0c8ca_test_postgres_data`。Bootstrap 文件和目录精确删除；随后按本 Run 的 Compose / WS-01 标签独立检查未发现容器、辅助容器、网络或卷，专属 Bootstrap 目录不存在。保留生命周期状态清单作为审计记录。
- Git：分支 `feature/v2-governance-foundation`，HEAD `7a2b37d53e52e666df55c28069cf5cbcfcce8e4f`，暂存区为空；21 个已跟踪修改、90 个未跟踪文件。没有修改已验收的 WS02-05-03 业务代码、创建 Commit 或推送。

状态：BLOCKED，等待迁移终点确认。记录日期：2026-12-16。

## 前置核验

- 读取了 [测试设计](WS02-05-04-TEST-DESIGN.md)。本轮执行指令限定 Owner 迁移目标为 `e13_create_auth_account`，而测试设计要求 `f14_idempotency_records`；实际迁移文件确认 f14 以 e13 为 parent，并创建测试所需 `idempotency_records` 表。已向负责人请求明确本轮是否可迁移至 f14；未获得答复前没有进行依赖该答复的数据库操作。
- 分支 `feature/v2-governance-foundation`，HEAD `7a2b37d53e52e666df55c28069cf5cbcfcce8e4f`；开始时暂存区为空、21 个已跟踪修改、89 个未跟踪文件。实际待测实现存在未提交修改，不将 HEAD 描述为该实现的提交。
- Docker Context 为 `desktop-linux`，Engine ID 为 `48b806ba-e30d-48a2-be42-ae75c0bb41ec`。只读 Compose 项目清单中存在其他项目，未操作。正式生命周期 `check-state-root` 在项目虚拟环境中因缺少 `pywintypes` 失败；使用本机现有系统 Python 重试返回 `STATE_ROOT_VERIFIED`，未安装依赖。
- SHA-256：f14 迁移 `78E38D67EC0C53A6D588C3DC4C172F92DEE818891E3718CFC145E80B5F027223`；幂等事务服务 `7D2D1DD46FD4DF082A149C4FEF7926DFE6A7CAC4B53EAE620A4F545A3C9AB8C4`；共享创建服务 `03BE760C4FF2773E5475E9CE53DA483A5CECD0BFF0D8DBC9870700284612FDA4`；键与指纹合同 `9052D57F118830071B3C1761C3D9FBD47963E6B4FB24A2068D1762F1E6AFAC02`；Domain Command `AA4C4E096E3CC81C70A3CDDEDF3F2BF37514B0BCE19529FA06438B8C3DB6EA5E`；Tool 事务适配器 `3541EB65D5D5C7A8C899B732519AAC594F4A3914A8E522B156DCF5F37C4B5810`。

## 尚未执行

- NOT VERIFIED：本轮 Run / Case、Compose Project、Container ID、Database / Owner / Runtime Role OID。尚未创建专属 Run、Case、容器、网络、卷或凭据，也未连接数据库或执行迁移。
- NOT VERIFIED：真实 PostgreSQL 唯一键竞争、同键 / 异键业务效果、回滚与恢复、响应丢失、提交中断与 UNKNOWN、SQLSTATE 23、锁等待、取消、连接池归还及 HTTP / Agent 双向重放。此前无数据库替身结果不作为本轮真实数据库证据。
- 本轮尚无专属资源可清理；不能据此声称已完成正式 Case Cleanup 或独立残留核验。收到迁移终点答复后重新核验身份，按授权和设计执行，并在任何执行失败时安全清理本轮已创建的专属资源。
