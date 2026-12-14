# WS02-04-03-02 SSE 生命周期交付

状态：PENDING_REVIEW。基线：`9292a21b304e8fbd06d7cc4c134c20e13fdf92f9`。

## 实现

- 仅处理 `POST /api/v1/llm/chat/stream`。租户校验完成后显式关闭认证读取 Session，释放其连接；FastAPI 依赖的后续关闭仍保留。
- SSE 响应关闭时逐层关闭事件、Gateway 和 Provider 生成器；使用 AnyIO 取消屏蔽保护异步清理，原始取消或异常不会被清理异常替换。Provider 既有 HTTP Client 和 Stream 上下文负责关闭实际上游资源。
- 模型正常完成但成功日志失败时记录服务端错误，保留已生成内容及 `[DONE]`；模型错误的失败日志写入失败不覆盖原始异常。取消不写成功日志。取消状态未新增持久化字段。
- ModelCallLog 独立 Session、独立事务和 Case-aware Factory 未变更。非流式调用的日志失败语义未修改。

## 测试和证据

- 无数据库回归：60 项通过、0 失败、0 跳过；包含真实 ASGI 消息驱动的断开、主动取消、多个并发请求、生成器关闭、HTTP Client/Stream 替身清理和日志故障。1 条 Starlette/AnyIO 弃用警告。模型、HTTP 与部分 Session 为测试替身。
- 隔离 PostgreSQL：17 项通过、0 失败、0 跳过；项目 FastAPI 0.115.14、Starlette 0.41.3。包括 3 项 SSE 连接池测试、1 项 Case Factory 验证和 13 项既有事务回归。SSE Provider 是替身；部分既有回归使用模型或外部存储替身，不能作为真实模型、MinIO、Qdrant 或 OpenSearch 验证。
- SSE 三种情况均在生成期间断言认证连接已归还。正常和日志故障在流结束后各仅多一次日志连接 checkout；断流没有日志连接 checkout。独立读取完成后，正常、断流、日志故障 checkout/checkin 分别为 3/3、2/2、3/3，最终在用连接均为 0；对应日志记录数为 1、0、0，断流没有 `[DONE]`，日志故障仍有 `[DONE]`。
- 首次真实测试使用测试镜像预装 FastAPI 0.136.1、Starlette 1.0.0，3 项 SSE 测试因认证连接仍占用而失败；随后添加路由级释放，在该镜像及从现有本地环境临时提供的项目指定版本上分别重跑，均为 17 项通过。未安装或更新项目依赖。

## 隔离身份与清理

- Docker Context：`desktop-linux`；Engine：`48b806ba-e30d-48a2-be42-ae75c0bb41ec`。
- Run：`ws01st9cd180a2a944f427a5d8f99c`；Case：`ws02sse`；数据库、Owner、Runtime Role OID 分别为 `16402`、`16400`、`16401`。测试连接实际数据库、当前用户、数据库注释和上述 OID 与 Case 回执一致。
- 专属 Case Owner 执行现有迁移至 `e13_create_auth_account`；Runtime 对 `app` schema 的 CREATE 权限为 false。
- 容器 ID：`7370f2b0ee0c50e0deb54ef7d2ce6399c0f0025be6d1f98e54919dfd5e1d0a22`；网络 ID：`2869fb111c8c3c60a491f7362224cb281a793501afecf656f4f715776cdb3741`；专属卷：`ws01st9cd180a2a944f427a5d8f99c_test_postgres_data`。
- 正式 Case Cleanup 连续两次均返回 `CLEANUP_COMPLETED`。清理后独立数据库查询：数据库、Owner/Runtime Role、活动会话、未完成 Case 记录均为 0；凭据和辅助容器不存在。按已核验资源 ID 精确清理 Run 容器、网络、卷及 Bootstrap 后，独立检查上述资源和临时凭据均不存在。

## 遗留及边界

- 真实外部模型和网络服务未验证；测试使用本地替身模拟上游正常响应、异常与断开。
- 取消状态没有数据库字段，属于本任务明确排除范围。
- 现有旧 `test_llm_api.py` 按匿名业务调用设计，未作为认证后的真实回归证据；本轮使用真实认证的隔离 Case 和专项 ASGI 测试。
- 不涉及 Agent/Evaluation 事务重构、外部索引补偿或 WS02-05。

## 资源退出期间取消的补充修复

- 在 Stream、Client 及外层生成器的异步清理期间持有并等待清理任务；直接任务取消（包括连续取消）在清理结束后继续传播。清理期间新到的取消优先，已有模型异常通过异常链保留。清理失败会记录或向调用方暴露；清理本身失败时不能保证底层资源已释放。
- 无数据库回归 82 项通过、0 失败、0 跳过，含 Stream 和 Client `__aexit__` 内等待期间直接取消、模型异常与取消组合、两次取消、单层及双层清理失败和外层生成器清理；HTTP 上下文使用替身。1 条既有 Starlette/AnyIO 弃用警告。
- 本补丁未修改数据库、Session Factory 或连接池代码，未重跑此前的真实 PostgreSQL 测试；未连接真实模型服务。
