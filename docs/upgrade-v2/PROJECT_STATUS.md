# OmniCommerce AI V2.0 当前状态

2026-12-20：项目负责人决定暂时冻结项目开发。当前工作区作为冻结快照保存，现有验收状态及未完成事项保持原记录。恢复工作须等待后续安排。

2026-12-20 更新：WS-03 维持 **IN_PROGRESS**，WS03-IMPL-01 已 ACCEPTED。WS03-REAL-01 预检已开展，正式 Case、Broker 和账户费用保护仍阻断真实验收。[交付报告及最小审批项](workstreams/WS03-END-TO-END-COMPLETION-01.md)。

2026-12-19：负责人正式批准 **WS03-IMPL-01 = ACCEPTED**。WS03-PG-VERIFY-01 指定七项隔离 PostgreSQL 验收完成；WS03-PG-RUN-PROVISION-01 的专属 Run 按交付记录保留为 RUN_READY，WS03-REAL-01 = NOT_STARTED。WS-03 整体为 **IN_PROGRESS**，真实 Provider E2E 等后续能力尚未完成。[WS-03 正式交付与验收记录](workstreams/WS03-IMPL-01-DELIVERY.md)。

负责人已正式批准 **WS-02 = ACCEPTED**，认可正式交付 Commit `b578efc893204c502d1547b14c3ac797cb7fe914` 及最终交接包。WS-02 不再安排新增技术开发；后续事项按既定责任矩阵推进。WS02-04-04-01、05-03、05-04 为 ACCEPTED，05-01 为 READY_FOR_DESIGN，05-02 为 PROPOSED，05-05 为 ASSESSMENT_COMPLETED。代码层共享池竞争 CLOSED。生产全局连接预算 OPEN / NOT VERIFIED，责任归 WS-08，接收 HANDOFF_PENDING。转人工修复 TRANSFERRED_TO_WS05 / PENDING_WS05_ACCEPTANCE。 [正式裁定与移交](workstreams/WS02-POOL-CONTENTION-CLOSEOUT.md#总控最终裁定)与[交付清单](workstreams/WS02-FINAL-DELIVERY-MANIFEST.md)。

下列日期性记录保留原阶段状态，以本页负责人正式验收为当前口径。

以下日期性双池阻断条目为历史记录。

2026-12-18：WS-02 专属 PostgreSQL 双池验收与正式 Cleanup 已完成，真实执行结果可提交负责人验收。生产全局连接预算仍为 NOT VERIFIED，共享连接池竞争 P1 保持 OPEN，WS-02 保持 IN_PROGRESS。 [双池验收与清理记录](workstreams/WS02-POOL-CONTENTION-CLOSEOUT.md)。

2026-12-18：WS-02 双池 Case 已创建，但专属 PostgreSQL 容器退出导致正式核验拒绝；测试及清理未完成，P1 仍 OPEN。精确现场见 [双池收尾记录](workstreams/WS02-POOL-CONTENTION-CLOSEOUT.md)。

2026-12-17：WS-02 双池最终 PostgreSQL Case 本次停于执行前核验，**BLOCKED**，共享连接池竞争 P1 仍 OPEN；未创建 Run/Case。详见 [双池收尾记录](workstreams/WS02-POOL-CONTENTION-CLOSEOUT.md)。

2026-12-17：共享连接池 P1 已实施业务池／审计池隔离及每 Worker 预算的初步修复，无数据库联合回归 351 项通过；[实施记录](workstreams/WS02-POOL-CONTENTION-CLOSEOUT.md)列明测试边界。生产连接预算、独立代码审查及真实 PostgreSQL 专属 Case 验证尚未完成，P1 保持 OPEN，WS-02 保持 IN_PROGRESS；不影响 WS02-05-03 和 WS02-05-04 的已验收状态。

负责人于 2026-12-17 正式批准 **WS02-05-04 = ACCEPTED**，接受 [执行记录](workstreams/WS02-05-04-EXECUTION.md) 所列验证限制及残余风险；真实断连和其他 NOT VERIFIED 不变。WS-02 整体仍为 **IN_PROGRESS**；WS02-05-05 写入口评估已形成待审查[记录](workstreams/WS02-05-05-WRITE-ENTRY-ASSESSMENT.md)，共享连接池竞争 P1 仍待解决。以下旧日期与下一项描述保留为历史记录。

WS02-05-03 已由负责人正式批准为 **ACCEPTED**；本次同步于 2026-12-16，验收对象为当前工作区中的四入口幂等接入，相关代码尚未提交，未指定验收 Commit。其 [实施记录](workstreams/WS02-05-03-IMPLEMENTATION.md) 保留历史状态和测试证据。WS-02 整体仍为 **IN_PROGRESS**，下一项为 [WS02-05-04 真实 PostgreSQL 验证准备](workstreams/WS02-05-04-TEST-DESIGN.md)。

更新时间：2026-12-16（Asia/Singapore）。阶段：WS-01 已正式验收，WS-02 正在推进；WS02-04-04-02 已正式验收并关账。总控见 [PROJECT_MASTER_PLAN](PROJECT_MASTER_PLAN.md)。

## 1. 状态口径

只使用 NOT_STARTED / IN_PROGRESS / BLOCKED / PENDING_ACCEPTANCE / ACCEPTED。交付完成但尚未验收为 PENDING_ACCEPTANCE；不得由 Codex 自行写为 ACCEPTED。

## 2. Git 基线与执行边界

- 仓库：DHS-1215/-OmniCommerce-AI；实际目录 `D:\omni-commerce-ai`。
- 执行前分支 main；HEAD 与 fetch 后 origin/main 均为 `19ee3f7e43a683a81f54c321c90b93e992911497`，ahead/behind 为 0/0。
- GOV-001 建设时新建分支：`feature/v2-governance-foundation`；建设基线为上述 HEAD。本次验收归档提交以 Git 历史为准。
- 执行前唯一未跟踪文件为 `docs/项目技术深度分析报告.md`，按 [基线保护记录](BASELINE_REPORT.md) 保留，不纳入提交。
- 本轮仅在 `docs/upgrade-v2/` 新建 14 份 Markdown；原项目文件不修改。

## 3. 事项状态

| 事项 | 状态 | 证据与剩余工作 |
|---|---|---|
| 阶段 0 仓库基线核验 | PENDING_ACCEPTANCE | 已输出只读结果；未获正式验收记录 |
| GOV-001 文档体系与静态自检 | ACCEPTED | 四份核心文档、索引及九份大纲已完成，审查修订已落实 |
| GOV-001 架构审查与验收 | ACCEPTED | ChatGPT 技术审查通过；项目负责人正式批准验收 |
| GOV-002 工作组协作与窗口生命周期治理 | ACCEPTED | 总控技术审查通过，项目负责人正式批准 GOV-002 及 GOV-002-R1；GOV-001 的正式验收记录保留 |
| 独立测试环境与锁定依赖 | ACCEPTED | 五类基础设施正式 V3 Case 生命周期、五服务 A/B 隔离、授权撤销和凭据换代、异常恢复与幂等清理已完成；FINAL-08 五服务统一回归及 FINAL-08-R1 三项 P1 修复已验证，负责人于 2026-12-12 正式批准。FINAL-08 九项 PostgreSQL 原生 Socket 测试跳过，未计入通过数量 |
| WS02-02 认证与路由 P0 修复 | ACCEPTED | 已修复认证默认值、关键路由鉴权和 Prompt activate 重复注册，并经隔离测试及负责人验收 |
| WS02-03-02 统一资源授权与 KnowledgeDocument ACL | ACCEPTED | 2026-12-13 验收，Commit `c70ea0ee25f02a69384b4ee24b0af14793e38551`。已交付统一授权合同、ACL v1 和 KnowledgeDocument 授权 |
| WS02-04-02 ModelCallLog 与 Knowledge 入库事务边界 | ACCEPTED | 2026-12-13 验收，最终 Commit `9292a21b304e8fbd06d7cc4c134c20e13fdf92f9`。交付独立模型日志事务、Knowledge 入库事务所有权和 Case-aware Session Factory |
| WS02-04-03-02 SSE Session Lifecycle | ACCEPTED | 2026-12-14 验收，最终 Commit `acafdaacb30c38053aa543d317989da615369bb1`。交付 Provider 清理异常保护及清理期间直接 Task.cancel() 处理；真实网络清理无限等待为 NOT VERIFIED |
| WS02-04-04-02 P1-01 Agent 终态与 Evaluation 一致性 | ACCEPTED | 2026-12-15 验收，最终 Commit `7a2b37d53e52e666df55c28069cf5cbcfcce8e4f` |
| WS02-04-04-02 P1-02 Tool 提交状态及任务整体 | ACCEPTED | 负责人批准 P1-02 为 ACCEPTED、WS02-04-04-02 为 ACCEPTED / CLOSED；独立审查结论 READY_FOR_OWNER_ACCEPTANCE。P1-02 改动目前尚未提交，未指定验收 Commit |
| WS02-05-03 工单与售后四入口幂等接入 | ACCEPTED | 负责人批准；当前验收代码尚未提交，未指定验收 Commit。无数据库回归 305 通过；真实 PostgreSQL 留待 WS02-05-04 单独授权 |
| 真实模型与生产能力验证 | NOT_STARTED | WS02-02 已执行隔离 PostgreSQL 测试；真实模型及生产能力尚未验收 |

GOV-001 建设阶段已完成工作区和哈希核对、Git 基线比对、治理文档及其审查验收。工作组当前状态见本页及对应工作组记录。

## 4. 当前 P0 / P1

基线静态发现的缺陷见 [BASELINE_REPORT](BASELINE_REPORT.md)。WS02-02 已完成下列 P0 的修复及隔离回归，其余风险仍按对应专项跟踪。

- 已关闭的 P0：鉴权默认关闭、关键接口缺鉴权及 Prompt 版本激活重复路由，已由 WS02-02 修复并验收。
- 历史基线 P1：共享 Session 日志 commit、ACL/status 执行缺口、运营报告 Prompt 变量不匹配、OCR 配置未接线及跨存储补偿缺口。ModelCallLog 和 Agent/Evaluation 事务的验收状态见上表。共享连接池竞争与日志事务所有权分别跟踪。
- 基础阻碍：当前解释器缺依赖/版本不符；数据库实际 revision 未核验；旧部署文档 Head 漂移。WS-01 已完成独立测试隔离、资源清理及恢复能力验收。

其余列出的风险仍需对应专项处理和验收。

## 5. 工作组状态

| 工作组 | 状态 | 当前交付/前置 |
|---|---|---|
| WS-00 Harness | NOT_STARTED | 测试门禁所需的 WS-01 基础设施能力已验收；WS-00 专项仍待授权 |
| WS-01 Infrastructure | ACCEPTED | 五类基础设施正式 V3 Case 生命周期、统一协调、隔离、授权撤销、异常恢复及资源清理均已完成负责人验收 |
| WS-02 Security/Database | ACCEPTED | 负责人认可交付 Commit `b578efc893204c502d1547b14c3ac797cb7fe914`；生产容量 OPEN / NOT VERIFIED，由 WS-08 跟踪；转人工修复待 WS-05 验收，交接回执按现有记录跟踪 |
| WS-03 LLM Gateway | IN_PROGRESS | WS03-IMPL-01 已 ACCEPTED。离线 206 项通过，真实请求 0 次。[现场证据和阻断](workstreams/WS03-END-TO-END-COMPLETION-01.md) |
| WS-04 RAG | NOT_STARTED | 等待真实 Embedding、ACL、检索评测 |
| WS-05 Agent Runtime | NOT_STARTED | WS-01 隔离测试环境和基础设施合同已验收；Gateway、工具权限等前置仍需满足，产品 Runtime 方案由 WS-05 负责 |
| WS-06 Multi-Agent | NOT_STARTED | 等待 Runtime 与协作评测合同 |
| WS-07 Evaluation | IN_PROGRESS | PHASE-1 COMPLETED / CLOSED；负责人已批准 IMPL-01 ACCEPTED、IMPL-02-01、IMPL-02-02 与 IMPL-03 ACCEPTED / CLOSED。暂停后续扩展。[IMPL-03 验收](workstreams/WS07-IMPL-03-ACCEPTANCE.md) · [遗留事项](workstreams/WS07-IMPL-03-HANDOFF.md) |
| WS-08 Deployment | NOT_STARTED | 设计可提前；生产验收最后 |

## 6. 下一项任务与最近验收

WS02-04-04-02 已 ACCEPTED / CLOSED，WS02-05-03、WS02-05-04 已 ACCEPTED，WS02-05-01 为 READY_FOR_DESIGN，WS02-05-02 为 PROPOSED。专属双池连接归还验证已完成。WS02-05-04 原有提交断连等证据限制保留，系统范围 Task 取消 P2、真实 PostgreSQL 聚合验证、历史数据兼容性及其他跨请求幂等继续独立跟踪。

最近验收记录：负责人正式批准 WS02-04-04-02 P1-02 为 ACCEPTED、任务整体为 ACCEPTED / CLOSED，独立审查结论 READY_FOR_OWNER_ACCEPTANCE；本次状态同步于 2026-12-16，P1-02 改动尚未提交，未指定验收 Commit。P1-01 于 2026-12-15 验收，Commit `7a2b37d53e52e666df55c28069cf5cbcfcce8e4f`。[交付记录](workstreams/WS02-04-04-02-DELIVERY.md)。

此前验收记录：WS02-04-03-02 SSE Session Lifecycle，2026-12-14，ACCEPTED。最终 Commit 为 `acafdaacb30c38053aa543d317989da615369bb1`，Parent 为 `5820f675f38820a0bd9a351998779c662f723ff2`。[WS-02 验收记录](workstreams/WS-02-SECURITY-DATABASE.md#ws02-04-03-02-正式验收与后续任务)

此前验收记录：WS02-04-02 ModelCallLog 与 Knowledge 入库事务边界，2026-12-13，ACCEPTED。最终验收 Commit 为 `9292a21b304e8fbd06d7cc4c134c20e13fdf92f9`，Parent 为 `4497e84c4969fd5c2c81d45fe94d70ad0c6d5d2e`。[WS-02 验收记录](workstreams/WS-02-SECURITY-DATABASE.md#ws02-04-02-正式验收与后续任务)

此前验收记录：WS02-03-02 统一资源授权与 KnowledgeDocument ACL，2026-12-13，ACCEPTED。项目负责人已正式批准，验收 Commit 为 `c70ea0ee25f02a69384b4ee24b0af14793e38551`。[WS-02 验收与后续任务](workstreams/WS-02-SECURITY-DATABASE.md#ws02-03-02-正式验收与后续任务)

该交付保留一请求一授权快照的技术决策。Qdrant、OpenSearch 权限执行由 WS-04 后续承接，Agent Tool 独立授权上下文由 WS-05 后续承接；已有 P2 和 NOT VERIFIED 事项继续跟踪。

此前验收记录：WS02-02 Authentication & Route Security，2026-12-12，ACCEPTED。项目负责人已正式批准，验收 Commit 为 `6b7cba6ff7b7a7575b152b0c3fda5169affb7def`。[WS-02 验收与后续任务](workstreams/WS-02-SECURITY-DATABASE.md#ws02-02-正式验收与后续任务)

此前验收记录：WS-01，2026-12-12，ACCEPTED。项目负责人已正式批准，技术建设、FINAL-08、FINAL-08-R1、最终独立复审和 Bootstrap 清理核验均已完成。[最终验收记录](workstreams/WS-01-INFRASTRUCTURE.md#ws-01-最终负责人验收与关闭)

此前验收记录：GOV-001，2026-11-30，ACCEPTED。ChatGPT 已完成技术审查，整体文档体系通过；审查提出的两项修订已落实。项目负责人已正式批准 GOV-001 验收通过。该验收当时不代表其他工作组已启动或已验收。

## 7. GOV-001 自检记录

2026-11-30 已执行只读文档检查，不导入应用、不执行 pytest：

- 预期 14 份 Markdown 全部存在，目录内没有额外文件。
- 九份工作组的 16 个章节标题及顺序完全一致，工作组均为 NOT_STARTED。
- 61 个本地 Markdown 链接目标存在；全部文件可严格按 UTF-8 解码，无替换字符，代码围栏配对。
- 人工复核依赖：治理先验收；WS-01 支撑安全测试；WS-02 P0 与 WS-00 测试门禁等待隔离能力；WS-07 分前期合同/工具和后期系统结果，避免循环；WS-08 发布最终收口。
- 原技术报告 SHA256 与基线一致；新增文件仅在 docs/upgrade-v2；已跟踪文件 diff 和暂存区 diff 均为空。
- 分支和 HEAD 与本页记录一致；未运行项目测试、安装依赖、启动服务、操作数据库或调用真实模型 API；未 Commit、未 Push。

以上是 GOV-001 建设阶段的工程自检证据，后续验收和当前风险见第 4、6 节。

## 8. Identity Lab 收尾记录

2026-12-05，`IDENTITY_LAB_CLOSED`。该标记适用于指定实验实例及其清理，不代表 WS-01 整体验收。

- FIX-005 首次 Install 注册了服务，但在服务描述符比较阶段停止。随后现场只读取证确认 SCM 将服务 ACE 的 `GENERIC_ALL` 映射为 `SERVICE_ALL_ACCESS`。FIX-006 接入结构化比较。FIX-007 分离执行与安装制品哈希，FIX-008 取得现场 NTFS 身份，FIX-009 建立独立 PreRecover，FIX-010 增加固定实例分派及可重入清理阶段。
- 最终代码审查为 `CODE_REVIEW_ACCEPTED`。八组回归全部通过，其中历史生命周期 82 项、发布 39 项、原子恢复 24 项、竞争 15 项、描述符 26 项、历史绑定 14 项，以及完整 PreRecover 与固定清理套件。14 个独立进程中断点已回归，另验证模拟 SCM 从 1072 转到 1060。
- 最终 Windows PreRecover 于 12:17:40 返回 `RECOVER_READY`，退出码 0，注册标识为 `0dd5bc676f314d46a806ae040ec7aa2a`。项目负责人随后单独批准固定 Recover 及其 UAC。12:19:55 Recover 返回 `CLEANUP_COMPLETED`，退出码 0。
- 12:20:07 独立只读核验确认 `WS01IdentityLab_9db427a1` 的 SCM 查询返回 1060，实验根目录、清理回执、暂存件及发布凭据无残留，无实验进程或实验管道。完成标记 `C:\ProgramData\WS01IdentityLab_9db427a1.cleanup-completed` 已保留。前后清单对比未发现其他服务或 ProgramData 顶层条目被移除。完成标记的内部内容未由普通权限复读。
- 防护范围依赖受保护 ACL 和执行互斥锁。真实断电恢复、外部管理员并发修改以及真实 SCM 待删除竞争未验收。正式 Recover 成功路径未遇到 1072。
- 原始取证和执行证据位于 `C:\Users\2534\AppData\Local\Temp\WS01-Finalization-68fd0b0166334030ad1ce8029f398f10`。其中 `Final-PreRecover-Result.json`、`Recover-Result-1e2d56a553d64bf7894219484382fd51.json`、`Independent-Readonly-384260c52ed443a2a08bef3c68c861ae.json` 的 SHA-256 依次为 `38953F4F33E70A754E771D858900E7CB18A14DDC6FF78DE860517CFF6F6E15E5`、`6262CFD9CAE9F0993BA7C38AEDDB2FFEB287539ABBD06CE51FAB4A1888550361`、`12C534A6C9A7DB597CCE3C510C3B61EBBE1D4EEEBE1A703655F8B4A7AE71866F`。同目录保留操作前清单、Windows 事件摘录及固定哈希启动脚本。
- FIX-005 和 FIX-006 旧候选均保留，历史 Manifest 和两个保护文件的哈希保持一致。Identity Lab 功能开发冻结。

## 9. WS-01 主线恢复与 PostgreSQL 就绪验收

2026-12-05，WS-01 主线恢复，整体状态为 `IN_PROGRESS`。本轮关闭 PostgreSQL 就绪探针误报问题。旧 `pg_isready` 仅报告服务接受连接，不能证明目标用户、数据库或密码可用。探针现经专用内部网络的 `postgres` 服务名建立 TCP 连接，要求 SCRAM 认证成功，并执行 `SELECT 1`。探针从当前 Run 的只读挂载读取 Bootstrap 密码，密码未写入 Compose 环境配置或命令参数。 [PostgreSQL 16 readiness](https://www.postgresql.org/docs/16/app-pg-isready.html) · [libpq 认证选项](https://www.postgresql.org/docs/16/libpq-connect.html)

| 服务 | 已有隔离证据 | 尚待验证 |
|---|---|---|
| PostgreSQL | 独立 V3 Compose 真实创建与启动，内部网络、专属卷和密码只读挂载通过。Docker 为 `healthy`，SCRAM 查询成功，错误密码和缺失密码文件被拒绝 | Case 独立数据库、Runtime Role、权限负例和受控回收 |
| Redis | 历史独立创建、启动、Health/Runtime ACL 与越权拒绝已有运行证据。历史运行容器当前为 `exited` | 业务所需命令权限、Case ACL 身份与前缀、频道隔离、回收 |
| Qdrant | 独立 Compose 网络与卷声明、本地镜像存在 | 受控凭据接入、隔离启动、限 Collection JWT、回收 |
| OpenSearch | 历史独立 Compose、Security Plugin、TLS、Health 权限和错误身份拒绝已有运行证据 | Case Index 与 Runtime Role、回收 |
| MinIO | 独立 Compose 网络与卷声明、本地镜像存在 | 受控凭据接入、隔离启动、非 Root Runtime、Case Bucket Policy、回收 |

- 基础设施 `unittest` 通过 213 项，失败 0 项，包含新探针及合同变化的两项测试。业务集成测试仍待隔离。Docker 使用 `desktop-linux`、Engine 29.4.0 和 Compose 5.1.1，使用本地已有镜像。
- 真实 V3 Run 和 Compose Project 均为 `ws01ste487c4673abc380d9f3258c2`。使用独立 `D:\ws01-finalization-pg-f739cc4d875041aa874de9e2a0961c65`，通过 `prepare`、`create-only` 和授权 `start` 依次达到 `PREPARED`、`CREATED_VERIFIED` 和 `RUN_READY`。Manifest 已持久化且运行锁已释放。容器完整 ID 为 `bee61455e845b9fdd8f8e9ec326fa35d4713c428671323cd13b4e0e10acd260c`，镜像 ID 为 `sha256:4e6e670bb069649261c9c18031f0aded7bb249a5b6664ddec29c013a89310d50`。
- 测试容器仅连接自身内部 bridge `ws01ste487c4673abc380d9f3258c2_test_data`，网络 ID 为 `1ecff5c1393f66c06e06d7585ff9c8366bdb6691fd4daa9b649425a5a49bf031`，实际 Endpoint 已建立。唯一数据卷为 `ws01ste487c4673abc380d9f3258c2_test_postgres_data`，挂载到 `/var/lib/postgresql/data`。另有一处 Bootstrap 密码只读挂载。没有宿主端口发布。测试资源保留，容器保持运行且为 `healthy`。
- 对无效用户和数据库调用 `pg_isready` 实测退出码为 0。实际配置探针在正确凭据下退出 0，在错误密码下退出 2，在密码文件不存在时退出 1。此轮真实验证针对已启动实例，临时初始化服务器的可达性通过容器启动配置分析判断。
- 开发 Compose 项目前后六个容器的身份、状态、启动时间、重启计数、挂载和网络均一致，包括五个运行中的数据服务。两个历史 Run Manifest 与两个保护文件的 SHA-256 前后一致。

**P1**　该次 V3 验收使用独立目录。正式状态根权限的处理结果见第 12 节。写入型业务测试仍需强制指向受控测试库，五类服务均缺完整 Case 身份与失败回收验收。

**P2**　镜像仍由标签引用，使用 digest 固定的交付工作尚未完成。

## 10. WS01-01 运行证据 ACL 审计与变更计划

2026-12-05，`PARTIALLY_ACCEPTED`。正式路径为 `D:\omni-commerce-ai\.ws01-runs`，处于 NTFS 卷 `0AE7E289`。现有生命周期以当前非提升用户运行。根目录和五个直接子文件的 Owner 均为 `S-1-5-21-132827112-4062629672-303359464-1001`，组字段均为该机器的 `-513`。根目录下没有子目录，现有对象均未设置重解析点，观测到的链接计数均为 1。

| 对象 | 实际 DACL 与继承 | 拟变更后 |
|---|---|---|
| 正式根目录 | DACL 未保护。按顺序继承三条 Allow `0x1301BF`，再继承 Everyone、SYSTEM、Administrators 三条 Allow `0x1F01FF`。ACE 标记均为 `OICI ID` | Owner 和组不变。DACL 受保护，移除六条继承 ACE。唯一 ACE 为当前运行用户的显式 Allow `0x1F01FF`，标记为 `OI CI`，无 `ID`、`IO` 或 `NP` |
| 四份 Manifest 和一把历史锁 | DACL 未保护，继承相同主体、顺序和掩码，文件 ACE 标记为 `ID` | Owner 和组不变。DACL 保持可继承，仅继承根目录的单条 Allow `0x1F01FF`，文件 ACE 标记为 `ID`。保留历史锁 |
| 新建普通子目录及文件 | 由上级实际 ACL 决定 | 普通子目录继承单条 `OI CI ID` Allow，文件继承单条 `ID` Allow。Manifest 临时文件、原子替换后的文件和运行锁按同一规则核验 |
| 生命周期封存的 V3 输入 | 正式目录当前没有此类对象 | 沿用现有实现。封存时子目录和两个输入文件分别使用受保护 DACL，仅给 Owner 显式 ReadAndExecute `0x1200A9`，无继承型 ACE |

三条历史继承 Allow `0x1301BF` 的 SID 按实际顺序为 `S-1-5-21-2855312301-986469533-3511490049-3499252087`、`S-1-5-21-132827112-4062629672-303359464-1022`、`S-1-5-21-1027365394-2608783388-2611584530-3608893606`。后三条 SID 依次为 `S-1-1-0`、`S-1-5-18`、`S-1-5-32-544`。涉及的五个子文件和 NTFS File ID 如下。

| 子文件 | File ID |
|---|---|
| `ws01st69da58f32e315da3ffa0b06e.json` | `000E00000004E817` |
| `ws01st69da58f32e315da3ffa0b06e.lock` | `000700000004E81D` |
| `ws01sta60973a9c245ae6a2038f3ab.json` | `000700000004E812` |
| `ws01stf298e80903193fc25f1d572a.json` | `000800000004F1B3` |
| `ws01stff112e85898351c8dbeb90f4.json` | `000F00000004F19D` |

拟变更仅授权运行用户进行证据读取、独占锁创建与释放、文件原子替换及 ACL 设置。这些操作沿用生命周期现有的单主体 FullControl 合同。Everyone、旧 SID、SYSTEM、Administrators 和 Docker 进程没有单独的允许 ACE。拥有提升权限且能取得所有权的 Windows 管理主体仍属于信任边界。证据保护基于运行用户身份，同一用户启动的进程共享其访问权限。

### 审批后执行范围

1. 预留正式证据写入维护窗口，避免启动任何新的正式生命周期操作。只读复核根目录 File ID `000C00000004E80B`、五个对象的 NTFS 标识、Owner、DACL、文件哈希、链接数和路径。将审计元数据及变更前安全描述符备份到经过权限核验的运行用户专用位置。发现额外对象、身份变化或不明活跃写入时停止。
2. 将符合上表的受保护 DACL 仅应用到该根对象，保留 Owner 和组。让 NTFS 向已登记的未保护直接子文件传播单条继承 ACE，逐个验证实际结果。禁止递归覆盖、重置、修改其他目录或替换任何证据内容。遇到显式 ACE、继承未收敛或对象变化时停止并保留记录，逐项审查后再继续。
3. 重新核对六个对象的标识和五个文件的内容哈希，复核 DACL、生命周期只读验证以及 PostgreSQL 和开发资源快照。中断时保持未完成，重新按已登记标识和内容哈希对比，之后仅继续尚未完成且身份一致的项。若需恢复旧描述符，另行审批并保持生命周期关闭。

仓库父目录和 `D:\` 均给 Everyone 完全控制。临时 NTFS 对照表明，仅保护子目录的 DACL 不会撤掉父目录的 `FILE_DELETE_CHILD` 权限。本次受限令牌的直接根目录重命名仍被拒绝，未取得独立登录用户对正式路径的结果。根目录所在命名空间的完整保护仍待解决，建议独立审批将正式状态存放到经过核验的专用父目录。当前变更计划不包含对仓库、卷根目录或其他目录的 ACL 写入。 [Microsoft 文件删除权限说明](https://learn.microsoft.com/windows/win32/api/winbase/nf-winbase-deletefile)

### 验证范围

- 新增 9 项临时 NTFS 测试全部通过，完整基础设施回归 222 项通过、0 项失败。验证覆盖精确 Owner/DACL、子目录和文件继承、封存、幂等初始化、宽松 ACL 拒绝、部分 ACL 迁移恢复、Manifest 原子替换故障恢复。临时目录中的受限令牌可读 Everyone 对照文件，读取、创建、写入、删除、其他 Run 读取及申请 `WRITE_DAC` 均返回 Win32 5。该令牌缩减自当前账户，独立登录主体与正式目录的负例仍为 `UNKNOWN`。
- 正式目录只读 ACL 验证返回 `STATE_ACL_INVALID`。当前 PostgreSQL Run `ws01ste487c4673abc380d9f3258c2` 使用独立目录 `D:\ws01-finalization-pg-f739cc4d875041aa874de9e2a0961c65\.ws01-runs`，其 Manifest 只读验证为 `RUN_READY`。Docker 健康、容器身份、启动时间、重启计数、网络、卷及挂载前后均一致，开发项目的容器快照一致。
- 本阶段等待正式变更授权和现场验收。WS01-02 尚未开始。

## 11. WS01-01-FINAL 审批方案

2026-12-05，`PLAN_READY_FOR_APPROVAL`。本轮新增 3 项定向测试，整个 ACL 测试模块 12 项通过。生命周期实现未变，沿用上一阶段 222 项完整回归记录。正式 ACL、历史文件和保护文件的前后快照一致。当前 PostgreSQL Run 仍为 `RUN_READY`、`healthy`，容器身份、启动时间、零重启、卷、网络和挂载一致，开发资源快照一致。未申请 UAC，WS01-02 尚未开始。

### 路径与权限边界

当前路径 `D:\ → D:\omni-commerce-ai → .ws01-runs` 上，卷根 Owner 和组均为 SYSTEM。仓库和正式根 Owner 均为运行 SID `S-1-5-21-132827112-4062629672-303359464-1001`，组为该机器的 `-513`。卷根保护自身 DACL，但其 Everyone、SYSTEM 和 Administrators Allow 均带 `OI CI`，FullControl `0x1F01FF` 已传到仓库及正式根。仓库另有三条显式 Allow `0x1301BF`，正式根继承这三条。普通用户可经 Everyone 获得 FullControl。`DELETE` 删除或重命名对象，`FILE_DELETE_CHILD` 授权从目录删除子项，`WRITE_DAC` 改 DACL，`WRITE_OWNER` 更改所有权且受令牌与特权限制。只保护正式根无法撤掉祖先的这些授权。临时盘上的受限令牌已实测能打开宽松父目录的 `FILE_DELETE_CHILD` 句柄；直接重命名旧结构的临时受保护目录被拒绝。因此没有把该负例当作完整旧路径防替换证明。 [Microsoft 文件删除权限说明](https://learn.microsoft.com/windows/win32/api/winbase/nf-winbase-deletefile)

采用专用用户配置文件目录。新权威运行证据路径为 `C:\Users\2534\AppData\Local\OmniCommerceAI\WS01\.ws01-runs`，历史只读归档为其同级 `legacy-evidence`。无需更改 D 盘、仓库或现有 C 盘祖先 ACL。候选 `OmniCommerceAI` 目录当前不存在。C、D 均为 NTFS。对 `C:\ → Users → 2534 → AppData → Local` 进行了只读路径与 ACL 检查，并在同一 Local 父目录下以临时同类布局验证。下列描述符记录 Owner、组与 DACL，不含 SACL。

```text
D:\
O:SYG:SYD:PAI(A;OICI;FA;;;WD)(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)
D:\omni-commerce-ai
O:S-1-5-21-132827112-4062629672-303359464-1001G:S-1-5-21-132827112-4062629672-303359464-513D:AI(A;OICI;0x1301bf;;;S-1-5-21-1027365394-2608783388-2611584530-3608893606)(A;OICI;0x1301bf;;;S-1-5-21-2855312301-986469533-3511490049-3499252087)(A;OICI;0x1301bf;;;S-1-5-21-132827112-4062629672-303359464-1022)(A;OICIID;FA;;;WD)(A;OICIID;FA;;;SY)(A;OICIID;FA;;;BA)
D:\omni-commerce-ai\.ws01-runs
O:S-1-5-21-132827112-4062629672-303359464-1001G:S-1-5-21-132827112-4062629672-303359464-513D:AI(A;OICIID;0x1301bf;;;S-1-5-21-2855312301-986469533-3511490049-3499252087)(A;OICIID;0x1301bf;;;S-1-5-21-132827112-4062629672-303359464-1022)(A;OICIID;0x1301bf;;;S-1-5-21-1027365394-2608783388-2611584530-3608893606)(A;OICIID;FA;;;WD)(A;OICIID;FA;;;SY)(A;OICIID;FA;;;BA)
C:\
O:S-1-5-80-956008885-3418522649-1831038044-1853292631-2271478464G:S-1-5-80-956008885-3418522649-1831038044-1853292631-2271478464D:PAI(A;;LC;;;AU)(A;OICIIO;SDGXGWGR;;;AU)(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)(A;OICI;0x1200a9;;;BU)(A;;0x1000a1;;;S-1-15-3-65536-1888954469-739942743-1668119174-2468466756-4239452838-1296943325-355587736-700089176)
C:\Users
O:SYG:SYD:PAI(A;OICIIO;GXGR;;;WD)(A;;0x1200a9;;;WD)(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)(A;;0x1200a9;;;BU)(A;OICIIO;GXGR;;;BU)(A;;0x100021;;;S-1-15-3-65536-4045685566-1323397456-4055816110-285687253-194181-4019357623-1925838800-191844675)
C:\Users\2534
O:SYG:SYD:P(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)(A;OICI;FA;;;S-1-5-21-132827112-4062629672-303359464-1001)(A;;0x100020;;;S-1-15-3-65536-599108337-2355189375-1353122160-3480128286-3345335107-485756383-4087318168-230526575)
C:\Users\2534\AppData
O:S-1-5-21-132827112-4062629672-303359464-1001G:SYD:(A;OICIID;FA;;;SY)(A;OICIID;FA;;;BA)(A;OICIID;FA;;;S-1-5-21-132827112-4062629672-303359464-1001)
C:\Users\2534\AppData\Local
O:S-1-5-21-132827112-4062629672-303359464-1001G:SYD:(A;;LO;;;S-1-5-21-132827112-4062629672-303359464-1026)(A;;LO;;;S-1-5-21-132827112-4062629672-303359464-1027)(A;OICIID;FA;;;SY)(A;OICIID;FA;;;BA)(A;OICIID;FA;;;S-1-5-21-132827112-4062629672-303359464-1001)
```

`WD` 为 Everyone `S-1-1-0`，`SY` 为 SYSTEM `S-1-5-18`，`BA` 为 Administrators `S-1-5-32-544`，`BU` 为 Users `S-1-5-32-545`，`AU` 为 Authenticated Users `S-1-5-11`。C 盘根的 AU 继承型 ACE 标记为 `IO`，对该对象本身不起效，`C:\Users` 也阻断了该继承。Local 的两个 Sandbox SID 仅有显式非继承 `LO`（`0x80`），未获四项变更权。其他 C 盘祖先的普通主体或应用特权 SID ACE 不含这四项生效权限。现有 C、D 祖先修改后仍与实测 SDDL 相同。

| 对象 | 审批后的 Owner 与 DACL |
|---|---|
| 旧 D 盘根及 C 盘专用的 `OmniCommerceAI`、`WS01`、`.ws01-runs`、`legacy-evidence` | `O:<运行 SID>D:P(A;OICI;FA;;;<运行 SID>)`。现有旧根保留原组，新目录的组由本机创建机制赋值。Windows 可附加 `AI` 记录传播状态 |
| 旧根五个原对象及 C 盘普通运行文件 | `O:<运行 SID>D:(A;ID;FA;;;<运行 SID>)`，保留旧对象的组。归档五份副本也只继承运行用户 |
| 完成封存的 V3 目录和各输入 | `O:<运行 SID>D:P(A;;0x1200a9;;;<运行 SID>)` |

### 封存实测与边界

生产 `Inputs.create` 在 `.ws01-runs/<run>` 写 `compose.yml` 和 `environment.example`。创建阶段目录暂时允许运行 SID 写入并向子项继承 FullControl，随后逐文件封存，最后封存子目录。用实际生产函数创建，随后在临时 NTFS 改变并恢复根 DACL，再通过 `pinned` 和 `verify` 验证原有记录。两文件和子目录都保持显式受保护 DACL，Owner 使用 Win32 成功请求文件读取及执行访问、目录遍历。文件是配置文本，测试没有把它们当程序运行。Owner 直接写入、删除封存文件被拒绝，但可取得隐含 `WRITE_DAC`。Owner 控制根目录和进程，本 ACL 不提供针对同 SID 的永久不可变性。实际消费依赖持有的防写、防删除共享句柄和身份、ACL、哈希复核。普通主体以受限令牌模拟，对封存文件读取、写入、删除、改 DACL、改 Owner 及在封存目录新建文件均返回 Win32 5。提升管理员及 SYSTEM 属本机信任边界，未进行提权验证。

重复封存对相同 Run 拒绝覆盖。注入最终目录封存失败时，Manifest 未发布，已封存的输入保留，重读和同 ID 重试均拒绝。保留现场并使用新 Run ID，当前证据支持沿用 V3 封存创建流程。Windows 断电持久性、真实第二账户及管理员权限行为仍为 `UNKNOWN`。

### 执行、验证与重入

1. 审批后以已登记的普通 Owner 执行，窗口内暂停旧路径的新生命周期调用。核对两条完整祖先链的 Owner、ACL、非重解析状态并固定句柄。逐项复核第 10 节的六个 D 盘 File ID、文件 SHA-256、单链接及清单。未知对象、路径变化或未知活跃写入立即停止。
2. 用现有 `state_acl(create=True)` 的原子创建规则逐级创建 C 盘专用目录，并复核其实际 Owner、DACL 及 File ID。通过只读校验确认外部主体无 `FILE_DELETE_CHILD`、`DELETE`、`WRITE_DAC` 或 `WRITE_OWNER`。保持当前 PostgreSQL 独立项目和证据路径。
3. 在 C 盘专用父目录创建同卷暂存归档，向独占新文件复制五个对象的原始字节，flush 后逐个核对 SHA-256、ACL、目标 File ID 和源元数据，记录源与目标卷、File ID 的映射。按阶段原子写入记录并保留原安全描述符。用同卷目录重命名发布为 `legacy-evidence`。原有 V1/V2 历史记录归档保存，含历史锁；不导入新运行目录。跨卷复制会产生新 File ID，任何绑定旧路径或 File ID 的 V3 记录均保留原位，不做重签、改写或降级校验。
4. 仅对原 D 盘已登记根应用受保护 DACL，保留 Owner、组和 File ID。用持有的已核验目录句柄设置 DACL，不按路径递归覆盖；逐个验收已登记子文件的继承和原始字节。迁移记录随每段验收更新。原 D 盘目录永久保留，作为历史路径停止写入。此处 ACL 收紧用于减少原件暴露，旧祖先风险由新运行路径避开。
5. 单独批准并接入正式 CLI 的固定状态根。当前 `main` 默认使用 `ManifestStore()`，现成的 `store` 参数可供小范围接线。统一 `prepare`、`create-only`、`start`，无隐式回退。Compose project directory、D 盘 secret mount 校验及现有 Run 不改。先验证可信的源代码与配置来源，D 盘状态迁移不改变仓库祖先的信任问题。正式激活前做路径选择负例、只读 ACL 验证和运行资源复核，再开放新 Run。
6. 重入只认已登记的 C 盘暂存或已发布归档及 D 盘原件身份。未发布且暂存完整时继续发布；已经发布则核对目标及阶段记录后继续下一段。目标冲突、文件身份或哈希变化、阶段矛盾、ACL 未收敛时保持停用，保留原件、暂存、已发布副本和错误记录，人工核对。回退只停用新路径，不自动重新开放旧 D 盘写入或恢复 Everyone 权限。

读审计、专用路径创建、归档和作为 Owner 修改旧根的 DACL 设计为普通权限操作。若实地缺少权限，停止并单列审批；夺取所有权、修改 C/D 祖先或提升权限都超出批准方案。禁用继承、失败恢复与同卷暂存发布已在临时 NTFS 演练。正式切换、ACL 写入和真实第二账户验证留到批准后。

本轮复核的五个原始 SHA-256 按第 10 节文件顺序排列。

```text
AE234E37EAAB82E901C4BEE0706989E18A98E6FAC782E7BC1886416E30EDC33D
E3B0C44298FC1C149AFBF4C8996FB92427AE41E4649B934CA495991B7852B855
F687027EFAB1202AC67248B5FA28EAD1C8E6C83EBE1E2AF85DA0A02E61523EAA
7A6B32F82CDF0E629146A2FDE61B07C877BE912366CF68F422EB6A57EA824CAE
2AB8540E9179EDB1D4F22B16EF388B2E2DDB7319E9795092F90E39BEC0302D05
```

## 12. WS01-01 正式状态根切换

2026-12-05，Phase 0 至 5 完成，建议 `ACCEPTED`。普通 Owner 权限执行，未触发 UAC。正式 CLI 的 `prepare`、`create-only` 和 `start` 固定使用 `C:\Users\2534\AppData\Local\OmniCommerceAI\WS01\.ws01-runs`，绑定 NTFS 卷和目录 ID `145D0CFB:009300000010C596`。缺失、身份变化或 ACL 不合规即拒绝。测试保留显式 Store 注入，正式入口没有环境覆盖或旧路径回退。真实 `check-state-root` 返回 `STATE_ROOT_VERIFIED`。新根保持空，从未注册历史 Run。

五个历史原件共 6347 字节。两个 `FAILED_UNKNOWN`、一个 `CREATED_VERIFIED` 和一个历史 `RUN_READY` 均为 V1，未登记 V3 快照。历史 PostgreSQL 容器仍是 Created，历史 Redis 验收容器处于 Exited，相关资源引用只是归档信息。本轮没有运行中的容器挂载旧状态路径。历史锁属于 `FAILED_UNKNOWN` Run，原样保留。副本与清单位于同级 `legacy-evidence`，`archive-receipt.json` 包含归档 UTC 时间、完整旧 SDDL、源与目标身份、大小及完整 SHA-256。回执 SHA-256 为 `CF78FB73C64054488F4E97EB37D1AC5240E11EB5C529F0F6E9F8CBF6F26BAA97`。

| 对象后缀 | 源 File ID | 归档 File ID | SHA-256 结果 |
|---|---|---|---|
| `69da58f32e315da3ffa0b06e.json` | `000E00000004E817` | `00280000001173F0` | 原件、归档和第 11 节一致 |
| `69da58f32e315da3ffa0b06e.lock` | `000700000004E81D` | `001F00000012B9F9` | 一致 |
| `a60973a9c245ae6a2038f3ab.json` | `000700000004E812` | `001B00000012BAEC` | 一致 |
| `f298e80903193fc25f1d572a.json` | `000800000004F1B3` | `001F00000012BCCA` | 一致 |
| `ff112e85898351c8dbeb90f4.json` | `000F00000004F19D` | `003400000012BD07` | 一致 |

CLI 预检和回归通过后，经核验的旧根目录句柄设置受保护 DACL，保留 Owner、组、根及五个对象 File ID。旧根由六条继承 ACE 收敛为运行 SID 的唯一显式 `OI CI` FullControl ACE。五个子文件仅继承该 ACE，原件字节均不变。新根及归档目录在创建时获得同一受保护 DACL。正式新根的临时普通子目录及文件验证了 Owner、继承及受限令牌读、写、请求删除权限和请求 `WRITE_DAC` 的四项 Win32 5 拒绝。D 盘根和仓库父目录 SDDL 未变，旧路径的祖先权限风险仍属历史路径边界。

完整回归 **226 项通过、0 项失败**。其中 ACL 13 项、Lifecycle 110 项、V3 输入与权限 38 项。较 222 项增加此前最终预检的 3 项和本轮固定根负例 1 项。完整日志为 `WS01\migration-regression.log`，SHA-256 为 `78B563D3A340D0DAAC1FCAE222C9C7307224369AC5ACF775F2B230FB309926E2`。PostgreSQL Run `ws01ste487c4673abc380d9f3258c2` 仍为 `RUN_READY`、`healthy`，容器、启动时间、零重启、网络、卷、挂载和证据前后一致。保护文件、开发容器及工作区既有修改保留。磁盘可用空间采样 C 盘从 13721436160 到 13721141248 字节，D 盘均为 111031214080 字节，采样差值包含同时发生的系统写入。

真实第二账户、提升管理员和断电恢复仍为 `UNKNOWN`。正式状态根切换后的真实 Docker 新 Run 留到后续授权任务，WS01-02 尚未启动。

## 13. WS01-02 PostgreSQL Case 隔离

2026-12-05，代码、Windows 基础设施回归和独立原生 PostgreSQL 验证已完成。正式 Docker 接入和凭据接入待授权与实现，WS01-02 综合状态为 `PARTIALLY_ACCEPTED`。

- Case 名称由 Run ID 和 Case ID 派生。Provider 必须显式注入管理连接和已核验的 Run、PostgreSQL system identifier、控制库 OID；每条管理连接重新验证身份。同 Case 的数据库由专用 NOLOGIN Owner 拥有。Runtime 为独立 LOGIN Role，禁止 SUPERUSER、CREATEDB、CREATEROLE、REPLICATION、BYPASSRLS、INHERIT 和任何角色成员关系。
- 专用集群初始化移除系统数据库的 PUBLIC 权限。Case 库先以禁止连接方式创建，撤销 PUBLIC 权限后才启用连接。Runtime 仅获本库 CONNECT、`app` Schema USAGE、表 SELECT/INSERT/UPDATE/DELETE 和序列 USAGE。管理角色应以 Case Owner 身份在 `app` 执行迁移，使同样的默认权限适用。禁止 TEMP、Schema CREATE 和未经批准的 Runtime 角色配置。
- 控制库中持久化 `PROVISIONING → ROLES_CREATED → DATABASE_CREATED → PERMISSIONS_APPLIED → CASE_READY → CLEANUP_INTENT → DATABASE_CLEANUP → ROLE_CLEANUP → CLEANUP_COMPLETED`。记录角色与数据库 OID、阶段时间及已识别的回收拒绝。会话 advisory lock 使 Provision 与 Cleanup 串行；关闭连接和禁用 Runtime 登录后，已知或未知会话均会阻断删除。数据库先删，角色依赖确认后再删，使用无 FORCE 的限定 DROP。发现同名未登记资源或身份漂移时拒绝。
- 已在 WSL 独立 PostgreSQL 16.15 原生集群通过测试，监听路径限定于临时 0700 Unix Socket。A/B 正常连接和本库数据读写通过。跨库连接、角色与数据库创建、数据库 Owner 修改、Schema Owner 修改、TEMP 及 TRUNCATE 均返回 `42501`。跨库限定名引用返回 `0A000`。错误密码返回 `28P01`。Schema 越权 GRANT 在 PostgreSQL 返回 `01007` 警告且未产生有效授权。缺少凭据在建立连接前拒绝。实际验证了 PUBLIC ACL 漂移、成员关系、未知会话、角色依赖、重复及并行执行，以及独立进程在 CREATE、DROP 后退出的跨进程恢复。临时 PostgreSQL 进程已停止。
- 现有正式接口只提供 Bootstrap 文件和独立 HMAC 原语。Case 凭据适配仍缺稳定的 Run/Case 绑定 verifier、仅向对应 Runtime 交付凭据的能力，以及回收时撤销该凭据的能力。代码只接受受信供应方传入的 SCRAM verifier，测试凭据在独立进程内生成，未写入仓库、Manifest 或命令行。现有 PostgreSQL Run `ws01ste487c4673abc380d9f3258c2` 以及开发项目和受保护文件的前后快照一致。

### 待授权的 Docker 集成验收

1. 完成 Case 凭据提供方及测试 Runner 接口，用不同权限分别授予 Bootstrap 与 Runtime；在凭据未就绪时保持拒绝。将管理连接限制在核验通过的 V3 Run 和内部网络，登记集群 system identifier 与控制库 OID。
2. 项目负责人单独批准后，从正式受保护状态根创建一个全新 PostgreSQL V3 Run，使用现有本地 PostgreSQL 16 镜像、专用内部网络和一个全新命名卷。只启动一个数据库容器和必要的短生命周期测试客户端。仅用新 Run 专用凭据，无宿主端口、无 Docker Socket、无开发资源挂载。
3. 在新 Run 执行 A/B 权限、并发和恢复矩阵。回收只处理核验通过的两个 Case 资源。容器、网络和卷保留策略按批准范围执行。保留实际 SQLSTATE、Manifest、资源元数据与现有 PostgreSQL Run 前后证据。

## 14. WS01-02 Case 凭据适配与 Docker 审批方案

2026-12-05，`PARTIALLY_ACCEPTED`。仓库只有 Bootstrap 文件、HMAC 原语及冻结的 Identity Lab 实验。没有可部署的 Secret Broker 端点，也没有可供生产接线的 Case 身份认证、持久化发放、撤销或访问审计。新增 PostgreSQL 侧适配接口，沿用 Case 生命周期和数据库登记，不新增运行服务。独立身份、密钥存储与传输安全须由真实 Broker 提供。

| 操作 | 身份及安全契约 |
|---|---|
| reserve / verifier | 已认证 Provisioner 按 Run/Case 幂等保留凭据 ID，取得 PostgreSQL SCRAM verifier。重试绑定已有 ID，拒绝撤销或错绑响应 |
| activate | 数据库 Case Ready 且实际 ACL 与角色核验通过后，Broker 才可开放 Runtime 读取。激活响应丢失时沿用同一 ID |
| password | 请求体为空，Broker 必须从已认证 Runtime 会话推导 Run/Case。适配器还核对响应绑定和 ID。Runtime 收到客户端密码，Provisioner 收到的 verifier 不能作为客户端密码 |
| revoke | 数据库与角色删除后持久化 `CREDENTIAL_REVOCATION`，等待匹配的 Broker 撤销回执。重试必须得到同 ID 撤销标记，成功才进入 `CLEANUP_COMPLETED` |

控制库登记只增加非秘密凭据 ID。适配器输出固定错误码，不透传 Broker 的错误内容。测试 Broker 仅用于验证接口契约，原生 PostgreSQL 16.15 验证了该测试 Broker 下的真实认证和 SQL 恢复行为。正式 Broker 缺失时禁止用测试凭据或同身份文件作为上线替代。此前一次试验性登记库没有新字段，保持现场，本轮用全新临时集群验证，不自动迁移历史数据库。

原有 235 项加新增 5 项，共 240 个不同测试通过，0 项失败。Windows 基础设施回归执行 232 项，剩余 8 项在独立原生 PostgreSQL 16.15 上真实执行。原生环境的两组定向模块共 14 项通过。临时 PostgreSQL 已停止。现有 PostgreSQL Run 的证据、健康、容器身份、启动时间、重启次数、网络、数据卷和挂载前后相同，挂载以目标排序后比较。历史证据和保护文件保持原样。

### 单独审批后执行

- 候选 Run 为 `ws01stc49521274349f7bf0002ab66`，Case ID 为 `case-a`、`case-b`。候选仅用于审批，当前未创建。启动前复核固定状态根、Docker Context、同名容器/网络/卷和秘密目录。通过现有 `prepare('postgres', 'desktop-linux', run=...)` 固定候选 ID，再走正式 `create-only` 和显式授权 `start`。预期项目名为 Run ID，网络和卷分别为 `<Run ID>_test_data` 和 `<Run ID>_test_postgres_data`。
- 使用已核对的本地 `postgres:16-alpine`，Image ID `sha256:4e6e670bb069649261c9c18031f0aded7bb249a5b6664ddec29c013a89310d50`。仅连接专用内部网络，使用全新命名数据卷。数据库 Bootstrap 走专用只读挂载，Provisioner 与 A/B 本次运行凭据分别交付。客户端只加入本轮网络，禁止端口映射、Docker Socket、Host Network 或额外数据挂载。
- 先部署并真实验证 Broker 的稳定发放、已认证独立 Runtime 交付、撤销墓碑和审计，再触发 Docker Create。管理连接还须绑定核验后的容器、集群 system identifier 和控制库 OID。当前 Broker 实例、真实 IPC 和密钥访问控制均未验证，当前不能直接启动此验收。
- A/B 分别只拥有本库 CONNECT、`app` USAGE、表读写和序列 USAGE。验证两向跨库 CONNECT `42501`、跨库 SQL `0A000`、错误密码 `28P01`、DDL `42501`、越权 GRANT `01007` 且实际权限未变化。验证两个 Runtime 凭据交叉读取失败、激活回执丢失、撤销中断、并发与重入。留存脱敏 Broker 审计、Case 阶段、SQLSTATE 和 Docker 资源元数据。
- 结束时关闭客户连接，按已登记 OID 先回收各 Case 的库和角色，再确认 Broker 撤销。未知会话或身份漂移时保留现场。仅在明确批准范围内停止并清理本轮精确登记容器、网络和卷。最终确认无 Case 资源、凭据不可读、无其他项目状态变化，以及现有 PostgreSQL Run 的完整保护快照。

## 15. WS01-02 Secret Broker 核心

`PARTIALLY_ACCEPTED`。项目负责人已批准 ADR 和核心实现。现已有 Windows 服务入口、Windows 令牌认证的 Named Pipe、SQLite Registry、AES-GCM、用户范围 DPAPI 和内存加载密钥的 mTLS。现有 PostgreSQL 凭据适配器通过两个传输接入。正式服务身份、安装、ACL 和网络未部署。[核心实现与部署范围](WS01-Secret-Broker-Core.md)

- Broker 新增 6 项通过，覆盖 SQLite 并行发放及墓碑、坏密文与缺密钥、实际 loopback mTLS A/B 验证与代次撤销、实际 Named Pipe 令牌验证、真实 DPAPI 跨普通用户进程解封及坏密钥拒绝。未以安装服务或操作系统重启替代普通进程证据。
- Windows 基础设施回归 246 项，238 通过、8 项由 WSL 原生 PostgreSQL 补验。原生定向模块 14 项通过，包含 8 项真实 SQL。合计 246 个不同测试通过、0 项失败。原生 PostgreSQL 测试实例已关闭。
- PostgreSQL Run `ws01ste487c4673abc380d9f3258c2` 保持 `RUN_READY` 和 `healthy`。容器 ID、启动时间、零重启、网络、卷、挂载和 Manifest SHA-256 与已有记录一致。
- 下一道关口为正式宿主机验收。安装、真实服务账户权限、系统重启、Docker TLS 可达性、目标进程的非 TTY 输入流绑定与真实凭据交付仍待授权及验证。WS01-03 尚未启动。

### Windows Host Acceptance 普通权限阶段

`PARTIALLY_ACCEPTED`。普通权限 SCM 查询返回 1060。独立临时 Windows 进程经强制退出后恢复同一凭据 ID，真实受限令牌的管道访问和 Registry 写入被拒绝。Registry 增加 DPAPI 保护的 NTFS 身份绑定，拒绝字节相同的文件替换。Windows 回归发现 247 项，239 通过、8 项原生 PostgreSQL 测试未执行、0 失败。现有 PostgreSQL Run 前后保持 `RUN_READY`、`healthy`，资源身份、启动时间、重启计数、挂载和 Manifest 哈希一致。正式服务虚拟账户、独立登录 SID 负例、服务重启及整机重启仍为 UNKNOWN。下一项待批准操作仅限 [Broker 定点安装和服务级宿主机验收](WS01-Secret-Broker-Host-Acceptance.md)，Windows 整机重启另行批准。

第二阶段预检已重新计算候选清单及全部 3,524 个文件的 SHA-256，全部一致。Windows 实测 SCM 1060、预期 SID 状态 Inactive、指定管道不存在、54947 未监听。PostgreSQL 保护快照与既有证据一致。本次只更新安装与恢复授权材料，保留上一轮回归结果，未提升权限、注册服务或重启系统。

首次正式安装为 `REAL_HOST_FAIL`。已批准的 UAC 会话退出码 40，Windows PowerShell 5.1 的 `sc` 别名遮蔽包装器，产生一个 System32 意外文件和已创建的专用父目录。独立 SCM 查询仍返回 1060。安装现场保留，普通权限回归已确认无冲突的原生 SCM 调用方式。服务级验收仍为 UNKNOWN。现有 PostgreSQL Run 的保护快照一致。后续仅在另行批准后对现场取证并恢复，整机重启继续等待服务级验收。详见[首次安装证据](WS01-Secret-Broker-Host-Acceptance.md#首次正式安装结果)。

FIX-011 确认正式代码树已完整发布，3,524 个文件与批准清单一致，代码 ACL 合规且数据父目录为空。FIX-012 普通权限预检与固定哈希启动器测试通过。SCM 仍返回 1060，未发起 UAC。定点续装的首启与服务级验收仍待批准，详见 [FIX-012 续装审批](WS01-Secret-Broker-Host-Acceptance.md#fix-012-续装审批)。

FIX-012 原启动器获批后在 UAC 前因 GZipStream 重载歧义退出，SCM 仍为 1060。修正版启动器通过无 UAC 压缩、解压与实际执行字节校验，等待新哈希授权。正式服务验收仍为 UNKNOWN。

FIX-012 GZip 修正版已获批执行一次，安装及首启为 `REAL_HOST_PASS`。Broker 服务保持 `RUNNING`，PID 18300，虚拟账户和 SID 类型符合预期。服务启动通过 Registry ACL、文件身份和 DPAPI 核验，独立普通权限证据确认管道、仅 loopback 监听及私有目录访问拒绝。Registry 数值 File ID、mTLS、撤销和跨进程恢复仍为 UNKNOWN。整机重启和 Docker Runtime 集成未进入。

FIX-013 正式接口为 `REAL_HOST_PASS`。21 项断言通过，0 失败。覆盖 Named Pipe 授权及受限令牌拒绝、有效和无效 mTLS、真实证书自然到期、A/B 凭据隔离及撤销。三个验收 Case 均通过正式接口撤销。定向回归 11/11 通过，独立于正式服务结果。Broker 保持 RUNNING，PID 18300。现有 PostgreSQL Run 的只读快照不变。SCM 启停句柄申请返回 Win32 5，正常和异常恢复及精确 Registry File ID 验证等待单独授权。

### WS01-02 一次性收尾进展

`PARTIALLY_ACCEPTED`。Windows 完整回归 247 项，239 通过、8 跳过、0 失败。独立 PostgreSQL 16.15 原生回归 14 项通过，补齐 8 项 Windows 跳过的真实 SQL。新增实际会话断言证明关闭数据库准入后新的登录被拒绝，已连接会话须由客户端排空，之后才能完成删除。Broker 保持运行，现有 PostgreSQL 容器及存储资源身份不变。

正式服务恢复、Registry 身份、Docker 可达性、受信 Runtime 交付、独立 V3 Run 及回收仍有未决门禁。Windows 整机重启与现有 PostgreSQL 连续运行保护冲突，须由负责人批准维护窗口及证据基线调整。本轮未触发 UAC 或创建 Docker 资源。详见[真实 SQL 证据和集中审批范围](WS01-PostgreSQL-Case-Acceptance.md)。

最终收尾准备继续推进。已新增固定候选 Run 的受信 stdin 交付入口、Linux Runtime 和 OCI 构建定义。Windows 完整回归发现 253 项，244 通过、9 跳过、0 失败。独立 PostgreSQL 16.15 环境执行 20 项通过，补齐 9 项真实 SQL，其中新增真实 mTLS 到 PostgreSQL 的连接用例。回归使用测试 Broker 或测试 Provider。正式 Broker 保持运行，既有 PostgreSQL Run 保护快照一致。Docker 镜像构建、内部网连通、部署与回收，正式 Broker 持久化恢复及整机重启均未执行。状态继续为 `PARTIALLY_ACCEPTED`。[集中审批和 Runtime 制品](WS01-PostgreSQL-Case-Acceptance.md#runtime-实现和本轮审批材料)

最终审批预检完成，仍为 `PARTIALLY_ACCEPTED`。Windows 完整回归 256 项，247 通过、9 跳过、0 失败。独立原生 PostgreSQL 16.15 回归 20 项通过，补齐全部 9 项跳过 SQL。恢复探针新增真实进程句柄读取及模拟终止断言，SQLite 隔离 fixture 新增 Backup API 和 WAL 墓碑验证。正式 Broker 的正常与异常恢复和 Docker 端到端操作均等待集中授权。同机备份的服务身份访问尚无现场证据。Windows 整机重启列为 DEFERRED。现有 PostgreSQL Run 快照及两个保护文件哈希一致。[最终集中授权清单](WS01-PostgreSQL-Case-Acceptance.md#最终验收准备与集中授权清单)

最终执行口径已修订。正式 Registry 隔离备份恢复、Windows 整机重启均为 `DEFERRED`，移交 WS-08。Broker 正常停启及异常恢复仍是必须通过的操作。新一轮现场核对确认 Broker、Docker Engine、固定状态根、现有 PostgreSQL Run 及保护文件基线一致。候选 Run 当前无已登记资源，既有 Broker Run 授权尚待只读核实，本次不得扩大授权。仍为 `PARTIALLY_ACCEPTED`，等待集中授权，所有当轮强制项完成后提交 `PENDING_ACCEPTANCE`。

最新 Docker 联合验收仍为 `PARTIALLY_ACCEPTED`。已采纳负责人提供的正式 Broker 正常、异常恢复及撤销墓碑 PASS 证据，并核对现场 PID 37416。Runtime OCI 构建和 PostgreSQL V3 Create Only 通过。内部网的 `host.docker.internal` DNS 返回 -3，Engine host-gateway 对照到 192.168.65.254 返回 ENETUNREACH 101，因此 TLS 和正式交付 BLOCKED。三个测试容器、网络、卷和 Bootstrap 文件已定点回收。现有保护 Run 无变化。Windows 247 通过、9 跳过、0 失败，原生 PostgreSQL 20 通过，补齐 9 项。未进入 WS01-03。[实际执行证据](WS01-PostgreSQL-Case-Acceptance.md#最终-docker-联合验收执行结果)

Docker 网络门禁已解除，状态仍为 `PARTIALLY_ACCEPTED`。实际验证 Runtime 私网的固定 TCP 路径、无默认路由、数据库网络对照不可访问、正式 Broker mTLS 及 SAN/撤销拒绝。没有 Windows UAC、监听扩展或 grants 变更。所有探测资源已定点回收，现有 PostgreSQL Run 不变。正式 A/B 仍缺可创建且已获 Broker 授权的 Docker Run，历史候选 Run 已回收，不可复用。未进入 WS01-03。[网络复验和后续阻断](WS01-PostgreSQL-Case-Acceptance.md#runtime-到-broker-的网络门禁复验)

已收到新 Run `ws01st7b2cfa0d90f8480ba130f717`，普通权限冲突预检通过，受信入口已改为该固定 Run，定向回归 10/10。Broker 启动时一次性读取 grants。仅新增精确授权并正常加载配置的固定哈希脚本已准备，等待一次 UAC 审批。尚无正式 grants 或候选 Docker 状态变动。见[新 Run 精确授权审批](WS01-PostgreSQL-Case-Acceptance.md#新-run-精确授权审批)。

固定授权脚本已按匹配哈希执行一次 UAC，在 PRECHECK 返回 Win32 5 后停止，未发布 grant 或重启服务。正式 Broker 和现有 PostgreSQL Run 的只读快照一致。候选 Run 尚未创建。WS01-02 保持 `PARTIALLY_ACCEPTED`，A/B 联合验收等待解决正式授权前置检查，未进入 WS01-03。

Broker 自主管理 Grant 的源码与隔离测试已完成。新增操作仅接受固定 Provisioner SID 和指定新 Run，并由服务自己的身份原子发布授权。Windows 临时 NTFS、真实隔离 Named Pipe、独立 Broker 进程重启和模拟异常测试通过。尚未更新已安装的 Broker 制品或发起正式 Grant，正式部署和后续 A/B 仍需授权。

2026-12-06，WS01-02 仍为 `PARTIALLY_ACCEPTED`。固定 Run `ws01st7b2cfa0d90f8480ba130f717` 已通过真实 Docker V3 Create Only 和 Case A 无凭据 TCP 探测。已恢复稳定版的正式 Broker 在已认证 Named Pipe 上拒绝该 Run 的 `reserve` 请求。磁盘 grant 是否曾发布仍为 `UNKNOWN`。候选 PostgreSQL 保持 `created`，未创建 Case 数据库、签发证书或交付凭据，保留已登记的现场资源。受保护 PostgreSQL Run 前后快照一致。Windows 回归 248 通过、5 错误、9 跳过，错误源于历史 Grant 测试仍引用已回退的接口。待精确 Run 授权生效后继续真实 A/B 验收，未进入 WS01-03。[现场证据](WS01-PostgreSQL-Case-Acceptance.md#2026-12-06-固定-run-实际验收)

2026-12-06，精确 Grant 的 Broker 自主管理候选版已在 Windows 隔离环境验证。Windows 全量回归 254 通过、0 失败、9 跳过，恢复了五项历史 Grant 测试。固定 Run 的 V3 封存 Compose 配置通过只读核验，候选 PostgreSQL 仍为 `created`。生产 Broker 仍为原 PID 32368，正式制品、Registry 及 grants 没有变更。升级候选和固定哈希部署链等待一次 UAC 审批，WS01-02 仍为 `PARTIALLY_ACCEPTED`。[定点部署审批](WS01-PostgreSQL-Case-Acceptance.md#正式-grant-定点部署审批)

2026-12-06，负责人决定 PostgreSQL 验收使用本地 Provisioner 与只读凭据文件。固定候选 Run 已通过 V3 启动，真实 Docker A/B 的独立认证、读写、双向跨库拒绝、角色权限限制、会话排空和数据库角色回收通过。两份本轮凭据文件及六个新增临时容器已按登记身份删除。候选 PostgreSQL 和此前已有资源按要求保留。完整 Windows 回归 261 通过、0 失败、9 跳过，原生 PostgreSQL 26 项通过。WS01-02 保持 `PARTIALLY_ACCEPTED`，本地 Provisioner 的持久身份绑定和独立异常中断恢复、正式应用启动路径接入以及全部候选资源的回收仍未形成完整验收证据。[本地 Provisioner 实际结果](WS01-PostgreSQL-Case-Acceptance.md#本地-provisioner-真实-docker-验收)

2026-12-06，WS01-02-A 仍未完成。固定候选 V3 Run 的 Manifest、完整 Docker 身份与运行配置、NTFS 凭据 ACL 和 File ID 已真实核验。新增宿主入口持有 Run 锁及文件句柄，复核资源与凭据内容，独立测试 Case 经入口完成 Provision、Cleanup 和重复 Cleanup。新增本地受保护凭据 HMAC 身份记录并实际重入。真实 Docker PostgreSQL 中，九阶段共 20 个进程终止点及活动会话中断均使用新进程恢复，角色删除恢复过程中连续两次中断后也通过。完整宿主入口的进程被终止后可能留下原有独占锁，现有锁没有足够的所有者与进程身份来自动识别为可安全清除的过期锁。上述真实进程矩阵使用直接调用 Case 状态机的隔离测试入口，不能作为完整宿主入口被终止后的自动恢复证据。WS01-02 保持 `PARTIALLY_ACCEPTED`。[WS01-02-A 实际结果](WS01-PostgreSQL-Case-Acceptance.md#ws01-02-a-实际结果)

2026-12-06，WS01-02-A 本地宿主入口已接入 Runtime 凭据只读挂载。真实 Docker Case `deliver6c1a2b` 的 Runtime 身份校验通过，只读文件写入返回 errno 30，容器内没有管理员凭据或 Docker socket，撤销后重试连接失败。真实 NTFS 凭据文件替换被身份绑定检查拒绝。测试 Case 资源和本轮辅助容器已按身份回收，候选 PostgreSQL 和历史探测资源保留。宿主进程崩溃后的锁及存活辅助容器协调仍未实现，WS01-02-A 与 WS01-02 均保持 `PARTIALLY_ACCEPTED`。[Runtime 交付与阻断](WS01-PostgreSQL-Case-Acceptance.md#ws01-02-a-runtime-交付复验)

2026-12-06，WS01-02-A 宿主崩溃恢复仍未完成。独立 Windows 临时文件实验确认持锁进程被终止后内核字节范围锁可重新获取，正式入口尚未接入。隔离 Broker 测试已改为通知子进程正常退出并等待句柄释放，未改正式 Broker。待解决容器创建意图、容器身份登记及锁与容器的共同恢复。[实际证据](WS01-PostgreSQL-Case-Acceptance.md#宿主崩溃恢复最终验收检查)

2026-12-06，宿主入口已接入 Windows `DELETE_ON_CLOSE` 锁句柄，保留既有 Run 锁文件名称以兼容生命周期互斥。固定 Run 上实际终止独立持锁进程后锁文件消失，新进程成功获取并释放锁。发现已有未处理 Provisioner 或 Runtime 辅助容器时拒绝新的创建。容器创建意图和身份的持久登记与自动恢复仍未实现，WS01-02-A 保持 `PARTIALLY_ACCEPTED`。

2026-12-06 09:12（UTC+8），只读复核发现固定候选 PostgreSQL 和受保护 PostgreSQL 容器均为 `exited`，退出码 255，退出时间分别为 09:05:41.875782 和 09:05:41.875799。受保护容器启动时间与重启次数仍为原值，两个 Manifest SHA-256 未变。Windows 报告最近启动时间为 09:04:27，正式 Broker 当前为 STOPPED、状态码 1077。容器退出原因未确认，本轮未触发系统重启，也未停止或启动这些资源。根据保护边界，停止相关 Docker 变更并保留现场，等待负责人处理。

2026-12-06，宿主恢复继续实施。新增每 Run 的受保护创建意图，记录执行批次、Run、Case、操作及容器创建后的完整 ID，容器标签同时绑定批次。未知意图或遗留容器阻止新建。当前还没有安全接管或恢复入口，意图未完成时须保留现场。Docker Desktop Engine 可访问，但候选和受保护 PostgreSQL 容器仍为 `exited`，真实 Docker 恢复矩阵等待现场恢复和授权。WS01-02-A 仍为 `PARTIALLY_ACCEPTED`。

2026-12-06，负责人授权后，核验 Engine、两个 Run 的 Manifest、容器、镜像、网络、卷及挂载，按完整容器 ID 启动两个 PostgreSQL，均恢复 `running healthy`。受保护容器启动时间因此更新为 `2026-12-06T01:32:51.110221920Z`，重启计数为 0，原 Manifest 哈希未变。本地入口新增 `--recover`，能够在匹配意图、唯一批次标签、完整容器身份和配置时恢复已创建、运行中或已退出的辅助容器。真实宿主在 Create 后、登记前被强制终止，新进程找回原容器并成功完成 Case Provision 和 Cleanup。创建意图存在但无容器、容器删除后意图尚未清理等不确定窗口仍失败关闭，完整宿主故障矩阵尚未通过，WS01-02-A 仍为 `PARTIALLY_ACCEPTED`。

2026-12-06，WS01-02-A 补充了一次真实宿主运行中断：新进程找回同一运行中辅助容器，Case 成功 Provision 并 Cleanup，数据库和角色独立查询均不存在，测试凭据文件已按句柄身份清理。Windows 完整回归 270 通过、0 失败、9 跳过；PostgreSQL 定向回归 26 通过、0 失败、9 跳过。Cleanup 多阶段中断、恢复再次中断及异常状态真实矩阵尚未验证，辅助容器删除后意图未清除仍失败关闭。WS01-02-A 与 WS01-02 保持 `PARTIALLY_ACCEPTED`，不进入 WS01-03。[证据](WS01-PostgreSQL-Case-Acceptance.md#2026-12-06-宿主运行中断补充证据)

2026-12-06，WS01-02-A 增加辅助容器删除前的非秘密完成回执；真实 Docker PostgreSQL 已验证删除前、删除后及恢复再次中断，新进程可继续且重复 Cleanup 通过。另完成真实 Runtime 身份检查。Windows 回归 271 通过、0 失败、9 跳过；PostgreSQL 定向 27 通过、0 失败、9 跳过。缺少回执、身份不符、Engine 不可访问的真实独立进程负例及其余完整故障矩阵、原生 PostgreSQL 全量回归仍待验证，WS01-02-A 和 WS01-02 继续为 `PARTIALLY_ACCEPTED`。[实际证据](WS01-PostgreSQL-Case-Acceptance.md#2026-12-06-容器删除与-intent-收尾恢复)

2026-12-06，WS-01 增加后端显式 Case 数据库连接模式：使用每 Case 只读凭据，核验当前数据库、Runtime Role 及 OID；部分或错误身份拒绝，WS-01 模式不回退普通 `DATABASE_URL`。真实 Docker PostgreSQL 独立 Case 的应用连接模块检查和精确清理通过，完整 FastAPI/SQLAlchemy 容器接线尚未完成实测。Redis、Qdrant、OpenSearch、MinIO 的完整 Case 隔离仍未验收，WS-01 保持 `PARTIALLY_ACCEPTED`。[证据](WS01-PostgreSQL-Case-Acceptance.md#2026-12-06-应用-case-连接入口补充)

2026-12-06，应用 Case 连接模块在第二个真实 Docker PostgreSQL 测试 Case 上完成正确身份连接及错误数据库 OID、角色 OID 拒绝；测试数据库、角色、容器和凭据已回收。Windows 基础设施回归 276 通过、0 失败、9 跳过。正式 FastAPI/SQLAlchemy Docker 端到端、WS01-02-A 完整恢复负例和另外四类服务的 Case 隔离仍未完成，WS-01 为 `PARTIALLY_ACCEPTED`。

2026-12-06，真实 Docker 独立 PostgreSQL Case 上已通过 FastAPI 健康接口至 SQLAlchemy 和受限 Runtime Role 的连接；测试数据库、角色、容器和凭据经核验回收。另在独立 Redis 测试网络与专用卷中验证两套独立 ACL 对自身 key 的读写、跨 Case key 读写拒绝、各自频道发布/订阅及跨 Case 频道拒绝，测试资源已独立确认回收。Redis ACL 此轮为隔离探针配置，尚未接入正式 V3 Case 生命周期；Qdrant、OpenSearch、MinIO、完整异常恢复与业务集成仍未验收。WS-01 保持 `PARTIALLY_ACCEPTED`。

Redis 实测 Run `ws01stf1c2be999100913127edf144` 的专用网络 ID `fc1b92077754fc195263513374a6a205c6b0b945e69d7890f90d777bc7b47d47`，测试服务器与两个 Case 客户端已按 ID 回收，网络、卷和受保护临时文件独立查询均不存在；此证据不证明所有命令、并发、异常恢复及正式生命周期集成。

2026-12-06，独立 Qdrant 1.12.6 测试 Run `ws01sta4a86552ee20dcbc7f1d365b` 使用专用内部网络和卷，分别签发两个仅限对应 Collection 的短期 JWT；A/B 各自读写通过，跨 Collection 读写、越权创建 Collection 及错误密钥被拒绝。容器、网络、卷和受保护临时文件已定点回收，独立查询无残留。该隔离探针尚未接入正式 V3 Case 生命周期，不代表 Qdrant 全部异常恢复、并发及业务集成已验收。Redis、Qdrant 此轮结果均为独立真实 Docker 验证，WS-01 仍为 `PARTIALLY_ACCEPTED`。

2026-12-06，MinIO 独立 Docker Run `ws01st35ee0df284533cb78eb9111b` 使用专用内部网络和卷，为 A/B 创建非 Root 客户端及独立 Bucket Policy。两个客户端分别完成自身对象读写，双向跨 Bucket 读取和写入返回拒绝。凭据通过受保护文件和非 TTY stdin 交付，未将密码作为容器环境或命令参数；网络 ID `64edfbb1be1090f2a41f914cab0cb16a76cb4b9e5ab3e5c6db2be64fd8b76992`，测试容器、网络、卷及临时文件均已按身份清理并独立查询无残留。首次探针因镜像隐式匿名卷及缺少 grep 被安全检查中止，已按资源身份回收现场并修正探针。该结果不代表正式 Case 生命周期、并发和异常恢复验收。

2026-12-06，独立 OpenSearch 2.11.1 测试 Run `ws01st3fa0404e6e78e8c4f84b8077` 通过证书认证和私有内部网络验证 A/B 索引隔离：两个 Case 各自写入和读取成功，双向跨索引读取和写入均返回 403。索引由管理身份预先创建严格映射；Runtime 仅获本索引读写及写入所需 bulk 权限。容器、网络 `ce07116b163f31465b10a3c9346d039c58ee8cf3b9e2e3133c0eea942b4790ea`、专用卷和证书文件按身份回收，独立查询无残留。此前探针因 bulk 及动态映射权限不符而返回 403：定位后仅在专用测试实例配置必要 bulk 权限并由管理身份建立映射，未授予 Runtime 映射修改权限。该结果不等同于正式 V3 Case 接入、并发、恢复和业务集成验收。

2026-12-06，本轮 Windows 基础设施回归 285 项中 276 通过、0 失败、9 跳过；跳过的真实 PostgreSQL 原生 SQL 未计为通过。新增 MinIO、OpenSearch 探针已完成独立真实 A/B 正负权限检查及定点清理，但 Redis/Qdrant 等正式 Case 生命周期接入、PostgreSQL 剩余宿主故障矩阵、五类服务业务集成及最终回归尚未完成；现存 PostgreSQL 候选 Run 按继续验收需要保留。WS-01 继续为 `PARTIALLY_ACCEPTED`。

2026-12-06，新增真实 PostgreSQL 宿主负向故障 Case `missing2a451f43ad`：持久化创建意图后、Docker Create 前强制终止独立宿主进程；新进程返回 `HELPER_RECOVERY_UNKNOWN`，未推断成功。经固定 Run 身份复核及独立 SQL 查询，数据库、角色和 Case 登记均不存在；已对本次已知 Intent 和凭据按文件身份清理。该验证不覆盖容器身份被替换、Docker Engine 不可访问或其余恢复矩阵。

2026-12-06，真实 Docker PostgreSQL 独立 Case `missing2a451f43ad` 在创建意图后、Docker Create 前强制终止宿主，新进程按预期返回 `HELPER_RECOVERY_UNKNOWN`；独立 SQL 确认数据库、角色和 Case 记录均不存在，已知意图与凭据经身份核验回收。另在独立 Qdrant Run `ws01st36ec128b6218a5aadbdaf142` 测试 Collection 授权及 `value_exists` 撤销：撤销 A 后 A 的原 Token 被拒绝，B 仍可访问。网络、卷、容器和临时文件已独立核验回收。该 Qdrant 撤销仅是独立探针证据，尚未接入 V3 Case 生命周期；同一 Case 重新发放新一代授权时旧 Token 是否继续失效尚未验证。

2026-12-06，独立 Qdrant Run `ws01stc0af1187f4b6eff89ddd0d97` 补充授权代次验证：A、B 各自可访问，仅撤销 A 后旧 A Token 拒绝而 B 不受影响；给 A 签发新代次并重新激活后，旧 A Token 仍拒绝、新 A Token 与 B Token 可访问。按完整身份回收所有本轮容器、网络、卷及临时凭据，独立查询无残留。此为真实 Docker 专项探针，尚未接入 V3 正式 Case 生命周期，不代表异常中断和并发验收完成。本轮 Windows 基础设施回归 285 项，276 通过、0 失败、9 跳过。

2026-12-06，新增 Qdrant Case 身份与授权代次合同 `infra/test-safety/qdrant_case_identity.py`：限制 Run、Case、代次、签名密钥长度与有效期，Case Collection 与登记 Collection 名称不冲突，并使用精确 Collection 范围和 generation 条件签发短期 JWT。独立单元测试 3 项通过；真实 Docker Run `ws01stc4f5557d049711456a62e09b` 使用该合同完成 A/B 权限隔离、仅撤销 A、A 新代次签发后旧 Token 继续拒绝及 B 不受影响；容器、网络、卷和临时凭据已按身份回收并独立检查无残留。此模块只生成身份和 Token，不负责 V3 资源创建、持久化、撤销或回收，不得当作正式生命周期接入完成。WS-01 仍为 `PARTIALLY_ACCEPTED`。

2026-12-06，新增 Redis Case 身份及 ACL 生成合同 `infra/test-safety/redis_case_identity.py`，将用户、key 前缀和频道前缀绑定到精确 Run/Case，拒绝通配符身份，仅允许明确列出的测试命令。隔离单元测试 2 项通过。真实 Docker Run `ws01st110aca99dac51997bf0d5ae5` 使用该合同通过 A/B 双向 key 和频道隔离，并经可信测试 Provisioner 验证撤销 A、终止 A 的已建立会话、拒绝 A 重新认证，同时 B 保持可用；所有本轮容器、网络、卷与凭据独立查询无残留。该代码和结果仍为专项合同与探针，尚未接入 V3 正式 Case 生命周期，不能视为完整 WS-01 验收。

2026-12-06，本轮新增 Qdrant 与 Redis 的 Run/Case 身份及授权合同，分别在独立真实 Docker 环境复验隔离和撤销；Redis 还验证撤销 A 后关闭其已建立连接并拒绝重新认证，B 保持可用。Windows 基础设施回归共 290 项，281 通过、0 失败、9 跳过。两项合同尚未接入正式 V3 Case 生命周期：Qdrant 密钥/代次登记、Redis 授权管理、五类服务统一回收、PostgreSQL 其余异常矩阵及业务集成仍未完成；WS-01 保持 `PARTIALLY_ACCEPTED`。
### WS01-FINAL-01 续作记录

状态：`IN_PROGRESS`。核对 HEAD `8848b24` 时，Redis Case 实现依赖未跟踪的 `redis_case_identity.py` 和 `gate.py`。本轮在 Redis 适配器增加 Runtime 用户名核对及限定前缀读写，ACL 增加 `ACL WHOAMI` 子命令；对应 Mock 测试通过。该实现尚未接入统一 V3 Case 入口，目标实例身份校验仍由调用者提供，不能作为正式隔离验收。五服务统一入口、真实 A/B、持久化恢复、并发和清理验收仍未完成，历史专项探针不能替代正式入口证据。

Windows 使用现有 `.venv-ws01` 执行基础设施回归：293 项中 284 项通过、9 项跳过、0 项失败；日志为工作区 `ws01-final-01-regression.log`。系统 Python 的首次运行因缺少 asyncpg 等问题失败，不能计为通过。本轮未执行正式入口 Docker 集成验收。

### WS01-FINAL-02 续作记录

状态为 `IN_PROGRESS`。Redis 已通过正式 `lifecycle.py case` 入口完成真实 Docker A/B 读写、跨 Case 拒绝、撤销后旧凭据认证失败、重新授权、重复清理及三处宿主进程终止后的恢复。测试 Run 资源及凭据已回收，详见 [WS-01 执行记录](workstreams/WS-01-INFRASTRUCTURE.md#ws01-final-02-执行记录)。Windows 基础设施回归 284 通过、9 跳过、0 失败，日志为 `ws01-final-02-regression.log`。其余四种服务正式接入及完整故障矩阵仍待完成。

### WS01-FINAL-03 续作记录

状态为 `IN_PROGRESS`。Qdrant 接入正式 V3 Case 入口，在新 Docker Run 上完成 A/B 双向隔离、持久化授权、未过期旧 JWT 即时撤销、换代后旧 JWT 拒绝，以及 12 个独立宿主进程终止点的恢复和重复执行。8 组 Case 均已清理，独立查询确认 Collection 列表为空，Docker 资源和测试凭据均已回收。定向自动化测试 119 项通过。PostgreSQL、OpenSearch 与 MinIO 尚未接入统一入口，Redis 三项遗留保持登记。[WS-01 执行与证据记录](workstreams/WS-01-INFRASTRUCTURE.md#ws01-final-03-执行记录)

### WS01-FINAL-04 续作记录

状态为 `IN_PROGRESS`。OpenSearch 已在新 Docker Run 上通过正式 V3 Case A/B 隔离、管理权限拒绝、撤销和证书换代，以及 12 个独立进程终止点的恢复验证。八个 Case 的 Index、Role、Role Mapping 与凭据经独立核验已回收，测试 Docker 资源与引导材料均无残留。127 项定向回归重试通过，新增的激活失败回滚测试亦通过。[WS-01 执行与证据记录](workstreams/WS-01-INFRASTRUCTURE.md#ws01-final-04-执行记录)

### WS01-FINAL-05 续作记录

状态为 `IN_PROGRESS`。MinIO 正式 V3 Case 入口通过真实 Docker 非 Root A/B 隔离、Bucket 和 Policy 绑定、凭据撤销及换代、14 个宿主进程终止点和同一服务容器重启恢复验证。十组 Case 和本轮 Docker 资源、凭据均独立核验无残留。113 项定向测试通过。PostgreSQL 接入与其余服务此前的遗留验证继续登记。[WS-01 执行与证据记录](workstreams/WS-01-INFRASTRUCTURE.md#ws01-final-05-执行记录)

### WS01-FINAL-06 续作记录

状态为 `IN_PROGRESS`。PostgreSQL 使用显式登记的新建本地测试 Run 接入正式 V3 Case 入口，复用既有 SQL 状态机及只读凭据。真实 Docker 验证 A/B、错误身份、撤销正在读写的会话、旧密码拒绝和换代，19 个宿主进程终止点以及同一服务容器重启均取得证据。本轮两个测试 Run 的数据库、角色、会话和 Docker 资源经独立核验回收，定向回归 138 项通过。Redis、Qdrant 和 OpenSearch 遗留项与五服务统一回归仍待收尾。[WS-01 执行与证据记录](workstreams/WS-01-INFRASTRUCTURE.md#ws01-final-06-执行记录)

### WS01-FINAL-07 续作记录

状态为 `IN_PROGRESS`。正式 V3 入口取得 Redis 活动会话撤销、凭据轮换及服务重启，Qdrant 待激活 JWT 实际过期及服务重启，OpenSearch 服务重启及 Docker 已启动但 Security Plugin 尚未导入时的 Run 引导恢复，以及 PostgreSQL 数据库与已登记辅助进程同时强制退出后的恢复证据。已核验本轮测试资源清理。Windows 定向回归 177 项通过，9 项原生 PostgreSQL 测试跳过。OpenSearch 的 Security Plugin 导入内部结果不确定时仍保留现场待复核。MinIO 保留既有证据，五服务统一回归留在 FINAL-08。[WS-01 执行与证据记录](workstreams/WS-01-INFRASTRUCTURE.md#ws01-final-07-执行记录)


### WS01-FINAL-07-R1 续作记录

OpenSearch Security Plugin 引导中断的真实 Docker 验证已补齐。完整导入允许补写回执，证明索引缺失才允许重试，导入仍运行或配置部分写入时保留失败关闭。FINAL-07 登记场景的阶段验证已完成。WS-01 保持 `IN_PROGRESS`，下一阶段为 FINAL-08 五服务统一回归。[WS-01 证据记录](workstreams/WS-01-INFRASTRUCTURE.md#ws01-final-07-r1-opensearch-引导恢复)

### WS01-FINAL-08 五服务统一 V3 验收

WS-01 状态为 `PENDING_ACCEPTANCE`。五类服务通过同一个正式 V3 Run 的 A/B 双向隔离、授权与换代、并发保护，以及创建、换代、清理中断后的真实 Docker 恢复。最终独立复查本轮 25 个组件的容器、辅助容器、网络、卷和凭据均无残留。自动化回归共 308 项，299 通过、9 项原生 socket 测试跳过、0 失败、0 错误。等待负责人审查。[WS-01 验收证据](workstreams/WS-01-INFRASTRUCTURE.md#ws01-final-08-五服务统一-v3-case-验证)

### WS01-FINAL-08-R1 技术审查阻断项修复

WS-01 重新提交 `PENDING_ACCEPTANCE`。父子 Run 引导中断、旧 PostgreSQL 宿主入口拒绝父组件，以及 PostgreSQL 换代父回执丢失后的三 OID 核验均取得真实 Docker 证据。175 项定向与共享合同测试通过，独立复查 11 个测试组件无资源或凭据残留。已清理 Run 的 `RUN_READY` 只表示历史启动核验，在线状态以独立资源查询为准。等待负责人复审。[WS-01 复验证据](workstreams/WS-01-INFRASTRUCTURE.md#ws01-final-08-r1-技术审查阻断项修复)
