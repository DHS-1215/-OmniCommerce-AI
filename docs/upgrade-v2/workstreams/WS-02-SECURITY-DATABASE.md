# WS-02 Security 与 Database

负责人已正式批准 **WS-02 = ACCEPTED**，认可正式交付 Commit `b578efc893204c502d1547b14c3ac797cb7fe914` 及最终交接包。WS-02 不再安排新增技术开发；后续事项按既定责任矩阵推进。WS02-04-04-01、05-03、05-04 为 ACCEPTED，05-01 为 READY_FOR_DESIGN，05-02 为 PROPOSED，05-05 为 ASSESSMENT_COMPLETED。代码层共享池竞争 CLOSED。生产全局连接预算 OPEN / NOT VERIFIED，责任归 WS-08，接收 HANDOFF_PENDING。转人工修复 TRANSFERRED_TO_WS05 / PENDING_WS05_ACCEPTANCE。 [正式裁定与移交](WS02-POOL-CONTENTION-CLOSEOUT.md#总控最终裁定)与[交付清单](WS02-FINAL-DELIVERY-MANIFEST.md)。

下列日期性记录保留原阶段状态，以本页负责人正式验收为当前口径。

以下日期性双池阻断条目为历史记录。

| 可识别子项 | 最终核验状态 |
| --- | --- |
| WS02-02、WS02-03-02、WS02-04-02、WS02-04-03-02 | ACCEPTED，见下方正式验收记录 |
| WS02-04-04-01 | ACCEPTED，总控本轮批准双池技术成果，历史整改及验证状态照录 |
| WS02-04-04-02（P1-01、P1-02） | ACCEPTED / CLOSED |
| WS02-05-01 | READY_FOR_DESIGN，总控本轮裁定 |
| WS02-05-02 | PROPOSED，总控本轮裁定 |
| WS02-05-03、WS02-05-04 | ACCEPTED，原验收记录及 NOT VERIFIED 边界保留 |
| WS02-05-05 | ASSESSMENT_COMPLETED，责任矩阵已裁定，接收回执待确认 |

历史状态同步曾按会话基线将 05-01、05-02 列为 ACCEPTED。本轮以总控裁定更正当前状态。04-04-01 的 ACCEPTED 自本轮裁定生效，保留历史整改与 PostgreSQL 验证记录。

2026-12-18：WS-02 专属 PostgreSQL 双池验收与正式 Cleanup 已完成，真实执行结果可提交负责人验收。生产全局连接预算仍为 NOT VERIFIED，共享连接池竞争 P1 保持 OPEN，WS-02 保持 IN_PROGRESS。 [双池验收与清理记录](WS02-POOL-CONTENTION-CLOSEOUT.md)。

2026-12-18：双池专属 Case 已创建，容器退出后正式核验拒绝；真实双池矩阵和清理未完成，P1 仍 OPEN。见 [双池收尾记录](WS02-POOL-CONTENTION-CLOSEOUT.md)。

2026-12-17：双池最终 PostgreSQL 验收 **BLOCKED**，本次未创建专属 Run/Case；共享连接池竞争 P1 仍 OPEN。执行前核验及缺口见 [双池收尾记录](WS02-POOL-CONTENTION-CLOSEOUT.md)。

## WS02-05-04 正式验收（2026-12-17）

负责人正式批准 **ACCEPTED**，并接受 [执行记录](WS02-05-04-EXECUTION.md) 的 NOT VERIFIED 与残余风险；此决定不将未验证项目标为 PASS。WS02-05-05 的其他写入口[评估](WS02-05-05-WRITE-ENTRY-ASSESSMENT.md)已形成，等待审查；[共享连接池竞争 P1](WS02-POOL-CONTENTION-CLOSEOUT.md) 仍开放。WS-02 整体保持 IN_PROGRESS；下方旧进度描述为历史记录。

WS02-05-03 已由负责人正式批准为 **ACCEPTED**；四入口幂等接入及无数据库证据见 [实施记录](WS02-05-03-IMPLEMENTATION.md)。当前验收代码尚未提交，未指定验收 Commit；WS-02 整体仍为 IN_PROGRESS，下一项为 [WS02-05-04](WS02-05-04-TEST-DESIGN.md)。

更新日期：2026-12-16。工作组整体状态为 IN_PROGRESS。WS02-04-04-02 的 P1-01、P1-02 已正式验收，任务整体为 ACCEPTED / CLOSED；WS02-05-03 已正式验收，下一项为 WS02-05-04。下方原有规划和基线作为历史背景保留，当前交付见验收记录。事实证据分级见 [基线报告](../BASELINE_REPORT.md)，统一约束见 [开发规范](../DEVELOPMENT_RULES.md)，依赖见 [工作组索引](README.md)。

## WS02-05-03 正式验收

负责人已批准 WS02-05-03 为 ACCEPTED，独立代码审查结论为 READY_FOR_OWNER_ACCEPTANCE；本次同步日期为 2026-12-16，验收实现仍为未提交工作区内容，未指定验收 Commit。交付包括工单与售后 HTTP / Agent 四入口的统一幂等事务接入，以及同 Key 恢复和三态传播。无数据库联合回归 305 项通过；实施记录及历史状态、测试证据和 P2 继续保留。真实 PostgreSQL 唯一键竞争、提交断连、UNKNOWN 恢复和连接归还仍为 NOT VERIFIED，由 WS02-05-04 在专属 Case 获单独授权后验证。共享连接池竞争 P1、`manual_handoff` 兼容问题、系统范围 Task 取消 P2 及其他历史未验证事项继续跟踪。

## WS02-04-04-02 正式验收与关账

负责人已批准 P1-02 为 ACCEPTED、WS02-04-04-02 整体为 ACCEPTED / CLOSED；独立审查结论为 READY_FOR_OWNER_ACCEPTANCE。P1-01 继续为 ACCEPTED。P1-02 交付包括 Tool 事务提交三态、异常与审计传播、客服 Agent 部分成功和请求级错误响应状态；此次同步于 2026-12-16，相关工作区代码尚未提交，未指定 P1-02 验收 Commit。[历史交付与测试记录](WS02-04-04-02-DELIVERY.md)继续保留。

WS-02 整体仍为 IN_PROGRESS，下一阶段为 WS02-05 Idempotency & Database。真实 PostgreSQL 提交边界、网络断连和连接归还尚未验证；共享连接池竞争 P1、普通转人工 `manual_handoff` 类别兼容问题、系统范围 Task 取消 P2 和后续跨请求幂等继续独立跟踪。真实 PostgreSQL 聚合及其他既有未验证事项亦继续保留。

## WS02-04-04-02 P1-01 正式验收与后续任务

项目负责人于 2026-12-15 正式批准 P1-01 为 ACCEPTED，最终验收 Commit 为 `7a2b37d53e52e666df55c28069cf5cbcfcce8e4f`。最新定向修复的独立审查结论为 READY_FOR_OWNER_ACCEPTANCE。交付涉及 Agent 终态、Evaluation 状态与指标、无法判定和跳过统计、评测期望校验，以及无有效评分时的最佳目标空值处理。[交付记录](WS02-04-04-02-DELIVERY.md#p1-01-正式验收)保留历史执行与测试证据。

P1-01 验收时 WS02-04-04-02 整体和 WS-02 整体均为 IN_PROGRESS，下一项为 P1-02。后续正式关账见上方记录；连接池竞争 P1、Task 取消 P2、真实 PostgreSQL 聚合验证、历史数据库及仓库外扩展字段兼容性仍未关闭。

## WS02-04-03-02 正式验收与后续任务

项目负责人于 2026-12-14 正式批准 SSE Session Lifecycle 为 ACCEPTED，最终 Commit 为 `acafdaacb30c38053aa543d317989da615369bb1`，Parent 为 `5820f675f38820a0bd9a351998779c662f723ff2`。交付包括 Provider 清理异常保护、资源退出期间直接 Task.cancel() 与连续取消处理，以及独立日志事务合同的保留。

验收记录包括 82 项无数据库回归、T1-T6 故障注入及此前 17 项隔离 PostgreSQL 验证。真实网络清理无限等待仍为 NOT VERIFIED，不作为本次验收阻断项。[历史交付报告](WS02-04-03-02-DELIVERY.md)保留交付时的 PENDING_REVIEW 状态。该验收时下一项为 WS02-04-04；WS-02 整体仍为 IN_PROGRESS。

## WS02-04-02 正式验收与后续任务

项目负责人于 2026-12-13 正式批准 WS02-04-02 ModelCallLog 与 Knowledge 入库事务边界修复为 ACCEPTED。最终验收 Commit 为 `9292a21b304e8fbd06d7cc4c134c20e13fdf92f9`，Parent 为 `4497e84c4969fd5c2c81d45fe94d70ad0c6d5d2e`。工作组整体仍为 IN_PROGRESS。

已交付 ModelCallLog 独立事务、Knowledge 入库事务所有权和 WS-01 Case-aware Session Factory。已完成真实隔离 PostgreSQL 的身份、日志与业务事务隔离验证，以及正式 Case Cleanup 和独立残留核验。[历史交付报告](WS02-04-02-DELIVERY.md)保留交付时的 PENDING_REVIEW 状态和原有测试证据，正式验收以本记录为准。

该验收时下一阶段为 WS02-04-03 SSE Session Lifecycle；其后续验收见上方记录。WS02-04-04 Agent / Evaluation Transaction Contract 和 WS02-05 Idempotency & Database 均未标记完成。原有 P2、NOT VERIFIED 和延期事项继续保留。

## WS02-03-02 正式验收与后续任务

项目负责人于 2026-12-13 正式批准 WS02-03-02 统一资源授权与 KnowledgeDocument ACL 为 ACCEPTED，验收 Commit 为 `c70ea0ee25f02a69384b4ee24b0af14793e38551`。工作组整体仍为 IN_PROGRESS。

已交付可信 AuthorizationContext、统一资源授权合同、ACL v1 与历史空 ACL 兼容、KnowledgeDocument 授权以及 KnowledgeChunk 继承父文档授权。新建文档采用显式 Tenant Shared ACL。测试和隔离 PostgreSQL 证据见 [WS02-03-02 交付报告](WS02-03-02-DELIVERY.md)，其中 PENDING_REVIEW 为交付时历史状态，正式验收以本记录为准。

保留一请求一授权快照的技术决策。Qdrant、OpenSearch 中的权限执行和检索结果数据库状态复核由 WS-04 后续承接。Agent Tool 独立授权上下文由 WS-05 后续承接。现有 P2 和 NOT VERIFIED 事项继续跟踪，包括真实索引及完整 Agent 问答、并发撤权与批量接口边界的未验证事项。

## WS02-02 正式验收与后续任务

项目负责人于 2026-12-12 正式批准 WS02-02 Authentication & Route Security 为 ACCEPTED，验收 Commit 为 `6b7cba6ff7b7a7575b152b0c3fda5169affb7def`。工作组整体仍为 IN_PROGRESS。

已交付认证默认启用、生产和预发布配置保护、JWT 与账户状态校验、关键路由身份和角色约束、租户一致性检查，以及唯一的管理员 Prompt 版本激活路由。[权限矩阵](WS02-API-PERMISSION-MATRIX.md)覆盖 64 个注册方法和路径组合。[交付报告](WS02-02-DELIVERY.md)保留真实隔离 PostgreSQL 激活、失败回滚、角色和租户拒绝，以及清理证据。报告中的 PENDING_REVIEW 是交付时的历史状态，正式验收以本记录为准。

WS02-02 验收时，WS02-03 被列为 Resource ACL、Owner 校验及资源状态检查的后续任务。WS02-03-02 的实际交付和后续边界见上方正式验收记录。

### 遗留 P2 跟踪事项

- 部署需正确设置 `APP_ENV` 并注入有效 JWT 密钥，生产和预发布环境的实际部署配置仍待核验。
- 商品目录认证要求、商品后台与评测写入角色限制，以及关闭自动 API 文档后的客户端兼容性，待产品和调用方复核。
- `UserProfile.status` 是否承担用户有效状态控制职责仍待业务语义确认。
- 测试及清理原始输出保留在执行会话，未另存独立日志。Run 清单保留 `RUN_READY` 历史启动状态，资源清理结论以已有独立核验记录为准。
- Starlette TestClient 存在 AnyIO 弃用警告，后续维护依赖时处理。

## 1. 工作组目标

关闭鉴权与 Prompt 路由 P0，统一租户和资源授权、SQLAlchemy Session/事务、幂等及迁移一致性。

## 2. 当前系统基线

静态发现鉴权默认关闭、关键路由覆盖不全、Prompt activate 重复注册；日志服务提交共享 Session。迁移单链代码 Head 为 e13_create_auth_account，实际数据库 revision 尚待验证。

## 3. 已有能力

已有 JWT/RBAC 依赖、tenant_id 字段、软删除 mixin、Repository、SQL Guard 和 Alembic；部分 API 使用角色及租户校验。存在这些结构不代表全链安全。

## 4. 当前缺陷

请求自报 tenant_id 存在越权风险；版本停用未统一租户校验；ACL/status 未统一执行；日志 commit 可能提前提交业务；幂等和跨存储补偿缺充分证据。

## 5. 本次开发范围

RBAC、租户隔离、资源 ACL、Prompt 路由、Session 生命周期、事务所有权、幂等保护、Alembic 及一致性核验；优先 P0 后处理 P1。

## 6. 明确不做的内容

不改变业务产品范围，不擅自删除历史数据或修改已应用迁移，不在 GOV-001 执行迁移；不以日志独立落库为理由破坏业务事务。

## 7. 目标技术架构

身份解析 → 租户与角色约束 → 资源授权 → 用例级事务 → 审计。授权结果传给 RAG/Tool；共享 Session 的提交责任集中，跨存储采用可对账补偿，具体方案 TBD。

## 8. 核心技术选型及理由

复用现有鉴权和 SQLAlchemy/Alembic；资源策略表示、日志独立事务、并发幂等策略和一致性机制先 ADR/专项审查。优先小范围修复并保留兼容边界。

## 9. 相关代码模块

已确认 `backend/app/core/auth_dependencies.py`、`core/security.py`、`api/v1/prompts.py`、`db/session.py`、`models/`、`repositories/`、`services/model_call_log_service.py`、`services/knowledge_service.py`、`backend/alembic/`。

## 10. 前置依赖

GOV-001 和 WS-01 对应安全测试能力验收；P0 修复必须先具备可安全复现环境。策略设计可提前，数据库执行另需任务授权。

## 11. 下游依赖

WS-03 的受控模型入口、WS-04 的检索 ACL、WS-05/06 的工具与任务权限、WS-08 发布安全基线依赖本组；WS-07 获取可验证权限反例。

## 12. 开发任务规划

1. 建立接口/角色/租户/资源矩阵，复现两个 P0。
2. 修复重复路由与授权缺口，回归状态变更和越权反例。
3. 明确 Session/日志提交边界及写入幂等，执行隔离故障注入。
4. 核对 schema、迁移链及文档差异，按授权完成迁移验证和一致性对账。

## 13. 测试策略

覆盖匿名、过期/无效身份、跨租户、同租户不同资源、角色降级、停用/删除对象；事务失败无半提交，重复请求不产生重复副作用。迁移在独立可销毁库验证升级与恢复。

## 14. 验收标准

P0 路由唯一且真实激活；保护接口全部纳入授权矩阵并有反例；无日志驱动提前提交；并发/重复请求行为明确；代码 Head 单一且 schema 差异被解释；遗留风险有明确处理记录。

## 15. 交付物

权限矩阵、路由核验、事务/幂等决策、后续获准修复、隔离回归证据、迁移与数据一致性报告。

## 16. 风险和遗留问题

默认关闭鉴权影响兼容；历史数据缺权限字段语义；跨索引不能用数据库 rollback 解决。资源 ACL 模型、日志失败策略和恢复方式 TBD，不能预设新表或静默迁移。
