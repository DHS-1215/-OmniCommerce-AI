# WS-03 LLM Gateway

2026-12-20 更新：整体 IN_PROGRESS。WS03-REAL-01 已开展预检，历史 Run 实物退出码 255，真实调用 0 次。[最新交付与交接](WS03-END-TO-END-COMPLETION-01.md)。

2026-12-19 当前口径：负责人批准 **WS03-IMPL-01 = ACCEPTED**；WS03-PG-VERIFY-01 七项专属 PostgreSQL 验收完成并已清理 Case，WS03-PG-RUN-PROVISION-01 的 Run 保留为 RUN_READY。WS03-REAL-01 = NOT_STARTED，WS-03 整体为 **IN_PROGRESS**。[交付、验收与遗留风险](WS03-IMPL-01-DELIVERY.md)。下方大纲日期及状态为 GOV-001 规划时的历史记录。

更新日期：2026-11-30。状态：NOT_STARTED。本文是 GOV-001 的规划交付，不代表工作组已启动或能力已验收。事实证据分级见 [基线报告](../BASELINE_REPORT.md)，统一约束见 [开发规范](../DEVELOPMENT_RULES.md)，依赖见 [工作组索引](README.md)。

## 1. 工作组目标

提供统一、可观测且有成本边界的真实模型访问，隔离 Provider 协议差异，并为 RAG 和 Agent 提供稳定合同。

## 2. 当前系统基线

已有 ModelGateway、Provider Router、Mock/OpenAI-compatible 代码，支持 chat、stream、embedding；Compose 默认 Mock。真实服务联调、Tool Calling 和 Structured Output 能力未被验证。

## 3. 已有能力

已有 httpx 兼容协议、非流式重试、错误归一与调用日志；chat/embedding 默认 Provider 分开，当前兼容 Provider 共用 base URL/Key。

## 4. 当前缺陷

流式与非流式可靠性不等价；没有已证明的限流、熔断、自动 fallback、价格统计；共享日志事务问题归 WS-02。不同供应商是否支持工具/结构化输出不能从兼容名称推断。

## 5. 本次开发范围

真实 Provider、多模型、Chat、Streaming、Tool Calling、Structured Output、Embedding、Reranker 接入能力、Model Router、限流、熔断、重试、Token/成本统计。Reranker 的执行与效果由 WS-04 承担。

## 6. 明确不做的内容

不在 GOV-001 填 Key 或调用模型；不绕过 Gateway 直连，不自动采集用户敏感内容，不默认所有模型支持同一协议，不执行微调。

## 7. 目标技术架构

稳定请求/响应与能力声明 → 路由与预算/限流 → Provider 适配 → 错误/取消/流式生命周期 → 计量追踪。业务无需依赖供应商 SDK；具体合同字段待审查。

## 8. 核心技术选型及理由

优先扩展现有 httpx 兼容适配器；供应商、模型、SDK 必要性、限流存储、熔断和价格来源 TBD。选择依据为协议验证、质量评测、成本与可替换性，不预设统一接口就已兼容。

## 9. 相关代码模块

已存在 `backend/app/llm/base.py`、`gateway.py`、`router.py`、`schemas.py`、`providers/`、`core/config.py`、`services/model_call_log_service.py`、`api/v1/llm.py`。新增接口路径不在本大纲预定。

## 10. 前置依赖

GOV-001、WS-01 和 WS-02 模型入口鉴权/事务合同验收；WS-07 先提供质量、延迟、成本记录合同。真实联调需独立预算、秘密注入和授权。

## 11. 下游依赖

WS-04 需要真实 Embedding 与 Reranker 适配合同；WS-05 需要工具/结构化输出、取消与可靠性；WS-06 继承网关预算与追踪；WS-07/08 获取运行指标。

## 12. 开发任务规划

1. 清点 Provider 能力矩阵并定义协议/错误合同。
2. 先以隔离 Mock 验证 chat、stream、tool、schema 和 embedding 边界。
3. 经批准做受控真实 Provider 探针；记录不支持能力。
4. 加入限流、熔断、重试与路由策略，接入用量和价格版本；交付故障及成本验证。

## 13. 测试策略

覆盖 401/429/5xx/超时、断流、取消、重复片段、错误 JSON、工具参数非法、向量维度错误；检查重试上限与幂等，不在已输出后静默重放流。真实测试独立标识并限制额度。

## 14. 验收标准

能力矩阵有实际证据；每次调用可追踪模型/Provider/Prompt；不支持能力明确拒绝；超时、重试、取消有界；Token/成本含估算来源与未知值策略；阈值由 WS-07 评审确定（TBD）。

## 15. 交付物

Provider 能力矩阵、协议与路由决策、后续适配实现、异常/流式回归证据、预算/成本口径、脱敏联调报告。

## 16. 风险和遗留问题

兼容协议差异、供应商限额变化、日志泄露、重试重复费用、计价漂移。动态路由、fallback 与 Reranker 供应商均 TBD，未测能力必须保留未验证标签。
