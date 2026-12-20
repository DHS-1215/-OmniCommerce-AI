# WS03-END-TO-END-COMPLETION-01 交付报告与 HANDOFF

2026-12-20 · WS-03 **IN_PROGRESS**。WS03-IMPL-01 保持 ACCEPTED。WS03-REAL-01 完成离线预检和宿主检查，正式执行受阻。没有达到 PENDING_ACCEPTANCE。

## 验收证据

| 层级 | 本轮结果 | 仍需取得 |
|---|---|---|
| Windows / Codex | DASHSCOPE_API_KEY 在 User 和执行进程 PRESENT，Desktop 中间进程未独立取证。Process、User、Machine 均未发现 LLM_API_KEY、JWT_SECRET_KEY、WS03_PROBE_ACCESS_TOKEN、WS01_CASE_RUN、WS01_CASE_ID、WS01_CASE_DATABASE_OID、WS01_CASE_ROLE_OID | 正式进程链、账户及租户、有效签名来源和只读凭据挂载 |
| Gateway | 合成子进程 RUNTIME_CHECK，calls=0，adapter_match=true。openai_compatible，https://ws-ywfba51dsg9nwh9w.cn-beijing.maas.aliyuncs.com/compatible-mode/v1 | 正式容器及 Backend 内的最终配置、默认路由、Case Readiness 均未验证 |
| Chat / Streaming | qwen4-max，Mock 验证非空响应、流增量、结束标记、Usage、异常中止 | 两项真实请求各 0 次，无上游认证、文本或流式回执 |
| Embedding | text-embedding-v3，Mock 检查单向量、有限值和实际返回长度 1024 | 真实请求 0 次，未实测维度 |
| ModelCallLog | 测试覆盖独立会话、回滚后读回、唯一记录、身份及 Usage 不一致、失败读回 | 未产生本轮正式 Request ID，无真实成功或失败日志、Usage、重复检查、事务和泄漏证据 |
| 费用 | 0/3 次，成本 UNKNOWN，未购买资源包 | 缺账户剩余额度、用完即停生效状态和三次合计不超过人民币 1 元的依据 |

