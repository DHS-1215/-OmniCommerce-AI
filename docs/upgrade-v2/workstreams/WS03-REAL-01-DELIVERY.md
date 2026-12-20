# WS03-REAL-01 执行记录

2026-12-20 更新：[WS03-END-TO-END-COMPLETION-01 交付与交接](WS03-END-TO-END-COMPLETION-01.md)。CONFIG-ALIGN-01 后 Chat 和 Streaming 均为 `qwen4-max`，Embedding 为 `text-embedding-v3`，目标 1024 维。以下旧模型和现场状态仅作历史记录。正式调用 0 次。

当前状态为 **BLOCKED**。总控已批准 DashScope `openai_compatible / text-embedding-v3`，向量维度为 1024。本轮未发送真实模型请求，未创建 PostgreSQL Run 或 Case。WS-03 维持 `IN_PROGRESS`。本轮结果见[总控裁定续办](#总控裁定续办)。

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

部署指南包含 `text-embedding-v3` 示例，但示例本身不能证明本次已获批准的模型映射、当前注册或供应商能力。后续仍须确认该目标。原受控探针丢弃 Streaming 文本增量，报告无法证明非空增量；下面记录了后续定向修复。

后续定向修复：受控探针记录非空文本增量数量而不输出文本；受控 Streaming 在未收到 `[DONE]` 时返回失败，空流不能报告成功。该完成标记检查仅作用于受控探针，普通业务 Streaming 默认行为保持不变。HTTP 替身下探针测试 38 passed、Gateway 与独立事务测试 20 passed、SSE 生命周期测试 15 passed；不构成真实 Provider 或真实 PostgreSQL 证据。首次使用不完整的 `.venv` 收集 SSE 测试因缺少 `opensearchpy` 失败，改用现有 `.venv-ws01` 后通过。Key、Token、正式 Case 和真实模型调用仍未完成。

## 本轮阻断修复复核

- 在父 Run 和 PostgreSQL 子 Run 的锁内核对 Docker Engine、封存输入、配置合同和资源空闲状态，为子 Run `ws01st3e5d771941fc201577b2429f` 交付独立随机 Bootstrap。ACL、单硬链接、文件身份和 Git 忽略检查通过，记录中未保存密码。
- Bootstrap 交付后，正式 CLI 对该子 Run 的 `create-only` 仍返回 `USE_PARENT_RUN`。父、子 Run 均为 `PREPARED`。WS-01 仍须交付符合 PostgreSQL-only 约束的获批生命周期及 Case 凭据交付路径。
- `LLM_API_KEY` 与 `WS03_PROBE_ACCESS_TOKEN` 在进程、用户及系统环境中均缺失。账户和租户待受控注入后核验。Windows Broker 为 `STOPPED`。受保护的服务入口文件读取和 SCM `SERVICE_START` 句柄申请均被拒绝，后者返回 Win32 5。部署制品与运行时服务身份待授权运维核验。
- 使用临时合成配置通过 Chat、Streaming 和 Embedding 路由 Dry Run，真实调用数为 0。候选 Embedding 映射为 `openai_compatible / text-embedding-v3`，公开接口标明默认 1024 维。本次项目审批、实际工作空间访问和真实向量结果仍待确认。[阿里云百炼 OpenAI 兼容 Embedding 接口](https://help.aliyun.com/zh/model-studio/embedding-interfaces-compatible-with-openai/)

## 复用正式 Broker 的运维核对

- FIX-012 GZip 修正版为已获批的一次性安装和首次初始化记录。FIX-013 正式接口验收为 21 项通过。当前 SCM 的 `WIN32_OWN_PROCESS`、`DEMAND_START`、`UNRESTRICTED`、映像命令行和虚拟账户均与安装记录一致。[FIX-012 安装及 FIX-013 接口验收](../WS01-Secret-Broker-Host-Acceptance.md#fix-012-获批续装结果)
- 登记位置缺少原 3,524 项 `payload.sha256`，批准摘要为 `26FD2CBB7958C6742A08C7D864E223FB87A510BB37172D0066339FF80D343BFF`。登记位置也缺少 `Launch-FIX012-GzipFix.ps1` 和 `Install-FIX012.ps1`。原候选 `payload` 仅剩 `python.exe`，其 SHA-256 与批准记录一致。正式安装路径仍拒绝当前身份读取，无法验证完整已装文件清单或实际安装版本。现有服务停在启动前，未改动安装制品、ACL 或 grants。
- 现场 SCM 为 `STOPPED`、PID 0，正式进程探针返回 `BROKER_NOT_RUNNING`，指定 Named Pipe 和 TCP 54947 均无活动端点。实际进程 SID、IPC、监听归属、私有文件访问和共享锁访问待管理员用完整批准清单复核并通过 SCM 正常启动后核验。
- 凭据来源追加核对了 `backend/.env` 和 Windows Credential Manager 中相关目标的名称，未找到可用注入来源。隔离 Case 仍未交付，正式账户 Token 尚无法核验。本轮建议使用 DashScope `openai_compatible / text-embedding-v3`，待正式映射记录。真实 Provider 请求数为 0。
- 追加检索 WS-01 交接压缩包、Broker 备份目录和下载目录。交接包没有批准清单或 FIX-012 安装脚本。发现一份与 FIX-012 记录的 Windows 入口文件摘要一致的源码备份，覆盖单个制品。现存历史收尾脚本包含正常重启和异常退出试验，本轮未执行。历史 WS03 独立 Run 的 Manifest 仍为 `RUN_READY`，实际容器为 `Exited (255)`，且当前无协调绑定或获批恢复登记。只读复核完成，未操作历史 Run。

## 总控裁定续办

### 已交付的执行入口

`--ws03-real-01` 固定 DashScope 端点及三项操作顺序。Chat 和 Streaming 使用 `qwen-turbo`，Embedding 使用正式批准的 `text-embedding-v3`，显式请求并检查 1024 维。单次执行先通过租户和审计检查，各操作最多一次，使用 30 秒 Provider 超时、零重试、零 fallback。Streaming 需要非空文本增量及结束标记。探针独立读回每个 Request ID 的唯一成功 ModelCallLog，核对 Provider、上游模型、操作及 Usage。缺失 Usage、Usage 不一致或审计失败会阻止整批报告成功。结果仅输出请求标识、状态和数值用量等验收数据。成本保持 `UNKNOWN`。

以下命令在正式 Case Runtime 中使用已核验的应用解释器和代码快照。第一条可在宿主应用解释器执行，第二条只需 Case 和认证配置，第三条等待全部运行前置交付。租户参数来自 Case 内已核验的账户。若真实执行中断，按报告的 Request ID 和已记录的 Provider 调用先对账，再决定后续操作。

```text
python -B backend/scripts/controlled_llm_probe.py --ws03-real-01
python -B backend/scripts/controlled_llm_probe.py --ws03-real-01 --case-readiness --tenant-id <case-tenant-uuid>
python -B backend/scripts/controlled_llm_probe.py --ws03-real-01 --live --authorize-live --tenant-id <case-tenant-uuid>
```

Case Readiness 使用正式认证依赖读回 active 账户和租户，使用独立审计 session 插入临时行并回滚，再从另一个 session 核对该行不存在。它不会触发 Provider 路由或调用。

### 正式 PostgreSQL 入口证据

| 路径 | 当前证据 |
| --- | --- |
| 历史 WS03 独立 Run `ws01st503967dd939ae2d4b4efc61f` | Manifest `RUN_READY`，实物 `Exited (255)`。只读核对得到 `PG_COORDINATION_NOT_APPROVED`。按裁定保留现场。 |
| 已验收独立兼容 Run `ws01st55fef417e19b6bd873fa7337` | `postgres_recovery.require_ready` 只对这个固定 ID 保留旧兼容分支。既有交付记录确认其 Case 和 Docker 资源已回收。当前保留 `RUN_READY` Manifest，正式 `case verify` 返回 `PROJECT_CONTAINER_SET_INVALID`。 |
| 其他新建独立 PostgreSQL Run | `lifecycle.py case` 经 `v3_multi_run.dispatch_cli` 进入 `v3_case.execute`，再调用 `postgres_recovery.require_ready`。该路径要求固定协调绑定和 `VERIFIED` 恢复记录，当前 `COORDINATION` 和 `ENROLLMENTS` 均为空。旧宿主 CLI 的 `postgres_local_entry.execute → verified_run → require_ready` 仍应用同一门禁。 |
| 父 Run `ws01stf102760d42e1410c035658d6` 和 PostgreSQL 子 Run `ws01st3e5d771941fc201577b2429f` | 状态根、父锁下的 Engine 及五个子身份核对通过。父与各子均为 `PREPARED`，五项 Docker 资源均不存在，PostgreSQL Bootstrap ACL 和文件身份复核通过。子 Run 正式 `case verify` 返回 `USE_PARENT_RUN`，父入口返回 `MULTI_RUN_NOT_READY`。父 Run 的 `run_transition` 和 `case_transition` 均遍历五个服务。 |

代码和历史证据见 [统一 CLI](../../../infra/test-safety/lifecycle.py)、[父 Run 调度](../../../infra/test-safety/v3_multi_run.py)、[V3 Case](../../../infra/test-safety/v3_case.py)、[旧入口身份核验](../../../infra/test-safety/postgres_local_attestation.py)、[恢复门禁](../../../infra/test-safety/postgres_recovery.py)及[兼容 Run 回收记录](WS02-POOL-CONTENTION-CLOSEOUT.md)。

### 外部交接与验收缺口

| 责任人 | 最小必要操作 |
| --- | --- |
| WS-01 责任方 | 交付一个获批、可销毁且可由现有正式 CLI 执行 Provision、Verify、Cleanup 的 PostgreSQL-only Case。提供 Run、Case、数据库和 Runtime Role OID、已核验 Runtime 与只读凭据交付、网络身份、适用迁移版本，以及独立残留核验入口。 |
| DashScope 凭据保管方 | 仅向获批 Case Runtime 的探针进程注入允许相应 Chat 和 Embedding 模型的一枚现有 `LLM_API_KEY`。 |
| 隔离 Case 账户管理方 | 在该 Case 中准备已启用的专用账户与租户，通过现有认证入口取得有效访问 Token，受控注入 `WS03_PROBE_ACCESS_TOKEN`。提供租户 UUID，并确保 Runtime 使用该 Case 应用的受控 JWT 验签配置。 |
| Windows Broker 管理员 | 依据 FIX-012/FIX-013 及原批准清单完整核验已装制品和服务配置，并按总控安排处理现有服务。现场保持 `STOPPED`。 |

Case Runtime 需继承 `WS01_CASE_RUN`、`WS01_CASE_ID`、`WS01_CASE_DATABASE_OID`、`WS01_CASE_ROLE_OID` 和正式只读 Case 凭据挂载。两项外部凭据只进入获批进程环境。真实 E2E 尚缺三次 Provider 回执、真实 Usage 及对应 ModelCallLog、当前 Case 的审计与事务结果、真实运行脱敏和异常证据，以及正式 Cleanup 和独立残留复核。本轮不启动 WS-01 开发，未对历史 Run、Broker、ACL 或服务授予做变更。

### 本轮本地验证及提交边界

- 固定配置 CLI Dry Run 返回三个已解析操作和 1024 维，调用计数为 0。
- 新增定向测试 10 项全部通过，覆盖三项独立调用、固定路由与维度、Usage 不一致及缺失、上游异常脱敏及零重试、无 Key 的提前拒绝、审计回滚读回、零调用 Case Readiness、持久化回执身份检查。既有已通过测试未重跑。
- 本轮提交范围为 [探针](../../../backend/scripts/controlled_llm_probe.py)、[探针测试](../../../backend/tests/test_controlled_llm_probe.py)和本执行记录。验证基于当前工作区已验收的 WS03-IMPL-01 Gateway、Router 和审计基线，其中仍有既存未提交内容。正式 Runtime 需使用包含该基线的同一代码快照。该提交不代表 Git HEAD 的独立部署制品已经验证。
