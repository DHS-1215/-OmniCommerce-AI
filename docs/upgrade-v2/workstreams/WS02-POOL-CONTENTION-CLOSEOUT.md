# WS-02 共享连接池竞争收尾记录

## 总控最终裁定

WS02-04-04-01 的双池技术成果自本轮正式 **ACCEPTED**，代码层共享连接池竞争 **CLOSED**。真实 PostgreSQL 记录覆盖业务池 10/10 满载下四类审计、独立事务、异常及取消归还和正式 Cleanup。详见本文专属 PostgreSQL 最终执行记录。

生产全局连接预算独立登记为 **OPEN / NOT VERIFIED**。责任移交 WS-08，接收状态 **HANDOFF_PENDING**。范围包括 Worker、副本、HPA、滚动发布重叠、PostgreSQL 上限、两池和其他连接消费者以及连接等待、超时与池耗尽监控。该风险由生产验收跟踪，WS-02 技术关账按本轮裁定执行。

普通转人工修复登记为 **TRANSFERRED_TO_WS05 / PENDING_WS05_ACCEPTANCE**。普通路径映射为 `other`，投诉和高风险路径使用 `complaint`，转接原因保留，两项既有定向测试证据随 WS-05 验收。

负责人已正式批准 **WS-02 = ACCEPTED**，认可交付 Commit `b578efc893204c502d1547b14c3ac797cb7fe914` 及最终交接包。生产容量风险仍为 OPEN / NOT VERIFIED，由 WS-08 跟踪且接收回执保持 HANDOFF_PENDING；转人工修复仍待 WS-05 验收。其他交接按既定责任矩阵继续，不阻止 WS-02 关账。下列先前 OPEN、待裁定或 IN_PROGRESS 描述按历史证据保留。


## WS-02 FINAL CLOSEOUT REPORT

行政归档已整理，专属 Case 技术证据见下方真实执行记录。业务与审计池分别绑定各自 Engine，专属 Case 验证覆盖业务池 10/10 满载下四类审计、事务隔离、异常与取消归还及 Cleanup。生产容量核算列入 WS-08 后续责任，状态 HANDOFF_PENDING。生产数据和容量结果维持 NOT VERIFIED，P1 保持 OPEN，等待负责人签核或明确接受残余风险。转人工映射修复及 2 项定向测试归档在本节，WS-05 正式验收为 HANDOFF_PENDING。

交付标识、混合归属及按路径区分的源码、迁移、测试和文档见 [正式交付清单](WS02-FINAL-DELIVERY-MANIFEST.md)。验收记录与后续责任见 [WS-02 状态表](WS-02-SECURITY-DATABASE.md)、[WS02-05-05 交接表](WS02-05-05-WRITE-ENTRY-ASSESSMENT.md)和 [WS-08 容量责任](WS-08-DEPLOYMENT.md)。

最终收尾核验：WS-02 仍为 **IN_PROGRESS**。专属 PostgreSQL 双池技术验收与 Cleanup 已完成，生产连接预算 **NOT VERIFIED**，共享连接池竞争 P1 保持 **OPEN**。普通转人工类别 P1 已修复并通过定向回归，归属 WS-05，待负责人确认。

普通转人工原先向 `CustomerServiceTicketCreateRequest` 传入 `manual_handoff`，触发 `ValidationError`，节点返回 `HANDOFF_TOOL_NODE_FAILED`。校验发生在 Ticket Tool 和 Domain Command 构造之前。HTTP 是并行入口，复用工单 Schema、创建服务及 Repository，链路中没有类别转换。WS-05 客服 Agent 的节点现将普通转人工映射到已有类别 `other`，投诉及高风险仍为 `complaint`，保留转接原因。定向回归先复现普通路径失败，修复后普通转人工及投诉 **2 passed**。测试穿过真实节点、Schema、Tool、Domain Command 和工单创建服务，在 Repository 边界断言类别，数据库及审计持久化使用替身。

本轮复核了部署指南、Compose、镜像启动配置、WS-08 和现有预算记录。未取得生产数据，沿用下表的 NOT VERIFIED 分类和计算口径。原业务池挤占审计池的技术问题已由真实双池验收覆盖。生产容量仍是独立运维风险。若无法取得生产配置，建议负责人明确接受容量风险，并指定 WS-08 在上线前签核稳态与滚动发布峰值、数据库可用额度及其他连接需求。

