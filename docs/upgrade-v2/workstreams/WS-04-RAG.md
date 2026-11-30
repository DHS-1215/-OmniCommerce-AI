# WS-04 RAG

更新日期：2026-11-30。状态：NOT_STARTED。本文是 GOV-001 的规划交付，不代表工作组已启动或能力已验收。事实证据分级见 [基线报告](../BASELINE_REPORT.md)，统一约束见 [开发规范](../DEVELOPMENT_RULES.md)，依赖见 [工作组索引](README.md)。

## 1. 工作组目标

使知识接入、授权检索、引用和版本更新可验证，利用检索评测证明真实 Embedding/Reranker 的收益。

## 2. 当前系统基线

静态代码支持文本/Markdown、PDF、DOCX、XLSX、PPTX、图片，OCR 默认 Mock；有字符 Chunker、混合召回、NoopReranker。HTML 解析、真实 rerank 和索引版本化未有实现证明。

## 3. 已有能力

已有 MinIO 原文、数据库 document/chunk、Qdrant 向量、OpenSearch 关键词、上下文/引用/检索日志；这些主链尚未经本轮运行验证。

## 4. 当前缺陷

OCR 配置未接线、长文本可能二次 overlap；ACL/status 不统一；同步入库和多存储失败补偿有限；表格语义、更新删除与引用稳定性需审查。

## 5. 本次开发范围

PDF/DOCX/XLSX/PPTX/Markdown/HTML、图片和 OCR、表格解析、切片、Embedding、Hybrid Search、Reranker、文档 ACL、索引版本化、引用溯源与 RAG Evaluation。

## 6. 明确不做的内容

不重写全部 Parser、不把 Mock OCR 当扫描件解析成功；不自行设定 ACL 策略、不在现有向量集合上直接更改维度、不在 GOV-001 导入文档或创建索引。

## 7. 目标技术架构

统一解析结果保留来源与表格/页码 → 清洗切片 → 版本化入库 → 双通道召回及授权过滤 → Reranker → 上下文/引用 → 生成与检索审计。撤权/删除在两个通道一致生效。

## 8. 核心技术选型及理由

优先复用现有 Parser 与存储；HTML 清洗、OCR 选型、切片策略、Reranker 模型和索引切换方案 TBD。用样本集评估质量、耗时、内存和维护成本后决策。

## 9. 相关代码模块

已存在 `backend/app/rag/` 下 parsers、ocr、chunker、retriever、vector_store、keyword_store、reranker、citation；以及 `services/knowledge_service.py`、`repositories/knowledge_repository.py`、`storage/minio_storage.py`、`evaluations/rag_eval.py`。

## 10. 前置依赖

GOV-001、WS-01 存储隔离、WS-02 ACL/事务合同、WS-03 真实 Embedding 能力以及 WS-07 检索评测工具验收；真实 OCR/Reranker 实验分别授权。

## 11. 下游依赖

WS-05 知识工具、WS-06 需要知识的协作场景使用本组合同；WS-07 持续对比解析/召回/答案；WS-08 依赖索引恢复与版本策略。

## 12. 开发任务规划

1. 建立多格式样本与来源合同，接线真实 OCR 并审查 HTML 清洗。
2. 修正/验证 overlap 与表格切片，控制文件大小和资源。
3. 对齐维度与索引版本，完善更新/删除/故障补偿。
4. 将 ACL 接入混合召回和 rerank，采用留出集比较召回与引用质量后验收。

## 13. 测试策略

样本含扫描件、复杂表格、多页、空/坏文件、大文件及恶意 HTML；检查引用可回到原文。覆盖跨租户/资源、停用/删除、索引部分失败、重复导入、版本回退和向量维度变化；所有索引资源均隔离。

## 14. 验收标准

每种宣称支持的格式有实测样本；撤权/删除后不可检索；无双重 overlap 引起的失控膨胀；索引版本可对账恢复；引用可定位。检索/答案指标、延迟及成本阈值由 WS-07 审批（TBD），必须与基线对比。

## 15. 交付物

格式能力矩阵、数据集与切片实验、ACL/索引合同、后续实现、故障恢复说明、版本化评测报告与引用核验。

## 16. 风险和遗留问题

文件炸弹、OCR 误识别、页码语义不可靠、Prompt 注入、旧索引泄露与向量迁移费用。OCR/HTML/Reranker 方案 TBD；跨存储补偿须与 WS-02 协同，不假定分布式事务。
