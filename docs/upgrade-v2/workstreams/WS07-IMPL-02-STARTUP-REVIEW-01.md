# WS07-IMPL-02-STARTUP-REVIEW-01

## 1. 审查范围与 IMPL-01 关账

2026-12-19，负责人明确批准 **WS07-IMPL-01 = ACCEPTED**，ChatGPT 已完成最终技术验收。最终回归记录为 166 passed、0 failed、0 skipped，使用 SQLite 内存、Mock 和进程内 ASGI，不是 PostgreSQL 或真实 Provider 验证。正式验收见 [ACCEPTANCE](WS07-IMPL-01-ACCEPTANCE.md)，风险和历史测试见 [DELIVERY](WS07-IMPL-01-DELIVERY.md)。本次只读审查未执行测试。IMPL-01 代码及文档在工作区，未指定验收 Commit。WS-07 整体为 IN_PROGRESS。

基线分支 `feature/v2-governance-foundation`，HEAD `b578efc893204c502d1547b14c3ac797cb7fe914` 是 WS-02 交付提交，不是 WS-03 或 WS-07 验收提交。Gateway、Router、Provider 及 WS03-IMPL-01 验收记录为未提交工作区内容，必须区分 HEAD 与工作区。WS03-IMPL-01 的工作区正式记录载负责人批准 ACCEPTED，WS-03 IN_PROGRESS，WS03-REAL-01 NOT_STARTED。未发现 WS-03 独立 HANDOFF；见 [WS-03 记录](WS03-IMPL-01-DELIVERY.md)。

## 2. 当前调用链与审计数据

