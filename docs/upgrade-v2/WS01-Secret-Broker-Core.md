# WS01-02 Secret Broker 核心与部署验证

项目负责人已批准 [ADR](ADR-WS01-Secret-Broker.md) 及核心实现。正式服务部署和 Docker 验收仍待单独授权。

核心代码位于 [Registry](../../infra/test-safety/secret_broker.py)、[Windows SCM 与 Named Pipe](../../infra/test-safety/secret_broker_windows.py) 和 [mTLS 传输](../../infra/test-safety/secret_broker_transport.py)。安装测试依赖使用 [Broker 依赖清单](../../infra/test-safety/broker-requirements.txt)。现有 Case 使用 `ProvisionerCredentials(PipeTransport(...))`，Runtime 使用 `RuntimeCredentials(RuntimeTransport(...))`。两条通道均有请求大小和时限限制。Windows 管道从实际客户端令牌取得 SID，客户端依据管道对象 Owner 核验服务身份。TLS 双向校验证书，并按指纹完成 Registry 授权。Runtime 每条 TLS 连接只允许一次请求，交付与撤销共用锁。

源码新增固定范围的 `ADD_RUN_GRANT`。仅允许 Named Pipe 实际令牌 SID `S-1-5-21-132827112-4062629672-303359464-1001` 授予 Run `ws01st7b2cfa0d90f8480ba130f717` 同一 SID。请求不接受路径或其他字段。服务在投递锁内校验现有配置、原子发布并确认 ACL 和内容后更新内存；替换结果不确定时封锁授权并停止服务。运行中已部署的旧版 Broker 不包含此操作。正式启用需先经批准部署新版服务制品；独立测试通过不构成正式部署或授权成功。

Registry 以 SQLite 事务保存凭据 ID、状态、证书和审计。加密内容包括 Case 密码、SCRAM verifier 和 Broker 签发及服务端私钥。DPAPI 采用同机用户范围。初始化须显式执行且不能覆盖数据库。首次启动还写入经 DPAPI 保护的 `registry.identity`，绑定 Registry 的绝对路径、卷设备号和文件 ID。正常启动复查 ACL 及登记身份，并在 Registry 使用期间持有拒绝删除和重命名的文件句柄。断开的签发请求重试时会签发新代次，并撤销上一代。撤销后的 Case 保留墓碑，证书续发、请求和重复初始化均以已登记状态为准。缺失身份记录或 Registry 被替换时拒绝启动。同机备份复制也可能改变文件 ID，需要先核实旧身份、备份和撤销记录，再决定如何恢复。启动流程不会自动重新绑定。

## 正式宿主机验收范围

待授权对象限于 `OmniCommerceWS01SecretBroker`、虚拟账户 `NT SERVICE\OmniCommerceWS01SecretBroker`、固定本机管道 `OmniCommerceWS01SecretBroker.v1` 及 `C:\ProgramData\OmniCommerceAI\WS01\SecretBroker`。正式 Python 服务宿主和实现须从受保护位置加载。目录和配置须满足现有 Owner 与 DACL 规范。配置文件为同目录 `broker.json`，只包含明确 IPv4 监听地址 `host`、端口 `port`、服务端证书名称 `server_name` 和 Run 到授权 SID 数组的 `grants`。宿主机验证先限定 loopback。针对 Docker 的监听地址在网络验收授权时确定。

部署审查应核对 pywin32 服务类注册、虚拟账户和 Service SID，再从 SCM 启动时显式传递一次性 `initialize` 参数。正常重启不传该参数，缺失、损坏或无法解封的 Registry 必须拒绝启动。证书有效期届满、同机恢复失败、Broker 不可达或目标校验失败均停止交付。参见[宿主机检查与分步授权](WS01-Secret-Broker-Host-Acceptance.md)。

第二阶段普通权限预检重新验证了候选清单全部 3,524 个文件和 Broker 依赖导入。SCM 对目标服务返回 1060，目标目录、管道和端口暂无冲突。正式服务安装与服务级验证仍等待单独授权。

## Docker 与 PostgreSQL 验收边界

现有 [候选 Run](PROJECT_STATUS.md#14-ws01-02-case-凭据适配与-docker-审批方案) 仍用于后续审批。只有经过核验的启动器才能在正式授权后把内部签发的证书与私钥交给指定容器。核心实现提供签发、撤销和 TLS 消费接口。Docker 标准输入直达初始化进程、预期服务端的 TLS 可达性、容器重建后的代次撤销和秘密泄漏检查尚无现场证据。正式 Docker 验收必须包含两向 Case 命令拒绝、数据库角色和凭据回收、断点重入以及现有 PostgreSQL Run 的保护快照。

受信 stdin 入口和 Linux Runtime 已落地。原生 PostgreSQL 和测试 Broker 的真实 mTLS 验证了连接与拒绝路径。正式 Docker 网络、指定容器的进程绑定和恢复仍列入[集中审批](WS01-PostgreSQL-Case-Acceptance.md#runtime-实现和本轮审批材料)。
