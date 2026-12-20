# WS07-IMPL-02-02 启动只读审查

状态：**STARTUP REVIEW / 待 ChatGPT 审查**。本记录是最小实施方案，不构成 IMPL-02-02 开发授权或验收。审查限于指定模块及直接相关测试、WS-03 合同；未运行测试、连接数据库或调用真实 Provider。WS07-IMPL-02-01 已 ACCEPTED / CLOSED；WS-07 继续 IN_PROGRESS。

## 1. 当前能力矩阵

| 能力 | 当前证据与边界 |
|---|---|
| 非流式 Token Usage | Gateway 将响应 `usage.input_tokens`、`output_tokens`、`total_tokens` 分别写入 ModelCallLog；各字段可为 NULL。仅 Provider 返回该字段时已知，Mock 为合成值。 |
| Streaming Usage | 当前流日志不写 Usage；`StreamModelReport` 仅提供模型名。流式用量未知，不按 0 计算。 |
| Cost | 日志有可空 `cost_amount` / `currency` 预留字段，Gateway 当前未传值；字段存在不代表真实成本。审查范围内没有已验证的价格配置、价格版本或可追溯价格来源。 |
| 调用 Latency | 成功 chat / embedding 使用 Provider 响应的 `latency_ms`；失败使用 Gateway 的 `perf_counter` 差值。流式使用 Gateway 的 `perf_counter` 差值，单位均为毫秒，测量边界不完全相同。 |
| Case Latency | Execution 有 `started_at` / `finished_at`，可计算时间戳差的毫秒数；未结束或缺结束时间为未知。现有 Result `latency_ms` 来自 evaluator 返回值，不能假定与 Execution 墙钟范围相同。 |
| 一 Case 多调用 | 日志有 `tenant_id`、`case_execution_id`、唯一 `logical_call_id`，可查到已提交的关联日志；没有独立的预期逻辑调用清单，无法仅从现有日志证明没有漏记。 |
| 当前指标合同 | Registry 保存版本化质量指标清单及 Result 计算版本；尚无 Usage / Cost / Trace 的完整性合同和 Case/Run 用量汇总。 |
| 当前 API | 现有 Result / Report 有旧结果及质量统计接口；尚无上述分维度完整性和多调用汇总合同。 |

代码：[日志 ORM](../../../backend/app/models/llm.py)、[日志写入服务](../../../backend/app/services/model_call_log_service.py)、[Gateway](../../../backend/app/llm/gateway.py)、[Execution / Result ORM](../../../backend/app/models/evaluation.py)、[Run 执行](../../../backend/app/services/evaluation_run_service.py)、[Registry](../../../backend/app/evaluations/metric_registry.py)、[Evaluation API](../../../backend/app/api/v1/evaluations.py)。本范围内未发现独立 ModelCallLog Repository；写入服务直接操作 ORM。

## 2. Token、Cost 和 Latency 数据来源

### Token