**集中决策**：验收 WS-05 的转人工修复和 WS-02 的双池技术成果。确认生产容量证据或接受该残余风险。确认 WS02-04-04-01 的正式验收状态，以及 WS02-05-05 的责任归属。确认后再关闭开放 P1，并按整体 DoD 决定 WS-02 是否 ACCEPTED。既有 P2 继续登记。

## 上轮预算核验与审查记录

生产预算明细及独立审查依据如下。当前状态和本轮转人工修复见前面的 FINAL CLOSEOUT REPORT。

| 预算项 | 可追溯证据 | 生产结论 |
| --- | --- | --- |
| 最大副本数、HPA 或其他扩缩上限 | `docker-compose.yml` 为单机配置示例，`WS-08-DEPLOYMENT.md` 未记录生产验收，仓库未找到已部署的扩缩清单 | NOT VERIFIED |
| 每副本 Worker 数 | `backend/Dockerfile` 的启动命令未固定生产 Worker 数，`docs/deployment_guide.md` 是 Compose 操作指南 | NOT VERIFIED |
| 滚动发布重叠副本及 maxSurge | WS-08 将发布策略列为待定，无现行部署证据 | NOT VERIFIED |
| 两池及 overflow | `backend/app/core/config.py` 默认业务 10、审计 5、overflow 均为 0。专属 Case 实测相同，合计 15/Worker | 生产实际覆盖值 NOT VERIFIED |
| PostgreSQL 版本、max_connections、superuser_reserved_connections、reserved_connections（如版本支持） | 既有专属实例实测 max_connections=100，未取得生产实例配置 | NOT VERIFIED |
| 其他服务连接峰值、运维、迁移和恢复预留 | 仓库无生产连接登记或可核验的预留数据 | NOT VERIFIED |

若生产保持默认池参数，稳态应用上限为 `最大副本数 × 每副本 Worker 数 × 15`，发布峰值为 `发布期间最大共存副本数 × 每副本 Worker 数 × 15`。如新旧版本的 Worker 或池配置不同，应分别计算并求和。取稳态与发布峰值较大值，再加其他服务峰值和运维预留，与 `max_connections − superuser_reserved_connections − reserved_connections（适用时）` 的普通角色额度比较。缺少输入，生产总需求与容量余量均无法计算。

独立只读审查复核了真实双池证据及审计异常合同。旧共享池的循环等待在专属配置的已测负载下已消除。审计服务继续使用独立审计事务，失败回滚并通过带异常链的 `AgentAuditError` 传播。此次真实运行验证了两个池的 SQL 异常、取消及连接归还，关键审计错误传播另有既有代码与无数据库测试证据。既有联合回归 **351 passed**，本轮未重跑。ModelCallLog 与关键 Agent 审计共享审计池，持续饱和时的影响及生产吞吐仍未核实。

系统范围 Task 取消和回答措辞 P2 继续登记。普通转人工 P1 的复现及修复证据见本轮报告。

## 专属 PostgreSQL 最终执行（2026-12-18）

**READY_FOR_OWNER_ACCEPTANCE（专属 PostgreSQL 验收）**。共享连接池竞争 P1 保持 OPEN，生产全局连接预算 **NOT VERIFIED**。以下记录取代此前针对同一现场的 BLOCKED 状态。

