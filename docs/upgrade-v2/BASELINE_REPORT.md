# V2.0 仓库基线报告

整理日期：2026-11-30（Asia/Singapore）。本报告整理此前阶段 0 只读核验，并补录 GOV-001 重新执行的 Git 前置检查。此前环境检查没有在 GOV-001 中重新运行，不能将其当作新的环境快照。

## 1. 证据等级与来源

- **已确认**：只读命令结果或直接文件事实；不等于应用功能经过测试。
- **代码中发现但未运行验证**：源码路径、合同或风险，尚无执行结果。
- **尚待验证**：缺少所需证据，需后续受控任务验证。

来源包括此前聊天中的仓库基线核验结果、当前 Git 前置检查和源码静态阅读。历史 [技术报告](../项目技术深度分析报告.md) 未跟踪且标注快照为 2026-09-10，不是请求中提及的 2026-10-21。尚未取得明确的 2026-10-21 报告，不能宣称完成该日期逐项对比。历史报告 HEAD 与当前基线一致。

## 2. Git 基线（已确认）

实际目录 `D:\omni-commerce-ai`；执行前分支 main；HEAD 和 fetch 后 origin/main 均为 `19ee3f7e43a683a81f54c321c90b93e992911497`。本地 main 相对 origin/main 为 0/0，没有未推送提交；检查目标远程分支使用了远程 heads 查询。

| 提交 | 引用/说明 |
|---|---|
| 19ee3f7 | main、origin/main；测试：避免rag评估用例污染 |
| c2ff376 | feat: add v1.1 auth rbac tenant isolation |
| dc97dbc | master；init omni commerce ai project |

仓库 origin 的 fetch/push 目标为 `https://github.com/DHS-1215/-OmniCommerce-AI.git`（凭据不记录）。初始工作区仅有指定报告未跟踪，无已跟踪文件修改。目标 feature/v2-governance-foundation 在本地和远程均不存在后才创建；本轮没有 Commit/Push。

## 3. Python 与依赖（此前核验已确认）

解释器 `D:\anac\python.exe`；Python 3.11.5；pip 24.0；uv 0.12.7。VIRTUAL_ENV 未激活，prefix 与 base_prefix 均为 D:\anac。不能据此断言机器没有其他虚拟环境或容器环境。

声明见 [pyproject.toml](../../backend/pyproject.toml)：Python >=3.11，依赖以最低版本为主，LangGraph 限定 >=1.1.6,<1.2.0；开发依赖 pytest >=8。此前检索未发现项目依赖锁文件。

| 当前解释器情况 | 元数据核验结果 |
|---|---|
| 未找到分发包 | fastapi、uvicorn、pydantic、pydantic-settings、asyncpg、redis、alembic、python-multipart、qdrant-client、pymupdf、python-pptx、pytesseract、opensearch-py、minio、langgraph |
| 低于声明 | SQLAlchemy 2.0.21、httpx 0.26.0、openpyxl 3.0.10、Pillow 10.2.0、pytest 7.4.0 |
| 满足所查范围 | python-docx 1.1.2 |

此前 pip check 非零，还发现当前通用环境其他依赖冲突与缺失；不能据此声称某个容器构建失败。尚待验证独立环境和完整依赖解析。本轮未安装、升级或卸载任何依赖。

## 4. 真实架构（代码中发现但未运行验证）

模块化单体：`backend/app/api/v1` 路由，`core` 配置/鉴权/日志，`db` SQLAlchemy Async Session，`models` 持久化模型，`schemas` 输入输出，`repositories` 查询，`services` 编排。

- LLM：`llm/gateway.py`、`router.py` 及 Mock / OpenAI-compatible Providers；有普通 chat、stream 和 embedding 代码。
- RAG：PDF、DOCX、XLSX、PPTX、文本/Markdown、图片 Parser，OCR 抽象，字符 Chunker，Embedding、Qdrant/OpenSearch 混合检索、NoopReranker、上下文和引用。
- Agent：客服、导购、运营三个独立 LangGraph workflow；另有内容生成服务。没有证明已实现多 Agent 委派协作。
- Tools：商品、订单、售后、工单、知识、推荐、BI 等工具模块。
- Evaluation：RAG/Agent 执行器及确定性词法指标；不等同于已实现 LLM Judge 或语义质量保证。
- `tasks`、`observability` 当前仅初始化文件，不代表已有任务队列或 OpenTelemetry 集成。
- Docker Compose 声明 backend、PostgreSQL、Redis、Qdrant、OpenSearch、MinIO；未启动核验。

## 5. P0 / P1 清单

下表均为**代码中发现但未运行验证**。分级沿用历史报告；新增基础环境风险明确单列。