[百炼免费额度说明](https://help.aliyun.com/zh/model-studio/new-free-quota/)说明开关默认关闭，须按模型确认。公开页面无法证明本 Workspace 的设置。不得用带费用的请求测试保护是否生效。

## PostgreSQL 现场与最小决策记录（提案，未实施）

Docker desktop-linux，Engine 48b806ba-e30d-48a2-be42-ae75c0bb41ec，与相关 Manifest 一致。正式 lifecycle.py check-state-root 返回 STATE_ROOT_VERIFIED。

- ws01st503967dd939ae2d4b4efc61f 的 Manifest 为 RUN_READY，容器 b033e26b81c685f53786d722f4ae2e94683a5c02c9343f021b040f9aaae99e38 退出码 255，RestartCount 0。历史 ws03verifyf01 回执 CLEANED。未恢复、复用或清理。
- ws01stf102760d42e1410c035658d6 及五个子 Run 均 PREPARED。对 PostgreSQL 子 ws01st3e5d771941fc201577b2429f 和父分别执行 lifecycle.py case --context desktop-linux --run RUN --case ws03e2e01 verify，依次拒绝 USE_PARENT_RUN、MULTI_RUN_NOT_READY。该 Case 名仅作验证参数。v3_multi_run.py 的 Run 和 Case 转换均遍历五组件，未启动。
- lifecycle.py prepare --service postgres --authorize-local-postgres 可生成独立身份。[Case 入口](../../../infra/test-safety/v3_case.py)在 Provision 前调用 require_ready。COORDINATION 和 ENROLLMENTS 为空，新身份无法获得已绑定的 VERIFIED 恢复记录。特殊兼容分支只匹配 ws01st55fef417e19b6bd873fa7337，不能移植到新 Run。提前创建会留下无法交付的资源。

**请 WS-01 责任方批准并登记一个新独立 V3 PostgreSQL Run 的精确身份**，或交付已登记的可销毁 Run。优先沿用现行协调、恢复和授权机制，禁止通配登记或跳过 require_ready。若需修改已验收合同，仅提议为新 Run 增加逐实例登记和撤销入口，保留锁、Engine、Manifest 摘要、容器启动身份、恢复 VERIFIED 和旧 Run 拒绝规则。修改前另审。错误绑定可能导致跨 Run 发凭据或误清理。前检确认唯一身份和撤销路径，后检核对 Owner、数据库及 Runtime Role OID、迁移、只读凭据、独立连接。失败时冻结漂移资源，仅对已核验的新身份执行 V3 回收并撤销授权。

## Broker 证据与管理员操作包

[FIX-012/013](../WS01-Secret-Broker-Host-Acceptance.md)为历史批准和验收依据。当前 OmniCommerceWS01SecretBroker 为 STOPPED、PID 0、WIN32_OWN_PROCESS、DEMAND_START、NT SERVICE\OmniCommerceWS01SecretBroker。SCM 映像和参数与记录一致。SID 类型 UNRESTRICTED，S-1-5-80-3176165715-686219541-860796021-2122724762-1222709336。指定管道 OmniCommerceWS01SecretBroker.v1 不可见，54947 无监听。未取得运行用户、DPAPI、mTLS、部署身份、Run Grant、发放及撤销证据。

已搜索 C、D 可访问目录、Git 路径历史、D:\omni-commerce-ai-ws01-handoff.zip 和 D:\WS01-02-backups。未找到原清单或两份 FIX012 脚本。候选 payload 本轮可列出 0 个文件。Broker-20261205-230918.py.bak 全摘要匹配批准入口 78F9E28ED9BF970CD52AC5628966D14673BB66ACDFD54CEE49EEEEECD94C84D3，仅覆盖一个文件。安装树及私有目录读取均为 Win32 5，安装版本、3,524 项内容、私有 ACL 及 Registry 未核验。

1. 制品保管人从原始归档恢复 payload.sha256、Launch-FIX012-GzipFix.ps1、Install-FIX012.ps1 至批准记录中的原路径。禁止从现安装树重建批准清单。三个完整批准摘要已固定在[只读核验脚本](../../../backend/scripts/Verify-WS03BrokerInventory.ps1)中。
2. 仅申请管理员一次只读核验。脚本 SHA-256 为 AD2AE9A6F7DED41D181B8F1030682DC9502702A638051DE5B5533E24BF6C05FB。管理员在可信、无 Profile 的 Windows PowerShell 中按下列方式核验同一批字节。普通权限负向实测在缺失清单处终止，完整匹配路径未实测。

~~~powershell
$b = [IO.File]::ReadAllBytes('D:\omni-commerce-ai\backend\scripts\Verify-WS03BrokerInventory.ps1')
$h = [Security.Cryptography.SHA256]::Create()
try { $v = [BitConverter]::ToString($h.ComputeHash($b)).Replace('-','') } finally { $h.Dispose() }
if ($v -cne 'AD2AE9A6F7DED41D181B8F1030682DC9502702A638051DE5B5533E24BF6C05FB') { throw 'Script drift' }
& ([scriptblock]::Create([Text.Encoding]::ASCII.GetString($b)))
~~~

3. 目标仅为 SCM、上述制品、Program Files\OmniCommerceAI\WS01\Broker 和 ProgramData\OmniCommerceAI\WS01\SecretBroker。脚本拒绝重解析点、清单异常和安装文件差异，输出版本与 ACL 供本机复核。ACL 含身份信息，不外发。只读操作无需回滚。若访问仍被拒，保持现场，不接管所有权。另按 WS-01 复核硬链接、File ID、逐项 ACL、Registry 身份与部署变更记录。清单一致本身不授权启动。
4. 全部复核通过后另请管理员批准原服务一次正常启动，不传 initialize，不运行安装器。复核新 PID 和实际服务 SID、管道 Owner/拒绝、同 PID 的 127.0.0.1:54947、DPAPI 和 mTLS、唯一新 Run Grant。错误授权有泄密风险。失败即停止发放，按合同撤销本轮凭据及 Grant，核对回执后由管理员恢复原 STOPPED 状态。未知身份保留现场。

## 恢复顺序与边界

- Case 管理方通过现有认证入口交付专用启用账户、租户 UUID 和受控 JWT 验签来源及 Token。只注入批准进程，不把值写入普通文件或命令行。用本工作区快照，显式覆盖 Compose 的 mock 默认值。探针禁用 dotenv，显式 LLM_API_KEY（含空值）优先，缺失时才映射 DASHSCOPE_API_KEY。Compose 默认空字符串会阻止映射，应在受控启动时完成注入。
- 在同一正式 Runtime 先运行 python -B backend/scripts/controlled_llm_probe.py --ws03-real-01 --runtime-check，再用 --case-readiness --tenant-id TENANT 替换 --runtime-check。前者只验进程内配置，后者只验隔离身份、认证和审计回滚。另核实各层环境来源，仅记录存在性与匹配结果。预检维度是目标值。
- 账户管理方交付北京 Workspace 两模型权限、额度保护、Embedding 按量价格和总费用上限的脱敏依据。前置全部通过才可按原交付命令执行一次 live。每项至多一次，30 秒、零重试、零 fallback，合成短输入。中断先按 Request ID 对账，禁止整批重跑或额外制造收费失败。成功按租户、请求、模型、操作、状态和 Usage 核对唯一记录，失败核验唯一 failed 行。
- 本轮未创建正式资源，无 Case Cleanup 或 Broker 撤销回执。两处专属 pytest 临时目录已删除。前后 Docker 容器 ID/名称/状态、网络 ID/名称和卷名清单一致。未独立验证历史数据库内部、秘密内容或全部受保护文件。后续须关闭 Runtime 和连接，执行正式 Case 撤销及 Cleanup，独立核验数据库、角色、会话、凭据挂载、网络、容器、卷和秘密残留，逐项对照历史身份。

## 工程验证及 Git

分支 feature/v2-governance-foundation，HEAD f92f58d63de2cb520ab14407979cab63438fc86c。初始跟踪 419、已修改 59、未跟踪 125，暂存为空。CONFIG-ALIGN-01 未发现独立同名任务文件，按工作区代码、部署测试与本轮任务核对。原 68 项对应三个文件现收集 74 项。新增运行时零调用检查、Adapter 偏差拒绝、空白 Chat 拒绝、返回维度记录与失败日志读回。

初跑 198 通过、4 失败、1 设置错误。补齐测试显式 Provider，改用已有含 opensearchpy 的 .venv-ws01 和唯一临时目录，203 通过。补充空白响应和两项 Adapter 偏差测试后 **206 passed**。在 backend 下的隔离测试进程中移除继承的 DASHSCOPE_API_KEY，执行如下命令。测试均为离线或 Mock。

~~~powershell
.\.venv-ws01\Scripts\python.exe -B -m pytest -q tests/test_controlled_llm_probe.py tests/test_ws03_parameter_boundary.py tests/test_ws03_deployment_config.py tests/test_ws03_settings_secret.py tests/test_llm_gateway.py tests/test_provider_stream_cleanup.py tests/test_audit_pool_isolation.py --tb=short --basetemp="$env:TEMP\ws03-e2e-$([guid]::NewGuid().ToString('N'))" -p no:cacheprovider
~~~

本轮增量共八个文件。backend/scripts 下 controlled_llm_probe.py 和 Verify-WS03BrokerInventory.ps1，backend/tests/test_controlled_llm_probe.py，docs/upgrade-v2/PROJECT_STATUS.md，workstreams 下 README.md、WS-03-LLM-GATEWAY.md、WS03-REAL-01-DELIVERY.md 与本报告。保留既存修改，无提交、推送或 WS-01/02 合同变更。