- 正式入口 `lifecycle.py recover-postgres` 在既有 Run 锁内验证封存的配置、身份、挂载、专属网络和卷，核对停止状态、Case 回执和凭据绑定，再在 Run 清单原子写入恢复意图。20 项无数据库定向测试通过，涵盖身份漂移、异常退出、OOM 及意图写入、启动提交和身份复核时的中断续作。普通 gate 未改动。
- Run `ws01st55fef417e19b6bd873fa7337` / Case `dualpool`。原容器 `d9aac7d702c41f8dc18e092bd6d8a52f2bfcbc816d981bd8cdcbc35c41dca62e` 从退出码 0 的停止态恢复，原 StartedAt `2026-12-17T14:08:24.69048772Z`，新 StartedAt `2026-12-18T13:52:56.427157903Z`。健康检查通过，Case 返回 VERIFIED。数据库 `ws01_db_467e56f54af6401ecdf977113ef7d93b22871bdc`，集群 `7720274602369409058:16384`，Database / Owner / Runtime OID `16402/16400/16401`，Runtime `ws01_rt_467e56f54af6401ecdf977113ef7d93b22871bdc`。
- 真实双池 Runtime Preflight 通过。两个 Engine 和 Pool 地址分别为业务 `128274812330432/128274812330576`、审计 `128274811721664/128274811721744`。两个实际连接均返回同一数据库及 Runtime，`has_schema_privilege('app','CREATE')=false`，`app.alembic_version` 均返回 `f14_idempotency_records`。首次误用仅供 Provisioner 的本地镜像，preflight 在导入阶段拒绝。改用已存在的应用 Runtime 镜像 `sha256:ba9ab90ad4ca4a463cf0f92cc8ff882fe50eb7c0409b209987654a8ee0e90369` 后通过。
- 业务池 10/10 checkout 时，真实 Task、Step、Tool 和 ModelCallLog 服务写入并由另一个审计 Session 读回。记录 ID 依次为 `937fb466-512c-44e7-90c5-17ac0c7af286`、`7652ea65-fef0-446c-93a3-18158a93ed0d`、`19442426-516e-47f9-ad62-f9959e5f89e6`、`d9c38b1c-8262-4950-ab65-0de71791c867`。业务写入在业务 Session 内可读，在审计 Session 内不可见。审计记录在业务回滚前后均可读，业务行回滚后为零。
- 两池分别收到 PostgreSQL SQLSTATE `22012`，并分别在独立会话确认 `pg_stat_activity.wait_event='PgSleep'` 后取消查询。业务池 checkout/checkin `16/16`，审计池 `12/12`，两池 checked-out 均为 0。真实执行程序为 `infra/test-safety/ws02_dual_pool_probe.py`。未重跑 351 项历史回归。
- 正式 Case Cleanup 返回 `CLEANUP_COMPLETED`。拆除前独立 SQL 确认数据库、Owner/Runtime 角色和相关活动连接计数为 `0|0|0`。精确移除原容器、网络 `5137ce09f91db9f49ea3a0f1df8e5bf7162a2687efea2e1284aaf4797d24634d` 和卷 `ws01st55fef417e19b6bd873fa7337_test_postgres_data`。复核无 Run Docker 资源、Bootstrap、Case 凭据及未结辅助意图。保留正式恢复与清理回执。
- 专属实例 `max_connections=100`，本轮应用单进程业务上限 10、审计上限 5，overflow 均为 0。生产副本数、Worker 数、数据库连接上限、其他负载与发布预留未取得可靠配置，**NOT VERIFIED**。本轮证明业务池满载下指定审计流程可以推进，未覆盖审计池持续饱和时的优先级或生产吞吐。

## 正式恢复入口防护开发（2026-12-18）

状态 **BLOCKED**：本轮新增 `infra/test-safety/postgres_run_recovery.py` 的独立停止状态校验和意图续作判定，以及 `test_postgres_run_recovery_guard.py`；无数据库替身测试 **15 passed**。停止态校验已在 Run 锁内对当前容器执行只读元数据试验，配置核验通过；普通 `gate.py` 未放宽。

该模块明确不是可执行恢复入口：尚未实现正式生命周期接线、受保护持久意图写入和崩溃重入、健康与 Case 身份校验的完整闭环，也未通过端到端模拟保护测试。不得使用它启动容器或将纯函数测试作为恢复完成证据。实际 Run/Case、容器、网络、卷及凭据保留；真实双池测试、f14 复核及 Cleanup 仍未完成。P1 继续 OPEN。

## 已退出 PostgreSQL 正式恢复评估（2026-12-18）

状态：**BLOCKED，P1 OPEN，Case Cleanup 尚未完成**。负责人已授权为唯一 Run `ws01st55fef417e19b6bd873fa7337` / Case `dualpool` 修复正式恢复缺口；不需再次申请该授权。本次没有启动容器或修改生命周期代码。