| 等级 | 代码证据/问题 | 后续验证 |
|---|---|---|
| P0 | [配置](../../backend/app/core/config.py)默认关闭 auth；LLM/Agent 等路由缺用户鉴权，部分租户来自请求 | 开启鉴权的接口覆盖与跨租户反例 |
| P0 | [prompts.py](../../backend/app/api/v1/prompts.py) 两次注册 POST 版本 activate；前者调用详情查询 | 路由命中、状态变更及审计回归 |
| P1 | [模型日志服务](../../backend/app/services/model_call_log_service.py) 在共享 Session commit | 入库失败注入，确认业务事务不被日志提前提交 |
| P1 | 向量检索租户过滤存在，但 ACL/status 未统一执行；Prompt 版本停用缺租户校验 | 资源权限矩阵、停用/删除检索与越权反例 |
| P1 | 运营报告 Prompt 种子所需变量与节点传入不一致 | 默认种子合同与报告降级路径 |
| P1 | Parser Registry 默认 Mock OCR，配置未接入主链 | 扫描 PDF、图片真实 OCR 样本 |
| 补充风险 | MinIO 补偿有限，外部双索引与 DB 不具备原子性 | 故障注入、补偿、对账和恢复 |

Chunker 双重 overlap、无真实 rerank、评测仅词法等也需后续专项确认，不将其默认为已修复。

## 6. 配置与真实模型入口

**已确认（文件事实）**：[Settings](../../backend/app/core/config.py) 采用 Pydantic Settings，默认 env_file 为相对进程工作目录的 `.env.example`，不是自动读取 `.env`；可由进程环境变量覆盖。`.gitignore` 忽略真实 .env、保留示例。Compose 默认显式配置 Mock 和空模型 Key，宿主同名变量不会自动替换这些显式值。

**代码中发现但未运行验证**：通过 `LLM_BASE_URL`、`LLM_API_KEY`、`DEFAULT_LLM_PROVIDER=openai_compatible`、`DEFAULT_LLM_MODEL` 接入兼容模型；Embedding 有独立 provider/model 配置，但当前共用 base URL / Key。RAG_VECTOR_SIZE 应匹配真实向量维度，并审查旧 collection 兼容性。后续安全注入路径由部署配置确定，不在跟踪文件中填写真实 Key。

DATABASE_URL、REDIS_URL、QDRANT_URL、OpenSearch URL/认证、MinIO endpoint/认证都有配置入口，默认含开发用途连接/凭据。此处只列名称，不抄录秘密。尚待验证实际生效配置、网络、供应商模型能力、预算和端到端联调；本轮未读取敏感环境值或调用真实模型。

## 7. 测试安全

**已确认（文件事实）**：pytest 配置位于 pyproject，conftest 仅处理代理，没有统一独立数据库 Fixture；部分测试有 Mock Session 覆盖，不能推导全套安全。

**代码中发现但未运行验证**：`tests/test_auth_api.py` 自动 Fixture 使用应用 AsyncSessionLocal 修改/创建账户并 commit；评测 API 测试向本地服务创建用例/结果，随机 ID 不能替代数据库隔离或清理。API 测试默认端口也存在差异。

**尚待验证**：API 目标实例、数据库与开发是否物理隔离、Redis/Qdrant/OpenSearch/MinIO 命名空间隔离和失败清理。禁止据此运行现有集成测试；此前核验和 GOV-001 均未运行测试。

## 8. Alembic 与模型

**已确认（静态）**：四个迁移为单链 `9c9c22e1cf47 → 6b01_add_rag_retrieval_log → d62c219e9482 → e13_create_auth_account`，唯一代码 Head 为 e13_create_auth_account，无多个 Head。此前 AST 表名比对为模型 22 张、迁移创建 22 张，无表名差集。

**已确认（文档漂移）**：原 README 与 deployment_guide 的最终 Head 仍为 d62c219e9482；后续迁移 `e13_create_auth_account` 接在该版本之后，是当前代码迁移链的唯一 Head。本轮禁止修改这些历史文档。

**尚待验证**：真实数据库 alembic_version、列/约束/索引完整一致性、隔离库升级回退。表名一致不等于 schema 一致。本轮没有执行 Alembic、查询数据库或迁移。

## 9. 未跟踪报告保护

文件 `docs/项目技术深度分析报告.md` 原状保留，不移动、不覆盖、不暂存、不纳入提交。GOV-001 开始前 SHA256 与上次记录一致：

```text
5E12E9477F293C99A5850AC927EDABFDF05ADA66D71821B69C16882D43E5D63E
```

该文件仅作为本地参考，不是 GOV-001 交付物；本报告已独立记录关键事实，不依赖其被 Git 跟踪。结尾自检再次核对该哈希。本轮创建范围为 docs/upgrade-v2，Git 状态不能单独证明被忽略文件内容无变化，因此只报告实际命令与受限写入事实。