- API 请求使用 X-Request-ID 或生成 UUID，路由将 request_id 传到 Evaluation；单次 Run 的多个 Case 复用同一值。调用方可重复提供相同 ID，后台调用可为 None，不能作为调用唯一标识。[中间件](../../../backend/app/core/middleware.py#L26)、[Evaluation 运行](../../../backend/app/services/evaluation_run_service.py#L223)
- RAG 路径经 RagEvaluator → KnowledgeService.ask → 查询 Embedding Gateway → 检索 → RagAnswerGenerator → Chat Gateway。空检索等分支可使调用次数不同；Agent 工作流也可产生多次调用。因此一个 Case 可关联零条、一条或多条模型日志。[RAG](../../../backend/app/evaluations/rag_eval.py#L48)、[Knowledge](../../../backend/app/services/knowledge_service.py#L401)、[答案生成](../../../backend/app/rag/answer_generator.py#L96)
- 工作区 Gateway 在调用前解析 Registry 的 `ResolvedTarget`，再调用对应 Provider，调用完成或失败时写独立 ModelCallLog。路由/参数解析发生在调用 try 之前，解析失败不保证写 ModelCallLog。[Gateway](../../../backend/app/llm/gateway.py#L79)、[Router](../../../backend/app/llm/router.py#L88)
- [ModelCallLog](../../../backend/app/models/llm.py#L23) 主键为继承的 UUID id，另有 tenant_id、可空 request_id、user_id、provider、model_name、model_type、call_type、Prompt 模板/版本、input/output/total tokens、cost_amount、currency、latency_ms、status、error、摘要与 metadata。没有发现独立 ModelCallLog Repository；ModelCallLogService 直接构造 ORM 并用独立 `AuditSessionLocal` 提交。Content Generation 有基于 tenant/request/Prompt/provider/model/time 的近似日志查询，不构成 Evaluation 可靠关联。[日志服务](../../../backend/app/services/model_call_log_service.py#L21)、[近似查询](../../../backend/app/services/content_generation_service.py#L714)
- Chat/Embedding 成功日志保存目标 provider_instance_id 和配置的 upstream_model_id；metadata 有 internal_model_id、selection_source、capability_version、parameter_policy_version，可选 provider_reported_model。完整 ResolvedTarget 未完整存储，配置的上游模型与供应商实际报告应分开表示，未报告时不能声称已确认真实模型。[路由元数据](../../../backend/app/llm/gateway.py#L90)
- OpenAI-compatible Provider 在一次 Gateway 调用内部重试；目前通常写一条最终日志，没有每次 attempt 的日志。失败可带 retry_count，成功 metadata 固定为 0，即使 Provider 内部曾重试也不能据此断定没有重试。重试可能带来额外成本，不能由最终 Usage 推导各次费用。[Provider](../../../backend/app/llm/providers/openai_compatible.py#L102)
- Chat/Embedding 成功日志记录响应 Usage 和延迟。Provider 的 prompt_tokens / completion_tokens / total_tokens 分别映射 input / output / total，可空；Mock 值为合成数据。Gateway 当前调用未传 cost_amount 或 currency，不能从字段存在推断真实成本。流式完成记录总耗时、chunk count 和模型报告信息，未传 Usage；取消和断开不保证产生成功日志，成功流日志写入失败被记录但不破坏流。非流式成功日志写入失败会影响调用结果，失败日志写入失败保留原模型异常。[Usage](../../../backend/app/llm/providers/openai_compatible.py#L78)、[流式](../../../backend/app/llm/gateway.py#L293)、[WS02-04-03-02](WS02-04-03-02-DELIVERY.md)
- 调用异常记录 failed；超时/网络失败可能远端已执行，不能等同明确未发生。路由拒绝、取消、日志失败和进程异常均可能无日志；日志缺失不能推断成功、失败或零调用。

## 3. Evaluation 可关联性与事务约束

`EvaluationRun.id` 关联 `dataset_version_id`。版本以不可变 JSON 快照保存 Case；`EvaluationResult.run_id`、`snapshot_case_id` 和原 `case_id` 表达 Result 关联。现有 Gateway request 没有 Run、快照或 Result ID；Result 在执行后才创建，模型调用时通常尚无 Result 主键，不能直接引用一个未提交的 Result。[模型](../../../backend/app/models/evaluation.py#L34)、[执行](../../../backend/app/services/evaluation_run_service.py#L259)

现状不能可靠把多条 ModelCallLog 分配给 Case 或 Run，也没有相应统计汇总。request_id 只能做人工诊断线索，不能作为唯一连接键或授权依据。

WS02-04-02 的独立审计事务和失败合同必须保持；当前工作区 ModelCallLogService 使用独立 AuditSessionLocal，业务 Session rollback 不应撤销已提交日志，实际故障行为以被验收范围和隔离测试为准。成功非流式模型调用的日志失败应继续使调用失败，失败模型调用的日志故障不覆盖原异常。WS02-04-04-02 要求每 Case 独立 Session/提交，先前 Case 不被后续失败回滚；Agent Task/Step/Tool 审计独立，复制可信调用者上下文且不得提交/回滚原调用者 Session。[模型日志合同](WS02-04-02-DELIVERY.md)、[Case 和 Agent 合同](WS02-04-04-02-DELIVERY.md#事务合同)、[Session 工厂](../../../backend/app/db/session.py#L47)

## 4. 候选方案：明确身份和一对多关联

建议后续正式设计引入独立的 **Case 执行关联/调用登记** 持久化模型，是否以一张或多张表实现由后续批准的实施设计决定；现有 Result 单个外键或 JSON ID 列表不足以表达多个调用、缺失日志、并发、约束和审计恢复。预计需要数据库迁移，且需评审 Gateway / ModelCallLog 的最小接线，不能假定无需改动 WS-03。

1. 在触发模型调用前，以短事务登记 tenant、run、dataset_version、snapshot_case 和服务端生成的 Case 执行 ID，允许无模型调用。Case ID 必须验证属于 Run 固定版本。调用者不能指定或伪造该上下文。
2. 在每个逻辑 Gateway 调用开始时生成独立 logical_call_id，采用受控服务端上下文传递，作用域明确设置/恢复并确保异步任务隔离。request_id 仅用于辅助诊断。对异步派生任务、并发与取消，不能假定 ContextVar 自动生命周期一定安全，需测试和明确定义。
3. 对每次调用登记 tenant、case_execution_id、logical_call_id、状态和可空 ModelCallLog.id。审计记录 ID 应从实际日志写入结果取得，失败/流式/取消也有明确关联状态；无日志或提交结果未知须表达 UNKNOWN／MISSING，禁止猜测近似日志。模型日志保持独立事务；如需原子地记录 log + 关联，须在同一独立审计 Session 中写入，避免引用尚未提交的业务 Result。
4. Case 结束后以短事务关联或通过稳定 Case 执行 ID 查询 Result，使用 tenant/run/version/case 的复合约束与唯一约束；数据库约束和服务端授权共同防止跨租户、跨 Run 和跨 Case 误关联。失败回滚不丢失独立审计记录。关联写入失败要显式暴露 INCOMPLETE/UNKNOWN，并保留可对账的确定性 ID，不得默认为成功或零调用。
5. 初期按**逻辑调用**统计，保存明确的重试信息已知性。当前 Provider 内部 attempt 无独立记录且成功重试数不可信，不能伪造逐次记录；逐 attempt 需要 WS-03 审查并授权 Adapter 接口变更，或明确延期。既有独立日志和 SSE 行为不随方案推翻。

这是候选设计，不是 ADR 或授权实施。涉及新增实体、迁移和 WS-03 接线时需项目设计审查及相关工作组授权，需验证迁移兼容与旧数据保留。

## 5. Token / Cost / Latency / 状态统计合同

| 数据 | 候选语义 |
|---|---|
| Input / Output / Total | 分别记录原始已知值；0 为真实零，NULL 为未知，某项确实不适用另有 NOT_APPLICABLE。部分 Usage 缺失不填零。汇总返回已知小计、已知/总项数和完整性，不能把部分和标为完整总量。 |
| Cost | 真实账单与估算分开，包含金额、币种、来源、时间与定价版本；无可信依据为 UNKNOWN，不猜价格。不同币种不直接相加，不能把估算当账单。实际账单与重试计费需要供应商证据。 |
| Latency | 单逻辑模型调用的测量范围明确，和 Evaluation Case 墙钟延迟分别存储；聚合只对已知样本计算并披露样本数/缺失。若没有每次尝试的时间，不能给出 attempt 延迟。 |
| 失败率 | 分别定义模型逻辑调用、Provider attempt、Case 三个分母，不能互相替代。建议已确定的失败数 / 已确定的成功与失败数，同时单列 UNKNOWN、未产生日志、取消及不适用，分母为零返回 NULL；另报告总发起数和覆盖率。 |
| 状态 | 区分已知成功、已知失败、UNKNOWN、取消和未调用；超时、日志写入失败或提交结果未知不得静默归入成功/零。Provider 成功但日志失败与 Provider 未知分别表达，保持既有 Gateway 对调用方的异常语义。 |

实际 Provider Usage、Streaming Usage、真实价格、账单、真实延迟和网络故障本轮均 NOT VERIFIED。

## 6. Trace 与数据保护

Gateway 当前通过 `summarize_messages` 和 `truncate_text` 持久化输入/输出摘要，通用异常也可写截断的异常字符串。截断不等于秘密或个人信息脱敏，短内容可完整保存。Agent Task、Step、Tool 独立日志也保存截断摘要、错误和 metadata；Task/Step/Tool 有独立表及部分关联，不能仅因 request_id 相同就认定完整轨迹。[Gateway 摘要](../../../backend/app/llm/gateway.py#L25)、[Agent 模型](../../../backend/app/models/agent.py)、[Tool 日志](../../../backend/app/services/tool_call_log_service.py#L16)

Evaluation 的新 Result 使用受控错误码、字段过滤的 output_summary 和状态白名单 result_payload；Result/Report 仍返回摘要，可能包含截断的输入/输出。Case 版本保存完整输入/期望，历史 Result 和既有日志可能含敏感内容；保护、保留期限和历史治理须独立跟踪，不将摘要过滤描述为完整脱敏。[Evaluation](../../../backend/app/services/evaluation_run_service.py#L89)、[响应](../../../backend/app/schemas/evaluation.py#L125)

IMPL-02 建议只保存必要的关联 ID、受控状态及统计，不复制 Prompt、Response 或 Tool Payload；所有关联查询按可信 principal 和 tenant 授权并验证实体归属。历史日志无可信 Case 上下文时标 LEGACY/UNKNOWN，不按 request_id 猜测回填。

## 7. 建议文件范围、依赖与风险

候选修改范围为 Evaluation Run Service/Repository/Schema/API、关联 ORM 和 Alembic、Gateway/ModelCallLog Service 的最小上下文与日志 ID 接线、必要的测试及 WS-07 文档。Gateway、Provider、ResolvedTarget、SSE 和审计事务属于 WS-03/WS-02 既有合同，任何跨组改动须经具体任务授权与双方审查；如无逐 attempt 合同，不应提前修改 Provider。无需预设微服务或任务队列。

| 级别 | 风险 |
|---|---|
| P0 | 本次静态审查未证实正在发生的跨租户泄漏或数据损坏。 |
| P1 | Case 调用关联无确定性 ID，request_id 可复用；必须先定义服务端身份、租户约束和失败一致性，才能交付可信关联。 |
| P1 | 独立日志和业务 Result 提交不原子，日志缺失、审计失败及提交未知若被静默处理会导致错误统计；需显式覆盖与对账合同。 |
| P1 | 当前成功重试数固定 0、streaming Usage 缺失，若直接汇总会产生误导；需按已知性报告。 |
| P2 | 截断摘要可能有敏感数据；历史数据治理、真实价格和真实 Provider 未验证。WS03 基线未提交，跨组授权与验收对象需明确。 |
| P2 | IMPL-01 PostgreSQL 迁移、触发器、并发与提交故障由 IMPL-03 单独授权验证；生产容量按既有责任跟踪。 |

## 8. 建议拆分与 DoD

建议先由 ChatGPT 审查并由负责人按具体任务授权：

1. **合同与持久化**：明确 logical call / Case 执行身份、可信上下文、关联约束、缺失／UNKNOWN、事务与旧数据合同；评审新模型和迁移。
2. **接线与汇总**：在获 WS-03 同意后接入 Gateway 与独立审计、实现一对多关联和明确完整性的 Token/Cost/Latency/失败率，保持旧 API 合同。
3. **隔离验证**：Mock Provider 和受控替身验证调用关系、成功失败、缺失 Usage、流式、重试边界、日志失败和并发；真实 PostgreSQL Case 需专项授权，真实 Provider 仍须单独预算/授权。

候选 DoD：同租户多 Run/多 Case/每 Case 多调用都能按确定性 ID 正确关联，不能跨租户或跨 Case；无日志、审计失败、取消、业务回滚、提交未知和重试均不伪造成功或零；每次已有日志的 Provider/Model/可用目标信息可追溯；空 Usage/未知 Cost 保留未知，币种及账单/估算区分；Case 延迟与模型延迟分开、统计披露分母/完整性；独立 ModelCallLog 和逐 Case 事务及 SSE 既有合同有回归；历史记录不伪造关联；合成敏感标记验证新关联不复制原始内容。测试报告区分 Mock、SQLite、隔离 PostgreSQL 与真实 Provider，缺失验证明确 NOT VERIFIED。

本文件是静态审查和候选方案，不代表 IMPL-02 已实施或 ACCEPTED。
