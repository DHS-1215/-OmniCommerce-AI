# WS03-REAL-01 执行记录

状态：BLOCKED。负责人已授权真实 Provider E2E。本次未发送真实模型请求，未创建 PostgreSQL Run 或 Case，不具备提交负责人验收的条件。WS-03 维持 IN_PROGRESS。

## 历史目标与本轮路由

历史窗口 12 记录 Chat 使用阿里云 DashScope 的 OpenAI-compatible 协议、Provider ID `openai_compatible`、模型 `qwen-turbo`。窗口 12 是历史业务链路验证，不是本次 E2E 证据。仓库配置示例的端点为 `https://dashscope.aliyuncs.com/compatible-mode/v1`；当前仓库默认 Provider 和模型为 Mock。

本轮在独立进程中仅使用合成环境配置，将 Chat 默认路由设置为 `openai_compatible / qwen-turbo`，没有注入真实密钥。受控探针帮助命令成功；Chat 和 Streaming 的 Dry Run 返回 `{"mode":"DRY_RUN","calls":0,"operations":["chat","stream_chat"],"cost":"UNKNOWN"}`。这仅证明该合成配置下的路由登记，不能证明当前实际部署配置、供应商能力或真实请求。历史 Embedding 的供应商模型及当前明确登记尚未确认；以同一模型运行 Embedding Dry Run 返回拒绝，不能据此推定该供应商支持或不支持此操作。

本轮工作进程中 `LLM_API_KEY`、`WS03_PROBE_ACCESS_TOKEN` 和 WS-01 Case 身份变量均不存在。只检查了变量是否存在，没有读取实际密钥或 Token。账户状态、认证租户和受控注入仍待核验。授权限制为 Chat、Streaming、Embedding 各最多一次，总计最多三次，超时 30 秒，重试和 fallback 为零。未发现历史数值费用上限，成本为 UNKNOWN。

## PostgreSQL 门禁

WS03-PG-RUN-PROVISION-01 的历史 Run 是 `ws01st503967dd939ae2d4b4efc61f`。本轮只读观察其容器为 `Exited (255)`，遵照本任务禁止操作该历史异常 Run 的要求，没有启动、恢复或清理它。

新的独立 V3 PostgreSQL Case 也不能直接完成：当前工作区的 `v3_case.execute` 对独立本地 PostgreSQL Run 调用 `require_ready`，要求已登记的协调绑定和 VERIFIED 恢复记录；`postgres_coordination.COORDINATION` 和 `postgres_recovery_records.ENROLLMENTS` 均为空。新 Run 的随机身份无法匹配固定登记项，不能因创建成功而推定 Case 可用，也不能绕过门禁或修改 WS-01。没有创建新 Run、Case、数据库或角色。Case OID、迁移、业务及审计连接、审计读写、事务和 Cleanup 均未执行。

## 调用与证据

| 项目 | 状态 |
| --- | --- |
| Chat、Streaming、Embedding 真实请求 | BLOCKED；本轮真实请求数 0 |
| ModelCallLog 独立持久化及 Usage | NOT VERIFIED |
| 向量数量、index、维度和有限数值 | NOT VERIFIED，缺少已登记的真实 Embedding 模型 |
| 成本、币种和价格来源 | UNKNOWN |
| 异常及密钥脱敏替身回归 | 未重跑；本轮未修改探针或 Gateway，不以历史测试作为本轮执行 |
| Case Cleanup 与残留核验 | 不适用，本轮没有创建 Case |

探针目前丢弃 Streaming 内容增量，无法单凭其报告证明收到非空增量；adapter 遇到异常 EOF 的最终完成判定也需要在正式技术审查中核对。本次没有修改代码或把替身证据当成真实 Provider 证据。

## 后续解除阻断

需提供可用的受控 API Key 和账户 Token 注入、经认证的隔离 Case 租户、已登记的真实 Embedding 模型及可用的正式 V3 Case 路径。协调和登记问题由 WS-01 责任方处理，未获解除前不得发送真实模型请求。上述操作不需要重新确认本次 E2E 的既有授权，但仍须满足正式生命周期和审计门禁。

## 环境续办记录

原父 Run `ws01stf102760d42e1410c035658d6` 已通过正式 Multi-Run `prepare --run` 从 `PREPARING` 续办至 `PREPARED`；PostgreSQL 子 Run `ws01st3e5d771941fc201577b2429f` 为 `PREPARED`。宿主 CLI 在仓库外隔离环境补齐 YAML 后可以运行。父 Run 的 `create-only` 实际返回 `MOUNT_CONFIG_INVALID`：PostgreSQL 子 Run 所需的 Bootstrap 文件不存在。单独对该子 Run 执行正式 `create-only` 实际返回 `USE_PARENT_RUN`。本轮要求只处理 PostgreSQL 子组件，现有父 Run 转换会处理全部五个组件，不能通过内部调用绕过父 Run 门禁。

当前未创建该子 Run 的 PostgreSQL 容器或 Case，因此没有 Case Verify、Runtime 凭据交付、ModelCallLog 数据库核验或 Cleanup 回执。Windows Secret Broker 服务检查为 STOPPED；当前执行身份不能读取其受保护安装目录，部署制品和运行时服务身份尚未核验。进程环境中的 `LLM_API_KEY` 与 `WS03_PROBE_ACCESS_TOKEN` 均为 MISSING，未读取秘密值。真实 Provider 请求数仍为 0。

部署指南包含 `text-embedding-v3` 示例，但示例本身不能证明本次已获批准的模型映射、当前注册或供应商能力。后续仍须确认该目标。当前受控探针丢弃 Streaming 文本增量，报告无法证明非空增量；真实验收前须解决证据缺口，并保持现有重试和审计合同。