在正式 Run 锁和固定状态根下进行了只读校验：Docker Engine 身份、固定 Compose 配置合同、容器完整 ID、运行配置和已登记挂载、Bootstrap 文件身份、Case READY 回执及三个 OID、Case 凭据绑定均匹配。网络和卷仍存在；容器仍为 exited，退出码 0、未 OOM。未连接数据库，恢复后数据库身份和 f14 revision 均仍需重新核验。

现有 `start_run` 不接受 RUN_READY 的已退出容器，普通快照只接受 created/running；Case recover 是辅助操作恢复且先要求数据库运行。恢复设计需额外实现独立的 stopped 容器和网络成员校验、与现有 Run 锁协调的持久启动意图以及中断后状态协调；本次尚未完成和测试该补丁，故不得绕过现有门禁启动。Case 数据库、角色、容器、网络、卷和凭据尚未清理；不得新建第二个 Case 替代现场。

## 双池专属 Case 中断现场（2026-12-18）

状态：**BLOCKED；P1 OPEN；清理未完成**。已按授权创建唯一 Run `ws01st55fef417e19b6bd873fa7337`、Case `dualpool`；正式 provision 返回 CASE_READY，verify 返回 VERIFIED，数据库 / Owner / Runtime OID 为 `16402/16400/16401`。经已核验的专属容器以内存方式生成并执行现有迁移至 f14；双池真实业务矩阵尚未运行，未完成正式 Case Cleanup，不能报告资源已清除。

续作时 Docker Desktop 未运行，启动后 Context 为 `desktop-linux`、Engine ID 仍为 `48b806ba-e30d-48a2-be42-ae75c0bb41ec`，状态根核验通过。专属容器 `d9aac7d702c41f8dc18e092bd6d8a52f2bfcbc816d981bd8cdcbc35c41dca62e` 为 `exited`、退出码 0、结束时间 `2026-12-17T14:11:17.97537434Z`；清单仍记 `RUN_READY`。正式 `Docker.snapshot()` 返回 `CONTAINER_STATE_INVALID`，因此停止数据库操作、重启和清理，未绕过核验。网络 `5137ce09f91db9f49ea3a0f1df8e5bf7162a2687efea2e1284aaf4797d24634d`，卷 `ws01st55fef417e19b6bd873fa7337_test_postgres_data`；Case 凭据和 Bootstrap 清理均未执行。网络、卷和凭据是否仍存在需恢复核验，不能假定已删除。

本轮新增 `infra/test-safety/ws02_dual_pool_probe.py` 并扩展 `backend/tests/test_audit_pool_postgres.py`；二者尚未在该 Case 上执行。必须先通过正式恢复路径或由负责人处置停止的 Run，再复核资源、Case 身份和 f14，执行测试及正式 Cleanup。生产连接预算、审计池竞争及连接归还仍 NOT VERIFIED；不得新建第二个 Run/Case 替代当前现场。

## 最终 Case 执行前核验（2026-12-17）

状态：**BLOCKED，P1 仍 OPEN**。负责人已授权一个新的专属 Run/Case；本次未创建 Run 或 Case，也未执行数据库矩阵或清理。Docker context `desktop-linux`、Engine ID `48b806ba-e30d-48a2-be42-ae75c0bb41ec` 与指定值一致；正式状态根 `STATE_ROOT_VERIFIED`。HEAD `7a2b37d53e52e666df55c28069cf5cbcfcce8e4f`，暂存区为空；工作区开始时 27 个已跟踪修改（含双池测试整改）和 106 个未跟踪文件。

源码 SHA-256：`app/db/session.py` `602b9797cb1a126d3d64c4aec3007a1059bc8a7e90e756f031198b3dfae35c56`；`app/db/ws01_case.py` `a576000c890a766da48515ee80e60ec0fb2b030c1881b200562d76dcca06a5b2`；`ws020504_runtime_preflight.py` `e9e768f5586a4dbd50a8516136005b80ff98a2cc038ab0432230d87e70f6f7de`。静态核对两个 Engine 共用 Case-aware creator，实际连接身份 NOT VERIFIED。

现成 PostgreSQL 测试尚未覆盖 Step、Tool、未提交业务事务及真实取消矩阵；本次未完成完整测试程序和 Bootstrap / 专属资源精确清理的可执行链核验，故未启动本轮唯一 Run。生产副本、Worker、数据库连接预算及发布预留无可靠证据，均 NOT VERIFIED。无 Case Cleanup 回执，因为没有创建 Case。以上是本次执行未完成的缺口，不代表授权缺失或测试失败。

