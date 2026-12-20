# ADR WS01-02 · Secret Broker

- **状态** `ADR_ACCEPTED`
- **日期** 2026-12-05
- **范围** WS01-02 PostgreSQL 测试 Case 凭据与信任边界
- **审批人** 项目负责人，已批准架构和核心实现。正式服务、UAC、账户和 ACL、系统重启、Docker Run 及真实 Runtime 凭据交付和清理须另行授权。

## 背景与现有证据

WS01-02 当前为 `PARTIALLY_ACCEPTED`。隔离 PostgreSQL 已验证独立 Case 数据库、Runtime Role、双向连接拒绝和 SQL 生命周期恢复。Broker 侧证据来自测试替身。生产适配器需要调用方提供已认证传输，目前缺少可部署的传输、持久化服务和真实客户端身份验证。[项目状态](PROJECT_STATUS.md#14-ws01-02-case-凭据适配与-docker-审批方案)

| 资料 | 已有能力与边界 |
|---|---|
| 003D-C-ARCH 与 Identity Lab | 本次未在工作区定位到独立的 003D-C-ARCH 报告文件。依据任务历史中给出的架构议题与仓库收尾记录，保留独立 OS 身份、私有权威状态和已认证 IPC 的设计方向。Identity Lab 已关闭，现有记录证明遗留实例清理，缺少生产 Broker、DPAPI 重启恢复和 Docker 消费联调证据。[收尾记录](PROJECT_STATUS.md#8-identity-lab-收尾记录) |
| WS-01 治理和 V3 Run | 现有生命周期核验项目、资源归属和受保护的 Run 输入。Run Manifest 用于资源与执行证据，Broker 必须独立登记授权。PostgreSQL 控制库记录 Case 阶段、数据库及角色 OID、非秘密凭据 ID。[WS-01 治理](workstreams/WS-01-INFRASTRUCTURE.md) · [Run 生命周期](../../infra/test-safety/lifecycle.py) · [Case 生命周期](../../infra/test-safety/postgres_case.py) |
| 凭据适配器 | Provisioner 执行 `reserve`、`verifier`、`activate` 和 `revoke`。Runtime 的 `password` 请求体为空，并核对响应的 Run、Case 和凭据 ID。身份认证、发放政策、持久化及审计由服务端承担。[适配器](../../infra/test-safety/postgres_case_credentials.py) |
| HMAC 与 Bootstrap | HMAC 原语需要外部提供受保护的密钥，覆盖 PostgreSQL Bootstrap 用途。Compose 将每个 Run 的 Bootstrap 文件只读挂载，通过 `POSTGRES_PASSWORD_FILE` 初始化数据库，启用 Run 专用内部网络。审阅了配置和路径声明。现场秘密字节及文件 ACL 未纳入本轮核验。[HMAC 原语](../../infra/test-safety/secret_integrity.py) · [测试 Compose](../../docker-compose.test.yml) |

## 候选方案

| 维度 | A · 独立 Windows 服务 | B · 独立 Linux Broker 容器 |
|---|---|---|
| 权威边界 | Windows 专用服务账户、NTFS ACL 与账户范围 DPAPI。Registry 位于 Docker 文件共享范围之外 | 容器进程、专用网络和持久卷。当前共享 Engine 的管理员处于 Broker 和 Runtime 的共同信任边界 |
| 客户端身份 | Windows Provisioner 使用本机受限命名管道及有效令牌。容器 Runtime 使用短期 mTLS 身份 | 容器客户端统一使用 mTLS。主机 Provisioner 仍需受保护的客户端身份及可达通道 |
| 持久化 | 本地事务存储，Windows 服务管理器负责启动。需要服务账户配置文件和可恢复的密钥托管 | 持久卷加密，解封密钥由 Engine 外独立信任方交付。需要额外处理镜像、解封、挂载与备份 |
| 实施与运维 | 中等。复用已研究的 Windows 身份方向，需验证跨 Windows 与 Linux 的交付链 | 同一 Docker 网络便于接线。若要求保护 Registry 免受共享 Engine 管理员访问，则需要独立宿主和外部密钥服务，成本升高 |
| 复用范围 | 签发、交付、撤销及审计合同可供其它四类存储复用 | 同样可复用，存储服务各自仍需实现资源核验及权限回收 |

**推荐 A。** 将长期密钥和权威状态放在 Windows 专用服务账户边界内，复用现有 V3 Run 核验及 PostgreSQL Case 状态机。A 的采用条件是批准管理员信任边界，并验证 Docker Runtime 的身份引导、TLS 可达性和凭据消费。若必须防御同一 Engine 的管理者，A、B 在当前共享 Engine 均无法满足，届时需要另行批准独立受管执行环境。[Docker Engine 安全模型](https://docs.docker.com/engine/security/) · [Docker Desktop Windows 权限](https://docs.docker.com/desktop/setup/install/windows-permission-requirements/)

## 七项关键决策

### 1. 部署及权限

单机部署一个由 SCM 管理的 Windows Broker，使用专用虚拟服务账户及服务 SID。Broker 访问自己的存储、密钥和 IPC 端点。当前单机测试环境的 Provisioner 使用经过授权的 Windows 用户 SID，核验 V3 Run、控制启动与 PostgreSQL 生命周期，并管理获授权 Run 下的凭据。同一 Windows 用户下的所有进程视为同一可信主体。受信运维账户负责安装、备份和恢复，Runtime 获得其 Case 的数据面凭据。Broker 无 Docker socket 或 PostgreSQL 管理账号。安装与账户配置属于后续获准实施阶段。虚拟账户能否稳定加载 DPAPI 用户配置文件须实测。[Windows 命名管道访问控制](https://learn.microsoft.com/en-us/windows/win32/ipc/named-pipe-security-and-access-rights)

### 2. Private Registry

在服务账户独占的本地 NTFS 私有目录部署单写者 SQLite Registry，例如 `%ProgramData%\OmniCommerceAI\WS01\SecretBroker`。专用 SID 获得必要读写权限，受信恢复主体经受控维护流程访问。事务中保存 Run、Case、用途、凭据 ID、代次、授权主体、状态和审计。秘密与 verifier 在进入数据库前使用 AES-GCM 加密，关联数据绑定这些稳定标识及格式版本。数据库、事务日志和同机备份只接收密文及非秘密元数据。每个密钥版本由 Broker 账户范围的 DPAPI 封装，保留同一服务身份与同机配置文件，禁用机器范围回退。同机一致性快照和必要 DPAPI 材料用于服务或系统重启及同机损坏恢复。主机丢失时重新创建测试 Run 和凭据，跨主机密钥恢复不属于 WS01-02 验收。Registry 为凭据授权权威，受保护的 Run Manifest 和 PostgreSQL Case 表分别继续承担运行与数据库资源权威。[SQLite 原子提交](https://sqlite.org/atomiccommit.html) · [Windows DPAPI](https://learn.microsoft.com/en-us/windows/win32/api/dpapi/nf-dpapi-cryptprotectdata)

### 3. Run 与 Runtime 身份

Provisioner 经本机命名管道连接，DACL 明确允许获授权 Windows 用户 SID。服务端从连接取得实际 Windows 令牌，验证该 SID 和已登记的 Run 授权。客户端验证 Broker 服务端身份。拒绝远程连接，限制消息大小及超时。PID、可执行文件路径和请求自报身份不能替代令牌及授权验证。同一 SID 下的进程享有相同 Provisioner 权限，该用户须纳入可信主体。使用其他 Windows SID 的调用者应被拒绝。[Windows 命名管道客户端令牌](https://learn.microsoft.com/en-us/windows/win32/ipc/impersonating-a-named-pipe-client) · [命名管道权限](https://learn.microsoft.com/en-us/windows/win32/ipc/named-pipe-security-and-access-rights)

受信启动器验证 V3 Run、Case、容器完整 ID、镜像和网络后，经 Provisioner 管道请求 Broker 为该实例签发短期客户端证书。Broker 内部生成证书私钥并签发，将证书指纹、Run ID、Case ID、完整容器 ID、用途、代次、有效期和状态作为单条 Registry 绑定记录。Broker 内部签发密钥和 TLS 服务端私钥使用第 2 节密钥保护；Broker 生成并保存供客户端校验的服务端信任材料。只建设服务内的最小签发能力。受信启动器通过第 5 节通道将该实例客户端证书、私钥及服务端信任材料注入目标 Runtime，证书私钥不得复用于其他实例。

Broker 通过 mTLS 验证证书链、有效期、客户端持有私钥及服务端自身身份，再查 Registry 中的证书指纹和绑定状态，以登记的 Run、Case、用途及容器实例映射作授权。证书指纹和容器 ID 的登记关系是由可信启动器建立的逻辑绑定，mTLS 本身不证明对端当前实际容器 ID。Runtime 请求体仍为空，适配器复核响应身份。容器重新创建或证书续发前必须重新核验完整容器 ID 并登记新代次。Broker 的服务内撤销表记录指纹与代次，按每次请求检查有效期、代次、Case 状态和撤销状态，覆盖复用连接；撤销时关闭已关联的连接。故障或状态无法确认时拒绝发放，无需额外 CRL、OCSP 或外部 CA 服务。

### 4. Docker Desktop 信任边界

将 Windows Administrator、SYSTEM、Docker Engine 管理员、受信运维账户、Broker 管理员、受信启动器和获授权的 Provisioner 用户 SID 纳入可信范围。Engine 管理者拥有控制容器生命周期、执行检查与调试操作、附加进程以及管理 Engine 可访问挂载的能力，能影响 Runtime 中的秘密消费。共享 Docker Engine 不承诺隔离这些管理权限。同一获授权 Provisioner Windows 用户下的进程属于同一可信主体。Linux 容器中的 root 与 Windows 宿主机 Administrator 权限属于不同边界，宿主文件暴露还取决于 Desktop 后端身份和共享范围。普通 Runtime 之间的 Case 隔离须在受管配置下实际验收。[Docker Engine 安全模型](https://docs.docker.com/engine/security/) · [Docker Desktop Windows 权限](https://docs.docker.com/desktop/setup/install/windows-permission-requirements/)

### 5. PostgreSQL 凭据交付

Broker 为每个 Case 生成独立高熵密码和匹配的 SCRAM verifier。Provisioner 仅取得 verifier，通过现有 Case 控制流设置角色，并在实际数据库权限验证通过后激活。

最小交付路径由获授权 Provisioner 担任受信启动器。Broker 通过已认证本机管道，将新签发的单实例客户端证书、短期私钥和 Broker 服务端信任材料交给启动器。启动器紧接着重新核验目标完整容器 ID、Run、Case、镜像、网络及运行状态，然后通过 Docker Engine 对该容器的非 TTY 附着标准输入流，仅向预定初始化进程传递一份长度受限的身份材料。该进程读取后关闭标准输入，在内存中持有私钥，验证 Broker 服务端证书并建立 mTLS，通过空请求体的 `password` 接口取得客户端密码，直接交给同一 Runtime 进程的 PostgreSQL 驱动。传输使用内存缓冲并关闭回显和流量记录。任一步中断或目标身份变化时关闭流、撤销该证书代次并拒绝启动或交付。

这一设计依赖可信 Provisioner、Docker Engine 管理员和容器内初始化进程。受信启动器的容器 ID 核验与附着之间的竞争、目标流是否只达预定进程、明文是否被日志捕获，以及私钥是否被同容器其他进程读取，必须通过真实集成验证。无法证明时为阻断项。Case 间使用独立证书和容器边界，Runtime 无管理管道、Docker socket、共享秘密目录或其它 Case 私钥。客户端密码和私钥不得进入环境变量、命令行、普通日志、镜像、普通共享挂载或 Manifest。现有每 Run 的 Bootstrap 文件独立于 Runtime 密码。[Docker 标准输入流](https://docs.docker.com/reference/cli/docker/container/exec/) · [PostgreSQL 服务端 verifier 语义](https://www.postgresql.org/docs/16/sql-createrole.html)

专用内部网络上的 Runtime 到 Windows Broker 的 TLS 可达性尚未验证。实施时先验证受控通道，然后决定是否需专用转发端点。若需额外网络连接，必须单独审查其范围及对 V3 网络策略的影响。未经核验的连通性、私钥交付或 TLS 对端身份均阻断真实验收。

### 6. 凭据撤销与连接收敛

沿用 PostgreSQL Cleanup 的顺序。以已核验的数据库和角色 OID 关闭新连接及 Runtime 登录，撤销 CONNECT，销毁客户端连接池。Broker 将该 Runtime 的证书指纹及代次列入撤销状态，拒绝后续请求并关闭关联的 mTLS 连接。已有密码一经交付便可能被客户端缓存，阻止再次登录依赖数据库权限和角色状态。已有连接由所属客户端有界排空，存在会话即阻断删除，未知会话保留现场。当前阶段不自动终止会话。数据库和角色删除后，Case 进入 `CREDENTIAL_REVOCATION`。Broker 在同一事务使记录不可读取，删除在线加密材料、保留 Run/Case/凭据 ID 撤销墓碑和审计，并在提交后返回回执。同一 ID 的撤销可重复确认，已撤销绑定禁止重新发放。在线撤销不等同于备份介质的即时擦除，已获材料也无法从客户端内存收回。[PostgreSQL ALTER ROLE](https://www.postgresql.org/docs/16/sql-alterrole.html)

### 7. 重启、并发与恢复

| 场景 | 行为 |
|---|---|
| Broker 服务或 Windows 系统重启 | 在同一主机以原服务身份及配置文件解封，验证 Registry 模式、记录绑定和完整性，恢复状态与审计后才接收请求。失效会话重新验证。两类重启均须真实验收 |
| Registry 损坏或密钥缺失 | 拒绝发放，保留现场并从一致性备份恢复到隔离位置。恢复点可能遗漏撤销时，先以独立保留的撤销证据和实际数据库状态核对。仍无法证明未回滚的记录保持封锁，撤销或轮换相关凭据后才重新接通 |
| Provisioning 中断 | 按同一 Run、Case 和用途取得原凭据 ID，复用 verifier。先核对数据库状态和 ACL，再重复确认激活。缺少绑定、同名资源漂移或墓碑均拒绝 |
| Cleanup 中断或撤销失败 | 保持数据库侧拒绝连接及 `CREDENTIAL_REVOCATION`，重试同一 ID 并核对提交后的墓碑。回执缺失时保留待处理阶段。审计服务故障时停止新交付 |
| 并发请求 | Registry 以 Run、Case、用途唯一约束和事务提交序列化变更。权限判断、审计与状态变更在提交边界绑定，撤销提交后的新读取拒绝。在途或已交付材料由数据库侧收敛。PostgreSQL 继续用现有 advisory lock，跨系统以幂等重试恢复 |
| 主机丢失 | 不迁移 DPAPI 密钥和旧凭据。新主机创建全新测试 Run 和 Case 凭据，旧 Run 资源按其所在环境的受控清理规则另行处置 |

审计只登记主体、请求 ID、Run、Case、用途、凭据 ID、代次、操作、时间和结果，覆盖授予、拒绝、读取、撤销及恢复。需要用于防回滚的撤销证据应有独立备份或导出。宿主机管理者仍能影响本机日志，因此本 ADR 不声称本机日志具备对管理员防删能力。

## 部署拓扑

```mermaid
flowchart LR
    P["受信 Windows Provisioner"] -->|"本机命名管道与 Windows 令牌"| B["Windows Broker · 专用服务 SID"]
    B -->|"受限文件访问"| S["私有 Registry · 密文与审计"]
    B -->|"账户范围解封"| K["DPAPI 密钥封装"]
    P -->|"V3 核验与受控启动"| E["受信 Docker Desktop Engine"]
    subgraph R["专用 PostgreSQL Run 内部网络"]
        A["Case A Runtime"]
        C["Case B Runtime"]
        D["PostgreSQL · 独立 Case 库与角色"]
        A -->|"A 的 SCRAM 身份"| D
        C -->|"B 的 SCRAM 身份"| D
    end
    E --> R
    A -->|"A 的 mTLS 身份"| B
    C -->|"B 的 mTLS 身份"| B
    P -->|"受控 Bootstrap 与 Case 管理"| D
```

## 实施阶段和验收标准

1. **项目负责人审批。** 确认 Windows 服务与账户、授权 Provisioner 用户 SID、管理员信任范围、私有存储与同机恢复责任，以及真实 Docker 验收的后续授权方式。审批后才更新 ADR 状态。
2. **宿主机单独验收。** 在独立目标验证 ACL、命名管道真实对端令牌和非授权 SID 拒绝，确认同一授权 SID 的进程共享 Provisioner 权限。验证 DPAPI 跨服务重启及 Windows 系统重启、同机备份恢复、并发、审计与脱敏。注入 Registry 和密钥不可读、磁盘异常、回执丢失及备份回滚。恢复前维持停止交付。
3. **Runtime 交付验收。** 用 A/B 独立客户端验证证书串用、伪造请求字段、错误 Run、错误 Case、过期及撤销拒绝。验证短期私钥实际只进指定实例，连接时验证 Broker 正确证书，检查配置、进程参数、挂载和输出无秘密。记录内部网络可达性和有限转发范围。
4. **PostgreSQL V3 集成。** 单独授权后使用全新隔离 Run。等待真实 Broker 和传输验收通过后，执行 A/B 本库 SCRAM、双向跨库拒绝、权限矩阵、重复发放、重启、Cleanup 中断和缓存密码拒绝。核对实际登录日志、Case 阶段及撤销证据，复验现有 Run 未受影响。所有门槛通过后再复审 WS01-02 的验收状态。[现有 Docker 验收方案](PROJECT_STATUS.md#14-ws01-02-case-凭据适配与-docker-审批方案)

## 风险与未解决事项

- **阻断真实集成。** 虚拟账户 DPAPI 配置文件跨服务和系统重启、同机恢复材料保管、客户端证书签发与撤销、标准输入流的目标绑定，以及 Windows 与 Docker 的 TLS 可达性均需验证。若 DPAPI 无法在批准的服务身份下恢复，回到架构审批选择受控密钥来源。
- **部署信任待批准。** 需要确认获授权的 Windows 用户 SID、实际 Engine 控制主体及受信运维账户，并接受同一用户进程共享权限的单机威胁模型。若需对 Engine 管理者隔离，必须变更执行环境。
- **恢复边界。** Registry 端撤销与 PostgreSQL 删除没有跨系统原子事务，按阶段恢复。管理员级并发修改、异常断电、密钥泄露和旧备份还原应分别验收。未确认的状态封锁交付。

## 对后续工作组的影响

WS01-03 至 WS01-07 按既有计划独立验收。WS01-03 Redis 可复用身份发放和审计，仍需验证 ACL 用户、Key 与 Channel 隔离。后续 Qdrant、OpenSearch 与 MinIO 可复用同一凭据合同，分别核验 Collection、Index 和 Bucket 的权限及回收。其余 WS-01 子阶段沿用各自交付门槛。当前仓库未定位到 WS01-04 至 WS01-07 的正式编号映射，本 ADR 不分配编号，也不批准这些阶段的实施。下表另列治理文档中 WS-03 至 WS-07 工作组的影响。

| 工作组 | 影响 |
|---|---|
| WS-01 存储隔离 | Redis、Qdrant、OpenSearch、MinIO 可复用授权、凭据交付、撤销墓碑和审计合同。各存储独立验证资源绑定、权限粒度和回收行为 |
| WS-03 LLM Gateway | 测试客户端可复用 Runtime 身份及审计约定。模型 Provider 凭据范围由 WS-03 另行批准 |
| WS-04 RAG | 可消费后续验收的存储 Case 身份。索引与集合权限粒度仍由相关存储及 RAG 合同决定 |
| WS-05 Agent Runtime | 可复用测试凭据接口与撤销信号。产品调度、任务恢复和生产凭据由 WS-05 自行决策 |
| WS-06 Multi-Agent | 多 Agent 测试按授权 Case 发放运行实例身份。Agent 间授权和跨租户规则仍由 WS-06 定义 |
| WS-07 Evaluation | 测试可关联 Run、Case 和非秘密审计事件，评测报告只使用脱敏字段 |