普通 chat / embedding 成功时，Gateway 原样读取响应 `TokenUsage` 中 input、output、total，分别交给日志服务。按已有 WS-03/WS-07 接口记录，OpenAI-compatible 适配器将供应商 `prompt_tokens`、`completion_tokens`、`total_tokens` 映射到三项；这不是本轮真实调用验证。[既有记录](WS07-IMPL-02-STARTUP-REVIEW-01.md#5-token--cost--latency--状态统计合同)；[Gateway chat](../../../backend/app/llm/gateway.py#L150)、[embedding](../../../backend/app/llm/gateway.py#L240)、[TokenUsage](../../../backend/app/llm/schemas.py#L65)。失败日志与流日志未传三项，故为 NULL。Gateway 此写入路径未发现将 Usage NULL 转 0；Mock 中的 0 是合成返回值，不证明真实供应商值。不要用 input + output 自动替代供应商 total，除非另有明确可追溯的计算合同。

### Cost

日志 ORM 可保存金额和币种，但当前 Gateway 没有传入，既有字段无价格来源、价格版本或账单来源，不能据此认定为真实账单。当前无可信价格时金额、币种、来源与版本均为未知；Cost 状态为 UNKNOWN，不引入价格。将来如有经批准的来源，应区分供应商实际账单与估算、币种及版本，不跨币种直接相加。[日志字段](../../../backend/app/models/llm.py#L109)、[WS-03 范围](WS-03-LLM-GATEWAY.md#4-当前缺陷)。

### Latency

非流式成功值由 Provider 响应提供，失败从 Gateway 调用开始到异常捕获测量；流式从异步迭代器开始到结束或失败测量，包括等待消费的时间，具体范围与非流式成功值不同。[Gateway](../../../backend/app/llm/gateway.py#L139)、[流式](../../../backend/app/llm/gateway.py#L325)。Case 墙钟可由 Execution 两个时间戳相减并转换为毫秒，涵盖 Case 执行及部分持久化前处理；异常恢复路径的结束时间可能还包含恢复处理，时钟跳变或缺结束时间应保持未知，不伪造 0。运行中 Case 不输出完成耗时。

调用耗时、已知调用耗时小计、Case 墙钟耗时和现有 evaluator `EvaluationResult.latency_ms` 分开标注；调用之间可能并发，不能把调用耗时相加当 Case 墙钟，更不能把两者再次相加。旧内部未版本化兼容路径存在 `latency_ms = 0` 初值；正式版本化 Run 路径以 `None` 初始化未知值，历史结果的 0 不能自动解释为新测量值。[旧路径](../../../backend/app/services/evaluation_service.py#L284)、[正式路径](../../../backend/app/services/evaluation_run_service.py#L281)。

## 3. 多调用聚合最小方案

按 `(tenant_id, case_execution_id)` 读取日志，并经同租户 Run / Execution 关联授权；按日志主键及逻辑调用唯一性去重，不用 request_id 归属。纳入成功、失败及已有取消状态的**所有已记录调用**，分别展示状态与计数；失败调用的 NULL 不当成免费或零使用量。每项 input / output / total 分别计算已知小计、已知条数、已记录条数、未知条数；部分小计明确不是完整总量。已知值 0 保留为 0，全部未知时小计为 NULL。

Run 聚合按各 Case Execution 及其日志分层，避免 Result JOIN 重复放大；保留 Case 总数、已有 Execution 数、已完成/未知/运行中及缺失数。Cost 仅对同币种、同来源性质且确有证据的金额给已知小计；禁止把实际账单、估算或不同币种混加。

**日志缺失识别边界：** 路由失败发生在日志 try 前；日志写入也可能失败，stream 成功日志写失败仍可能正常返回。当前没有持久的调用开始登记、期望总数或可靠写入失败标记，无法区分“确无模型调用”和“调用发生但所有日志缺失”，也无法从已有日志数证明没有遗漏。`RUNNING`、异常中断、历史 Execution 缺失和无法确认计数均不能标 COMPLETE。若没有经授权的独立预期调用登记/对账证据，则 Trace 保守为 UNKNOWN；不得用 Result 成功、非零日志数或 request_id 推断完整。要证明某次漏记，须有独立登记与日志对账或可信的持久失败证据；本轮不假设它已存在。[解析和写入路径](../../../backend/app/llm/gateway.py#L139)、[流写失败](../../../backend/app/llm/gateway.py#L344)。

## 4. 完整性合同建议

三个维度独立报告，并同时返回分母及原因；Case 执行状态与统计完整性不能互相替代。以下是建议合同，非已实现行为：

| 维度 | COMPLETE | PARTIAL | UNKNOWN |
|---|---|---|---|
| Usage | 独立证据确认调用集合完整，且适用调用的相应 input / output / total 分项均有值；每项可各自报告状态。 | 已有可信的部分用量，但适用调用某些值缺失，或有独立证据表明集合缺项；提供已知小计与计数。 | 无可信用量；或调用集合无法确定、无法区分无调用与漏记，且没有可信的已知部分。 |
| Cost | 调用集合完整，所有适用调用均有可核验金额、币种和来源，估算附价格版本；按来源和币种分组。 | 有可信的部分费用，但其他适用调用或来源缺失；仅展示同组已知小计。 | 无可信费用或调用集合及费用均无法判定；当前 Gateway 默认属于此情形。 |
| Trace | 存在独立、可信的调用集合登记或其他等价闭合证据，所有适用调用均可与日志对账，且作用域已结束。 | 有可确认的调用/日志及独立证据表明部分缺失，或集合明确未闭合；提供已知与预期数。 | 预期集合或是否发生调用无法判断；包括当前无法对账的历史或普通 Execution。 |

即使已记录的每条日志都有 Usage 或 Cost，Trace UNKNOWN 时也不能把总体 Usage / Cost 误称 COMPLETE：可以暴露“已记录日志字段覆盖率”，但必须明确与整个 Case 的完整性分开。确定无适用调用需要独立证据，可单独表达 NOT_APPLICABLE；仅三态时携带明确原因，不能将空集合自动标 COMPLETE 或总量自动置零。运行中状态、Case UNKNOWN、缺日志和审计失败应保守表达；如有部分可信日志则可展示部分小计，但不宣称全部。

## 5. 最小修改文件与跨组依赖

候选变更须后续任务单独授权，路径仅为实施边界：

- WS-07：`backend/app/repositories/evaluation_run_repository.py` 增加同租户、避免重复的 Execution / ModelCallLog 读取；必要时新增 Evaluation 侧聚合服务模块，或在 `evaluation_run_service.py` 中实现小范围只读汇总。
- WS-07：`backend/app/schemas/evaluation_run.py` 和 `backend/app/api/v1/evaluations.py` 增加兼容的统计响应/读取入口，复用现有认证与租户校验；必要时调整 `backend/app/schemas/evaluation.py`，旧 Result / Report 结构保持兼容。
- WS-07 测试：扩充 `backend/tests/test_evaluation_run_persistence.py`、`test_evaluation_statistics_contract.py` 和直接 API 回归，使用 SQLite、Mock 与合成数据。
- 数据库字段：仅做实时查询、保留 UNKNOWN 时，可复用现有列，不必新增字段；若要求可审计、持久化且独立证明预期调用全集/漏日志，现有字段不足，需要单独设计并批准登记/完整性数据结构、事务及迁移。不能把当前唯一 logical_call_id 当成预期集合。
- WS-03 最小扩展：保守汇总现有日志无需改 Gateway；若必须对实际调用的 Trace 证明 COMPLETE，需 WS-03 / WS-02 共同审查并授权 Gateway 与独立审计的最小调用登记或等价证据合同。Streaming Usage 获取需 WS-03 单独确认并扩展 Provider / Gateway 流式合同，本方案不擅自修改。任何扩展保持 SSE 取消清理及既有日志失败语义。
- Registry：可复用稳定 ID、定义/计算版本和历史快照原则；当前 Registry 是质量评分计算合同，不能把 COMPLETE / PARTIAL / UNKNOWN 直接混作现有 `SUCCEEDED` 等状态，统计与质量指标应分开表达。是否纳入版本化清单须明确统计定义，不强行扩张现有计算器。

Mock / SQLite 可建设关联、三态、NULL/零、不同币种、失败、日志缺失模拟、授权与 API 兼容。真实 PostgreSQL 事务、约束和故障由 IMPL-03 专项验证；真实 Provider Usage、流式上报、重试计费及实际账单必须另获授权并用真实供应商证据验证。不得将 Mock 值或价格估计写成真实结果。

## 6. P0 / P1 / P2

- P0：本范围静态审查未发现新的 P0。
- P1（实施前必须纳入合同）：缺少独立预期调用证据，不能可靠断言 Trace 完整；直接将已存在日志汇总为完整总量会伪造统计完整性。最小方案应保持 UNKNOWN，若 DoD 要求完整证明则须先取得跨组扩展授权。
- P1（实施前必须纳入合同）：Usage 缺失、流式无 Usage、失败调用及无可信费用不可转换为 0 或 COMPLETE；不同币种和真实/估算不可混算。
- P2：非流式成功与失败、流式 latency 测量边界不同；既有成功 `retry_count=0` 不证明未重试。WS-03 接线独立确认留痕、历史数据与真实 Provider / PostgreSQL 证据继续按已有关账记录跟踪。

## 7. IMPL-02-02 最小 DoD（建议）

1. 在现有授权和租户边界内，Case 与 Run 能读取关联调用并分别给出 input/output/total 的已知小计、数量、未知与完整性；失败及未知调用不被排除或当 0。
2. Usage、Cost、Trace 各自输出 COMPLETE / PARTIAL / UNKNOWN 与原因；不以日志存在或执行成功证明完整。无独立闭合证据时 Trace 不能为 COMPLETE，相关总量不能冒充完整。
3. 当前无可信成本时输出 UNKNOWN / NULL；保留币种和实际/估算来源边界，不引入价格、不跨币种求和。
4. 区分 Case 墙钟、单调用及调用耗时小计，单位为毫秒并说明样本与测量边界；未知不填 0，不将重叠时间相加。
5. Mock / SQLite 的定向测试覆盖多调用、0、NULL、部分值、全部未知、失败、运行中、无日志、模拟日志写失败、跨租户拒绝、历史行、状态分母、币种和旧 API 回归；测试结果不冒充 PostgreSQL 或真实 Provider 验证。
6. 复用现有事务、身份及 SSE 合同；若为 Trace 闭合增加跨组接线或持久化，须单独授权、列明迁移与故障语义。未获授权时保持 UNKNOWN，而非宣称闭合。

当前仅完成启动审查，等待 ChatGPT 审查；不启动实施，也不宣布 IMPL-02-02 完成。