## PostgreSQL 验收前双池前置核验（2026-12-17）

状态：PENDING_REVIEW；共享池竞争 P1 仍 OPEN。独立审查结论为 READY_FOR_POSTGRES_CASE，本次只完成其后要求的测试和 Runtime Preflight 补充，等待负责人另行授权新的专属 Case。

- `test_ws01_session_factory.py` 的普通模式和 Case 模式断言已更新，覆盖两个 Engine / Pool 不同、Factory 绑定、ModelCallLog 使用审计 Factory，以及两个 Case Engine 的 creator 均调用同一个 CaseIdentity。原有 Runtime Role、OID 和无普通连接回退的负向测试保留。
- `ws020504_runtime_preflight.py` 在运行目标程序之前核验业务与审计 Engine、各自 Factory、不同底层池、无普通 URL、相同 Case creator；对两个 creator 分别用无网络替身捕获目标，要求与 Case 记录中的数据库及 Runtime Role 一致。新增缺失审计 Engine、池复用、错误 Factory、错误 creator、普通 URL 和第二次捕获 Owner Role 等拒绝测试。此为进程内预检，不替代真实数据库身份核验。
- 无数据库执行：Session Factory、审计池与 Agent 日志定向测试 **37 passed**；Runtime Preflight **25 passed**。没有重新运行此前 351 项联合回归。编译检查与 `git diff --check` 结果见本轮交付；无网络／数据库／Docker。
- NOT VERIFIED：真实 PostgreSQL 下两个池的身份与 Runtime Role、业务池满时审计进度、审计池耗尽与 ModelCallLog 竞争、取消后的连接归还、多 Worker / 发布重叠总连接预算及正式资源清理。生产连接预算未确认，不能关闭 P1 或将 WS-02 标为 ACCEPTED。

## 池隔离实现与无数据库验证（2026-12-17）

状态：IN_PROGRESS，待独立代码审查及专属 PostgreSQL 验证；P1 仍 OPEN，WS-02 仍 IN_PROGRESS。负责人已批准业务池与审计池隔离及每 Worker 预算方案。

- 实现：`app/db/session.py` 使用相同 CaseIdentity 和 `connect_case` 创建两个独立 AsyncEngine / Pool，分别供业务与 Agent／ModelCallLog 审计 Factory 使用。审计 Session 仍拥有独立事务；保留服务的 Session Factory 注入。FastAPI lifespan 退出时先 dispose 审计 Engine，并在 finally dispose 业务 Engine。
- 默认每 Worker 预算 15：业务 pool_size 10、overflow 0、timeout 30 秒；审计 pool_size 5、overflow 0、timeout 30 秒；均 pre_ping。配置可显式调整，但启动校验两池最大容量不大于 `DB_WORKER_CONNECTION_BUDGET`，池大小、overflow 和等待时间有限且有效。默认值不是生产容量证明；业务容量从此前测试默认峰值 15 改为 10，可能更早等待，需验证延迟及吞吐。
- 生产部署的副本、Worker、数据库 max_connections、其他服务、滚动发布及运维预留均 NOT VERIFIED。总预算为 `副本数 × 每副本 Worker × (业务 pool_size + overflow + 审计 pool_size + overflow) + 其他服务 + 预留`；进程内校验不能验证多 Worker 全局总和。ModelCallLog 与关键 Agent 审计共享审计池，是否会因慢日志或持续负载产生饥饿也 NOT VERIFIED。
- 无数据库：定向 `test_audit_pool_isolation.py` 与 `test_agent_log_isolation.py` 27 passed；首次收集因现有虚拟环境缺少 opensearchpy 失败，使用本机现有 uv 缓存且不安装后重跑；一次将缓存放在解释器原有依赖之前导致 cryptography 导入失败，改为附加缓存路径后成功。联合回归 25 个测试文件 **351 passed、0 failed、0 skipped**，10 条既有弃用警告。Session 和连接池替身不能证明 PostgreSQL 事务、真实池并发或网络行为。
- 现有 WS02-05-04 Runtime 前置无数据库测试 19 passed；该历史预检核对业务 Engine 的 Case 工厂，不能单独证明审计 Engine 已在真实 Case 验证。针对审计 Engine 的真实身份、Runtime Role 与 OID 需专属 Case 验收。
- 新增 `backend/tests/test_audit_pool_isolation.py`，覆盖池/Factory 身份、预算拒绝、Case creator 注入、审计异常及取消、耗尽的有界池行为和两个 Engine dispose。`backend/tests/test_audit_pool_postgres.py` 为后续授权准备，未执行。现有 `test_agent_logs_postgres.py` 的工厂断言调整为独立池并增加审计身份核验，未连接数据库运行。`compileall` 在系统临时缓存执行通过；`git diff --check` 通过（行尾警告）。
- 真实 PostgreSQL、多 Worker 预算、业务池占满后的审计写入、ModelCallLog 与 Agent 同池竞争、审计池耗尽及取消后的双池归还和清理均 NOT VERIFIED。必须经独立代码审查，并另行授权新 WS-01 V3 Case 初始化、迁移、测试和精确清理；不能复用历史 Case 或连接普通数据库。

状态：P1 OPEN；2026-12-17。尚未实施修复，也未进行本轮数据库操作。

## 已有证据和根因

真实专属 PostgreSQL 测试见 [WS02-04-04-01 集成记录](WS02-04-04-01-POSTGRES-INTEGRATION.md)：池 size=5、overflow=10、capacity=15、timeout=30 秒。2 和 5 个业务 Session 持有连接并请求独立日志连接时完成；15 个同时占满连接并各自等待日志连接时，4.01 秒测试期限到达，取消后 checkout/checkin 为 43/43、checkedout=0。该记录证明有限共享资源上的循环等待风险，不证明已经触发 30 秒 pool timeout，也不证明连接泄漏或实际生产流量发生过事故。

静态调用链：`api/v1/evaluations.py` 的 `run_agent_evaluation` 传入请求 Session；`EvaluationService.run_agent_evaluation` 用该 Session 加载 Case，SQL 查询可触发 autobegin 并持有连接，再以独立 `case_db` 调用 Agent。`agent_log_transaction.py` 为强制日志使用同一 `AsyncSessionLocal` 的独立 Session。Agent 的 prompt helper 只在调用方无活动事务且无待提交对象时使用短读取 Session；不能擅自跳过已有事务。其他 API 或任务也可使用同一个 Engine。因此会有业务事务持有连接时等待同池日志连接的实际调用模式；实际并发频率及目前生产配置 NOT VERIFIED。

## 最小修复约束与未决点

不能为了还连接而提交、回滚或关闭调用方拥有的事务；不能削弱独立 Agent 审计和 ModelCallLog 合同，也不能仅靠提高池容量宣称消除竞争。缩短可证明为只读且由自身拥有的 Session 适用于部分路径，但不能消除外部调用方已有事务或其他同池业务占用。仅在已经 checkout 后等待 Semaphore 不会消除饥饿；进程内准入控制如果不覆盖所有竞争池的入口、所有 worker 及非 Agent 工作负载，也不能证明全局安全。独立日志连接池改变单 Engine / WS-01 生命周期及数据库总连接合同，不是当前已批准的最小改动。

本次尚未找到可以在不改变事务所有权或引入未经确认的跨入口容量合同下，保证该 P1 关闭的最小实现；不以部分优化冒充修复。建议先限定并发准入与资源预算的实际部署边界，或明确允许将 Evaluation 前置只读查询移至自身短 Session（但须验证不依赖调用方未提交数据及授权上下文）；随后设计能覆盖 Agent、Evaluation 和其他池消费者的有界策略。若需要改变已验收事务合同或引入第二池，需项目负责人明确批准。

## 修复验收条件

- 有界并发测试覆盖业务连接已占用、日志需求及其他池消费者，不发生资源循环等待；不限于 2/5 个工作项。
- 测试未提交业务数据不被隐式 commit/rollback；日志和 ModelCallLog 独立事务不变。
- 取消/超时后等待全部任务，连接池 checkout/checkin 平衡，且错误可识别。
- 在隔离真实 PostgreSQL 上复现旧边界、验证修复及容量限制。需新的 WS-01 V3 Case 和本次资源操作单独授权；未获得前不连接数据库或操作 Docker。
