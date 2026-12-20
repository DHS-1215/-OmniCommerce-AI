# WS01-02 PostgreSQL Case 最终验收与集中审批

状态为 `PARTIALLY_ACCEPTED`。真实 Windows Broker 接口、宿主机 mTLS、证书过期及撤销已有 FIX-013 证据。以下结果按环境登记。

### 本次最终执行口径

正式 Registry 隔离备份恢复和 Windows 整机重启均为 `DEFERRED`，移交 WS-08。维护窗口必须保留撤销证据和保护 Run 基线。当前验收仍要求指定 Broker 的正常停启及基于已核验进程句柄的异常退出恢复，证明同一正式 Registry 的身份、SQLite、DPAPI、凭据 ID、证书代次与墓碑跨进程持久。本文早期审批材料中涉及正式 Registry 备份、隔离还原及 Windows 重启的操作，均从本次执行清单撤出。严禁直接复制运行中的 SQLite 主文件或修改正式 Registry 身份绑定。

本轮授权后按以下顺序执行。先完成 Broker 停启和异常恢复；再通过 V3 Prepare、Create Only 获得固定候选内部网络，登记探测容器完整 ID、镜像、网络与实际解析地址，仅对 `host.docker.internal:54947` 发起无凭据 TCP 探测。TCP 失败时，正式凭据交付停止。TCP 通过也须验证 TLS 信任链与实际服务端 SAN，预期验证名为 `127.0.0.1`（连接目标名与 TLS 验证名分别记录）。不修改监听范围、证书验证或路由策略。然后才构建 Runtime 镜像、启动候选 PostgreSQL、核验 A/B Runtime 完整身份、执行定向 stdin 交付、真实 SQL、撤销、会话排空和异常恢复。最后按已有资源清单逐项回收并归档完整回归。

**固定候选 Run 的授权须只读核对。** 正式安装时记录的 Broker grants 仅有宿主机验收 Run `ws01st88de801455df4859a7243b91`。本轮普通权限无法读取正式配置，不能确认 `ws01stc49521274349f7bf0002ab66` 已获发放权。执行前必须由获准身份仅核对此候选 Run/SID 的既有授权。若缺失或不可核实，定向签发及后续正式 SQL 集成保持 `BLOCKED`。本次不增加 grants、不借用宿主机验收 Run、不试发凭据来探测配置。此前材料中的新增候选 Run grant 不在本次审批范围。

本次提交审批范围为指定 Broker 停启/异常恢复、固定候选 V3 Run 和临时探测容器、Runtime 构建和 A/B 容器、已确认既有授权前提下的凭据交付和真实 SQL、故障恢复及按完整身份回收。前置条件不满足即保留现场。全部强制项真实通过后提交 `PENDING_ACCEPTANCE`，由技术审查与项目负责人确认后再交接 WS01-03。

| 范围 | 本轮证据 |
| --- | --- |
| Windows 完整回归 | 256 项发现，247 通过，9 项原生 SQL 跳过，0 失败 |
| PostgreSQL 16.15 原生回归 | 临时 Ubuntu 用户集群仅监听 0700 Unix Socket。20 项通过，补齐 Windows 跳过的 9 项真实 SQL。两环境合计 256 个不同用例通过。原生环境使用临时 Broker 或测试凭据 Provider |
| 已建立连接与撤销 | 新增断言证实 `CLEANUP_INTENT` 后数据库禁止连接、Runtime 为 NOLOGIN、新登录失败。已建立的已登记会话仍可查询，Cleanup 返回 `CASE_SESSIONS_ACTIVE` 并等客户端排空。排空后 Cleanup 完成。此行为遵循 ADR，Broker 撤销自身不能终止 PostgreSQL 已有连接 |
| 真实 Docker 集成 | UNKNOWN。当前服务仅监听 `127.0.0.1:54947`。已实现非 TTY stdin 交付入口并验证 Linux Runtime；真实专用内部网络的可达性、实际容器绑定和回收仍无证据 |
| 正式服务 Registry 与恢复 | 当前 Broker `RUNNING`、PID 18300、`NT SERVICE\OmniCommerceWS01SecretBroker`。普通令牌读取 Registry File ID 和申请 SCM 启停权限返回 Win32 5。同机备份还原、跨进程 DPAPI 和整机重启仍未实测 |

本轮原生测试使用新建集群 `/tmp/ws01-pg16-KMKm6GNO`，`pg_ctl` 确认已退出。未操作旧集群，临时试验目录保留用于取证。

## 集中授权范围

审批可一次覆盖下列操作，按门禁顺序执行。任何前置状态异常均停止对应执行路径并保留证据。

1. **正式服务恢复。** 范围仅为 `OmniCommerceWS01SecretBroker`、专用 Registry 的只读身份与 ACL 核验，以及隔离备份恢复验证。先核对 `sc.exe queryex`、`qc`、`qsidtype`、实际进程 SID 和完整映像，记录数据库、身份记录、WAL 的 NTFS File ID 及非秘密状态。通过正式 Broker 接口建立独立恢复 Case 与撤销墓碑。使用绝对路径 `C:\Windows\System32\sc.exe stop OmniCommerceWS01SecretBroker` 与 `C:\Windows\System32\sc.exe start OmniCommerceWS01SecretBroker`，等待明确终态，每次重新核对 PID、SID、映像和 Registry 身份。异常场景只使用下文经哈希校验的 Windows 进程句柄探针，禁止按 PID 单独终止。随后通过 SCM 启动，任何启动均不带 `initialize`。对比凭据 ID、证书代次、墓碑和 mTLS。损坏和备份回滚只在经核验的隔离副本上验证，禁止替换正式 Registry 或自动重绑定。
2. **Docker 可达性和安全传输。** 固定 `desktop-linux`，Engine ID `48b806ba-e30d-48a2-be42-ae75c0bb41ec`，当前 Engine 29.4.0、Compose 5.1.1。当前候选 `ws01stc49521274349f7bf0002ab66` 的状态目录、秘密目录、项目容器、网络及卷无冲突，执行前重查。使用现有 `lifecycle.prepare('postgres', 'desktop-linux', run=...)` 记录该 ID，生成本 Run 专属 Bootstrap 文件，再使用正式 CLI 的 `create-only --context desktop-linux --run <候选 Run>`。PG 镜像为 `postgres:16-alpine`，Image ID 为 `sha256:4e6e670bb069649261c9c18031f0aded7bb249a5b6664ddec29c013a89310d50`。测试网络必须为该项目的 `_test_data`，数据卷为 `_test_postgres_data`。网络创建后，先使用固定本地 Python 镜像在该内部网络进行无凭据 TCP 探测，目标只有 `host.docker.internal:54947`，超时即停止，保留元数据。禁止扩大监听范围或放松 TLS。若目标不可达，需审查实际 Docker Desktop 转发和允许的专用网络方案，不能把容器的 loopback 当作宿主 loopback。参见 [Docker Desktop 网络](https://docs.docker.com/desktop/features/networking/) 和 [Docker 内部网络](https://docs.docker.com/reference/cli/docker/network/create/#network-internal-mode---internal)。
3. **Docker/PostgreSQL 实际验收。** 获批操作还需包含保护配置中单独登记候选 Run 到当前 Provisioner SID 的授权。执行前核对实际变更清单及服务端证书名，禁止通配 Run。通过正式 `start --context desktop-linux --run <候选 Run> --authorize-start` 启动 PG。为 `case-a`、`case-b` 各登记独立 Runtime 容器完整 ID、镜像 ID、网络、进程和非 TTY stdin。通过 Broker `issue` 绑定已核验的 Run/Case/完整容器 ID，发布前后复核，按 ADR 只经 stdin 交付，中断时撤销。正式服务通过已信叶证书推导 Case，Docker 完整 ID 由受信启动器保证。账号授权变更须保持现有 Run grants，只在受保护配置中增加候选 Run 的固定 SID。
4. **真实 SQL、恢复和回收。** 做 A/B 双向跨库 SQLSTATE、角色/数据库/Schema/TEMP/Owner/GRANT 权限、正确和错误及缺失凭据。保持一个已核验 Runtime 会话，关闭新登录并确认拒绝，新旧行为分别取证，再由客户端关闭自己的会话。以控制库记录、完整容器 ID、项目标签、网络 ID、卷名和创建指纹限定故障注入及回收。Case Cleanup 先确认数据库、角色和会话，再核对 Broker 墓碑。随后仅停止并删除已登记的本轮容器，移除其网络和卷，回收已登记临时秘密，独立重查资源。禁止项目级或跨 Run 批量删除。身份未知、日志阶段和资源不匹配时保留现场。
5. **Windows 整机重启。** 须在正常与异常服务恢复验证成功、测试资源清理、无未决事务后另行确认维护窗口。重启会影响 Docker Desktop，与当前要求保护 PostgreSQL 的持续运行、启动时间和零重启直接冲突。除非负责人明确批准该影响及保护证据的新基线，否则不执行 `C:\Windows\System32\shutdown.exe /r /t 0`。当前 Broker 为 `DEMAND_START`，重启后若要求自动启动，需要一并批准启动类型变更。

截至本轮收尾，未触发 UAC、停止 Broker、创建 Docker Run、修改正式 Registry 或启动 WS01-03。保护 Run 的容器 ID、启动时间、重启次数、Network ID、Volume 和实际挂载保持一致。

## Runtime 实现和本轮审批材料

本轮新增 [Windows 受信交付入口](../../infra/test-safety/postgres_case_delivery.py)、[Linux 接收端](../../infra/test-safety/postgres_case_runtime.py) 和 [镜像构建定义](../../infra/test-safety/Dockerfile.postgres-case-runtime)。交付入口锁定固定候选 Run，并核对 V3 Manifest、PostgreSQL 实际资源、Docker Engine、Runtime 的完整 ID、镜像、标签、内部网络、安全配置及启动实例。它只对该容器执行固定的非 TTY `exec -i`，短期证书材料只进入二进制 stdin。接收端读完后关闭 fd 0，校验 Broker 证书，通过空请求取密，将密码直接交给同一进程的 PostgreSQL 驱动。单次探测结束即撤销签发代次。签发或撤销回执不确定时保留 Run 锁，禁止继续发放。进程崩溃后不得仅依据锁文件猜测状态，须核对 Broker 审计、证书代次和数据库状态。

Linux x86_64 CPython 3.12 可执行归档 `C:\Users\2534\AppData\Local\Temp\WS01-PostgreSQL-Runtime-linux-x86_64-cp312-3af3623f.tar.gz` 的 SHA-256 为 `0ade817ec0faa081a4ac7189950c1746ea91a82bf652ae5027d3ba1431bd833f`。WSL 中解包后实际导入 asyncpg 0.32.0、pyOpenSSL 26.5.1，并验证坏 stdin 被拒绝。WSL 使用测试 Broker、真实 mTLS、真实 PostgreSQL 16.15，通过正确身份登录并拒绝错误 Case 和已撤销的证书。其 socket、证书签发方和进程身份均与正式 Docker 链路不同。Docker 镜像尚未构建，归档不是 OCI 镜像。

以下命令仅供集中审批。运行前限定到候选 Run 和确认后的完整资源 ID。可达性探测一定先于真实凭据发放。

```powershell
$python = 'D:\omni-commerce-ai\backend\.venv-ws01\Scripts\python.exe'
$env:PYTHONPATH = 'D:\omni-commerce-ai\infra\test-safety'
$run = 'ws01stc49521274349f7bf0002ab66'
& $python -B -c "import lifecycle; print(lifecycle.prepare('postgres','desktop-linux',run='$run')['state'])"
# 生成本 Run 独立 Bootstrap 文件并验证 ACL、文件身份及 Git 忽略。
& $python -B infra/test-safety/lifecycle.py create-only --context desktop-linux --run $run
$network = "${run}_test_data"
$probe = "${run}-broker-probe"
docker --context desktop-linux run --pull=never --name $probe --label "ws01.run=$run" --network $network --read-only --cap-drop ALL --security-opt no-new-privileges sha256:233de06753d30d120b1a3ce359d8d3be8bda78524cd8f520c99883bfe33964cf python -I -B -c "import socket; socket.create_connection(('host.docker.internal',54947),3).close()"

# 探测通过后才继续。构建及登记新 Runtime 镜像的完整 Image ID。
docker --context desktop-linux build --pull=false -t ws01-postgres-runtime:acceptance -f infra/test-safety/Dockerfile.postgres-case-runtime infra/test-safety
& $python -B infra/test-safety/lifecycle.py start --context desktop-linux --run $run --authorize-start
# $runtimeImage 是已审批的新镜像完整 ID。分别创建 A/B，按创建回执登记并核对完整 ID。
foreach ($case in @('case-a','case-b')) {
   docker --context desktop-linux create --pull=never --name "${run}-$case" --label "ws01.run=$run" --label "ws01.case=$case" --label 'ws01.role=postgres-runtime' --network $network --read-only --cap-drop ALL --security-opt no-new-privileges $runtimeImage
}
# 仅启动已登记 Runtime 完整 ID。$credentialId 为控制库中该 Case 的非秘密登记 ID。
docker --context desktop-linux start $runtimeContainerId
& $python -B infra/test-safety/postgres_case_delivery.py --authorize-delivery --case $case --credential-id $credentialId --container-id $runtimeContainerId --runtime-image-id $runtimeImage
```

受控回收次序为先排空确认的 Case 会话并重复 Cleanup，核实凭据墓碑，再按本轮登记的完整容器 ID 执行 `docker --context desktop-linux stop <完整 ID>` 与 `docker --context desktop-linux rm <完整 ID>`。确认网络无端点及卷无引用后，才按登记的网络 ID、卷名和身份快照分别执行 `docker --context desktop-linux network rm <网络 ID>` 与 `docker --context desktop-linux volume rm <卷名>`。没有任何待回收的本轮 Docker 资源。受信交付在实际 Docker 中的定向 stdin、泄漏检查、Runtime 异常进程恢复和正式 PostgreSQL A/B SQL 矩阵仍须实测。

## 最终验收准备与集中授权清单

本轮复核 `feature/v2-governance-foundation`、HEAD `e56fcdb6c47e2ebb941aca67cde74bde4526ece7`、固定状态根、Docker Engine 和镜像、候选 Run 无冲突、Runtime 归档摘要。正式 Broker 仍运行在 PID 18300。独立 PostgreSQL 16.15 使用新建 `/tmp/ws01-pg16-pLwkhq6W` 执行真实 SQL，进程已通过 `pg_ctl` 停止。Windows 主机与 Docker 资源没有执行变更。

| 固定执行文件 | SHA-256 |
| --- | --- |
| `infra/test-safety/broker_recovery_probe.py` | `F00C209A73504DDE01FDC854801DB6ACC47FBD667AE582C2AECA4FFCE239EB4E` |
| `infra/test-safety/postgres_case_delivery.py` | `4E559A2A34A683EADF005B32766506358489E8F2AC55B9360D12CAF0F1236396` |
| `infra/test-safety/postgres_case_runtime.py` | `7F88183C82DCE97FF2FC6B1761CB9BAB1953FBE518750E81C5EE65A62AF38CE7` |
| `infra/test-safety/Dockerfile.postgres-case-runtime` | `D8B1E2033499B0C8B7A921F0A24134E35F7748B394ED3AC9EFF47BD202496D9E` |
| `infra/test-safety/Dockerfile.postgres-case-runtime.dockerignore` | `DACD6A665100EC78C603FD62B44410429542DF34ACC1D7659542245A182DB0F1` |
| `infra/test-safety/broker-requirements.txt` | `C1A534D110DE6A70B3B662DF712643A8F424ACCE85A2DEBC852971ADAEC5D42C` |

获批后才在 Windows 管理员会话中运行探针。下面命令在父进程和实际 Python 进程各校验一次源字节，读回进程启动时间，然后在同一进程句柄上核对身份和终止。执行异常终止之前须已完成正常停启、验证服务恢复，并检查 Registry 及测试 Case 基线。两次调用之间如 SCM 身份、PID 或启动时间变化，终止动作失败关闭。

```powershell
$ErrorActionPreference = 'Stop'
$probe = 'D:\omni-commerce-ai\infra\test-safety\broker_recovery_probe.py'
$digest = 'F00C209A73504DDE01FDC854801DB6ACC47FBD667AE582C2AECA4FFCE239EB4E'
$bytes = [IO.File]::ReadAllBytes($probe)
$sha = [Security.Cryptography.SHA256]::Create()
try { $actual = [BitConverter]::ToString($sha.ComputeHash($bytes)).Replace('-', '') }
finally { $sha.Dispose() }
if ($actual -cne $digest) { throw 'Probe hash changed' }
$encoded = [Convert]::ToBase64String($bytes)
$bootstrap = 'import base64,hashlib,sys;b=base64.b64decode(sys.argv.pop(1));sys.exit(41) if hashlib.sha256(b).hexdigest().upper()!=sys.argv.pop(1) else None;exec(compile(b,"broker_recovery_probe.py","exec"))'
$brokerPython = 'C:\Program Files\OmniCommerceAI\WS01\Broker\python.exe'
$status = & $brokerPython -I -B -c $bootstrap $encoded $digest
if ($LASTEXITCODE) { throw 'Broker process identity unavailable' }
$baseline = $status | ConvertFrom-Json
& $brokerPython -I -B -c $bootstrap $encoded $digest --terminate --pid $baseline.pid --started $baseline.started
if ($LASTEXITCODE) { throw 'Broker termination unconfirmed' }
# SCM 必须确认唯一目标 STOPPED 后才能正常启动，禁止传 initialize。
```

SQLite WAL 备份已在隔离测试库使用 SQLite Backup API 验证。旧读事务仍看见原状态，独立备份连接包含已提交撤销墓碑并通过完整性检查。正式服务没有可调用的备份端点，普通权限读取私有目录和身份文件被拒绝。实际隔离副本恢复必须先确认可以通过授权维护访问读取一致性快照，并在同一服务身份下核验 DPAPI，且原生产绑定文件拒绝被当作新副本的身份凭据。尚无这些现场证据时保持 BLOCKED。禁止直接复制运行中的主文件、在正式 Registry 上试写或为副本重新签发生产身份绑定。

本次授权不包含 Windows 整机重启。若 DoD 仍要求整机重启，将该项列为 `DEFERRED` 并保留保护 Run 基线。

## 最终 Docker 联合验收执行结果

**PARTIALLY_ACCEPTED。Docker 到 Broker 的网络门禁未通过。** Engine `48b806ba-e30d-48a2-be42-ae75c0bb41ec`、Context `desktop-linux`、Engine 29.4.0 及 Compose 5.1.1 均与基线一致。已采纳负责人提供的 Broker 正常恢复、异常恢复及跨重启撤销墓碑报告。

| 操作 | 结果与证据 |
| --- | --- |
| Runtime OCI 构建 | REAL_DOCKER_PASS。固定本地 Python 基础镜像缓存命中。镜像 `sha256:cfadd58f168531f4a2843807ba1619aeb4f37214d9fcab0d726966f25637415d`，linux/amd64，用户 `65532:65532`。依赖 asyncpg 0.32.0、pyOpenSSL 26.5.1、cryptography 51.0.1、cffi 2.1.1、pycparser 3.12、typing-extensions 4.16.0 |
| V3 创建态 | REAL_DOCKER_PASS。Run `ws01stc49521274349f7bf0002ab66` 通过 `prepare`、独立忽略凭据、`create-only` 达到 `CREATED_VERIFIED`。PostgreSQL 容器完整 ID 为 `8f849a79ea69cb3be1867343ca6740f079c655b07a00c977b33f645b82e8e363`，未启动。卷 `ws01stc49521274349f7bf0002ab66_test_postgres_data` 创建于 `2026-12-05T14:04:34Z` |
| 无凭据探测 | REAL_DOCKER_FAIL。内部网络 ID 为 `7803366d56e472936458a3b3af9db775cc65bcad995c50b375f90e58df94b223`。探测容器 `5ca2c7134e740d6887f050b4894babc82ce75135db42a564bce68a5614e3f11a` 解析 `host.docker.internal` 返回 `EAI_AGAIN (-3)`，退出码 2 |
| 同网对照 | REAL_DOCKER_FAIL。探测容器 `2ca892799ff6241202716b5c98d01b45b715cb8cd80d202e1a8416ddcc2d3b23` 通过 Engine `host-gateway` 得到 `192.168.65.254:54947`，无默认路由，TCP 返回 `ENETUNREACH (101)`，退出码 3。两个探测均使用指定的固定本地 Python 镜像 |
| TLS 与正式 SQL | BLOCKED。未进入 TLS 层。正式 grants 普通权限读失败，未触发 UAC、增加 grant 或签发凭据。未启动 PostgreSQL，未创建 A/B Runtime 或执行正式集成故障注入 |
| 资源回收 | REAL_DOCKER_PASS。锁内核验容器 ID、网络属性、卷创建身份及引用、Bootstrap 文件身份，定点删除三个容器、网络、卷及临时秘密目录，独立查询确认无残留。保留 Runtime OCI 制品及历史 Manifest，SHA-256 `260D0A5FBF7EF83E21FCFA76FC1480933F46E5A9EE5506196C30A7167D72D5CE`。Manifest 的 `CREATED_VERIFIED` 为历史证据，不能据此重启已回收 Run |

无凭据探测使用 `docker create --network <内部网络 ID>` 并按完整 ID 执行 `docker start -a`。对照只加 `--add-host host.docker.internal:host-gateway`。回收使用完整 ID 执行 `docker container rm`、`docker network rm`，并按已核验卷名执行 `docker volume rm`。Windows 256 项发现、247 通过、9 跳过、0 失败。独立原生 PostgreSQL 16.15 测试 20 项通过，补齐 9 项真实 SQL；该临时集群已停止。Python AST、固定 V3 快照 Compose config 和 git diff 检查通过。

保留数据库内部网、Broker loopback 和 TLS。最小后续方案需先审查 Docker Desktop 是否能提供只给 Runtime、限定唯一 Broker 目标的受支持出站接入，再使用无秘密探测验证。当前内部网无默认路由，仅修改 DNS 映射无效。本轮未加入第二网络、代理或防火墙变更。 [Docker 内部网络](https://docs.docker.com/reference/cli/docker/network/create/#network-internal-mode---internal)

保护 Run 前后保持 RUN_READY、healthy、启动时间和零重启，容器 ID、网络、卷、挂载及 Manifest SHA-256 一致。Windows 重启、Registry 隔离备份为 WS-08 的 DEFERRED 项，SCM 自动恢复策略为非阻断运维项。

## Runtime 到 Broker 的网络门禁复验

**网络路径 REAL_DOCKER_PASS，正式 PostgreSQL A/B 仍为 BLOCKED。** 现场 Engine 与 Context 未变。Docker Desktop 的 `host.docker.internal` 在具备出站路由的容器中解析为 `192.168.65.254`，`gateway.docker.internal` 为 `192.168.65.1`。同一临时内部网中，仅内部网的对照无默认路由且 DNS 返回 `EAI_AGAIN`。普通第二桥接网使 Broker TCP 可达，同时会给 Runtime 默认路由，因此只用于诊断。

已验证的方案是两张内部网接入 Runtime。数据库只接数据内部网，另一个每 Case 专用内部网只有该 Runtime 和固定 TCP 转发器。转发器是唯一拥有 uplink 的容器，只在 Case 私网地址监听 TCP 54947，透明转发至本轮验证过的 Docker Desktop 宿主地址 `192.168.65.254:54947`，不发布宿主端口也不终止 TLS。Runtime 在 Case 私网解析 `host.docker.internal` 指向转发器，服务证书仍按 `server_name=127.0.0.1` 验证。转发器宿主地址必须从当前 uplink 实测，禁止直接假定该数字在后续 Docker Desktop 环境中不变。该路径不使用 Windows UAC、额外防火墙规则、Broker 监听变更或 grants 变更。 [Docker Desktop 网络行为](https://docs.docker.com/desktop/features/networking/) · [内部网络隔离](https://docs.docker.com/reference/cli/docker/network/create/#network-internal-mode---internal)

本轮最终通过的探测标签为 `ws01sta1752b11329c4c1f8a4c206e`。实际数据、Case、uplink 网络 ID 分别为 `c71bd1daac18c60fbe476640a169f7be605385c876a021af6fc9b9c776ce5697`、`7082bfd083626c7d0d799235a00120822a3cf0abfa259600d93701be2fc06de2`、`691dd34ec776f2c5335f6882ea72c3b90f3eb881a364b623753dd54fdcb67986`。转发器、Runtime、数据库网络对照容器完整 ID 分别为 `fcd46c5595bea8c8398c625067286cdb24b7792a83c04ed0106299127095c799`、`a2298696d8e45a082f2d71116a372ba75d5dcff3829beb3d071a33d95a7e467b`、`f42b6fc97d021c0cb44c42e2a04146cd3295056c41a3a498b2392814aeb19376`。

Runtime 实测无默认路由，只能访问转发器已绑定端口，直连宿主 IP 及访问转发器 54948 失败。只接数据网的对照无法访问私网转发器或宿主 Broker。转发器到宿主的无秘密 TCP 探测通过后，才使用已授权的宿主机验收 Run 签发一次性网络验收证书，通过非 TTY stdin 送达上述完整 Runtime ID。真实 Broker 的 mTLS、错误 SAN 拒绝和撤销后拒绝读密均通过，测试 Case 已撤销。首次转发试验发现组合 DNS 别名不足以证明上游 TLS，修正为经 uplink 验证的明确宿主 IPv4，并以独立上游 TCP 探测及真实 TLS 验收确认。所有探测容器、转发器和网络均已按完整身份删除，独立标签查询无残留。保护 PostgreSQL Run 前后未变。

[受信交付入口](../../infra/test-safety/postgres_case_delivery.py) 现要求明确提供 `--broker-path <Case 私有网络 ID> <独占 uplink ID> <转发器完整 ID> <绑定 IPv4> <宿主 IPv4>`，签发前校验两个网络的精确端点集合、转发器固定镜像和命令、实际实例、Runtime 两个内部网及无秘密 TCP 检查。拒绝额外端点、外部 Runtime 网络、DNS 覆盖及过程中的身份变化。转发源码 SHA-256 为 `E345C54A026F9514CDEA78ACBEE78EA3A8717F1BC0811DD92CB9D77FC90E7C4B`，交付源码 SHA-256 为 `3933FDE5CFC3AD478B4AE96674CA086F334427CC47A28CA5CBB3EE85C7E8F693`。原 Docker 运行镜像及 Windows Broker 部署均未改变。

前候选 Run 已回收，固定状态根内保留同名历史 Manifest。正式 Lifecycle 明确拒绝复用该 Run ID，正式 Broker 配置仍无另一个可用的 PostgreSQL 验收 Run 授权证据。本轮禁止扩大 grants，故不能重新创建被回收 Run、改用任意新 Run 发放或把宿主机验收 Run 当作正式 PostgreSQL A/B。正式 SQLSTATE、会话排空及异常恢复证据仍须在一个可创建且已经被批准的 Docker Run 上补齐。

## 新 Run 精确授权审批

负责人指定新 Run `ws01st7b2cfa0d90f8480ba130f717` 和 Provisioner SID `S-1-5-21-132827112-4062629672-303359464-1001`。固定状态根及其历史归档、仓库历史记录、候选秘密目录、当前 Engine 的容器、网络和卷均未发现此 ID。新 PostgreSQL 实例尚未创建，因此新实例控制库目前不存在。启动后先在该实例通过集群身份和控制库 OID 门禁检查。没有连接现有保护 Run 的控制库。

已将受信交付 CLI 的唯一正式候选 ID 改为本次指定值，Windows 定向交付与凭据适配 10 项通过。Broker 只在 `serve()` 启动时读取 `broker.json` 并建立 Registry grants 快照。普通权限读取正式配置被拒绝。正式 PID 37416、虚拟账户、仅 loopback 监听和现有 PostgreSQL Docker 保护快照一致。

待单独批准的唯一 UAC 脚本为 `C:\Users\2534\AppData\Local\Temp\WS01-Grant-7b2cfa0d90f8480ba130f717.ps1`，SHA-256 为 `C1C17D4B22F01DA948253504E27C2C550D0DD9CD91FC9F954401F32D4F1035C4`。普通权限 Windows PowerShell 5.1 的 `-ValidateOnly` 已通过单一新增条目、保留已有作用域、幂等及冲突拒绝测试。未执行提权路径。

该脚本校验 SCM、进程映像、实际服务 SID 和 Broker 现有配置，仅以经核验的服务身份访问其私有 `broker.json`，保持既有 Owner 及 DACL，同目录验证后原子发布。只新增指定 Run 与 SID，保留宿主机验收 Run 及所有既有配置。若确有变更，仅正常停止并启动一次同一服务，无 initialize、Registry 改动、ACL 扩权或 Windows 重启。任一步异常保留现场及失败阶段，禁止自动重试。审批后从已核验的同一脚本字节启动，不重新按路径加载执行。正式授予、首轮运行态授权验证及 A/B 串联均未发生。

本次已执行一轮获批 UAC。原脚本 SHA-256 `C1C17D4B22F01DA948253504E27C2C550D0DD9CD91FC9F954401F32D4F1035C4` 匹配，普通权限 `ValidateOnly` 通过。提升 PID 31356 退出码 1，仅返回 `STOP_STAGE PRECHECK error 5`。日志没有指出具体 Win32 API，保持 UNKNOWN。代码在 `GRANT_PUBLISH` 之前无配置写入，故本次未新增 grant、未触发服务停启。复核 Broker 仍以 PID 37416 运行，候选 Run 无 Manifest、秘密或 Docker 资源，现有 PostgreSQL 保护快照未变。一次 UAC 已用尽。本轮未修改审批脚本、申请额外权限或重试。正式联合验收保持 BLOCKED，直至授权前置检查可以完成。

### 本次执行文件实测 SHA-256

| 文件 | SHA-256 |
| --- | --- |
| `broker_recovery_probe.py` | `F00C209A73504DDE01FDC854801DB6ACC47FBD667AE582C2AECA4FFCE239EB4E` |
| `secret_broker_windows.py` | `78F9E28ED9BF970CD52AC5628966D14673BB66ACDFD54CEE49EEEEECD94C84D3` |
| `secret_broker.py` | `A67A08C708C33669AA615C2A7685F6744C0F524E49FF569ADB89CBC679185F8A` |
| `secret_broker_transport.py` | `3FDFCD7A69BFC570731ECE4EA2DA6EC366EA2F66E2BBD140461200092704EB84` |
| `postgres_case.py` | `2313203CD71DE1D59FB60B96AFD1B750D212CA74DDCCBDB4BEEDDFBC9DB421C3` |
| `postgres_case_credentials.py` | `D20029FE4D95772D6F7088CDE012AEAC9C00298645814771D010633268828FDC` |
| `postgres_case_delivery.py` | `4E559A2A34A683EADF005B32766506358489E8F2AC55B9360D12CAF0F1236396` |
| `postgres_case_runtime.py` | `7F88183C82DCE97FF2FC6B1761CB9BAB1953FBE518750E81C5EE65A62AF38CE7` |
| `lifecycle.py` | `465A90148658C255A330A119E02CD5DC6E2B84E1BE8A18A5FE7512135AB96B55` |
| `gate.py` | `3B496CC2ACF06609C8159380D1EF126CC4E8096FBB7BA0B16CF0E87A802B8792` |
| `run_inputs.py` | `60FBA730C7464B373DF3FA6C32761B31B7D1F2699F2CD824A88860AE4DBDDEDF` |
| `compose_input_policy.py` | `BF69DCB84F2AAA09FB34837D553B9FAFD49091610C759EFD2BA1E1A994C12D8D` |
| `broker-requirements.txt` | `C1A534D110DE6A70B3B662DF712643A8F424ACCE85A2DEBC852971ADAEC5D42C` |
| `Dockerfile.postgres-case-runtime` | `D8B1E2033499B0C8B7A921F0A24134E35F7748B394ED3AC9EFF47BD202496D9E` |
| `Dockerfile.postgres-case-runtime.dockerignore` | `DACD6A665100EC78C603FD62B44410429542DF34ACC1D7659542245A182DB0F1` |
| `docker-compose.test.yml` | `C5CB82C9C818C935D104AE23ACBC0608D3ED9DC608FF75085A2DD07D82D19ABC` |
| `docker-compose.test.env.example` | `C431C65854566CED7DA4EC68C7F7A2F087A77DCA46154AD068FAB1C3B3FF74A1` |
| `WS01-PostgreSQL-Runtime-linux-x86_64-cp312-3af3623f.tar.gz` | `0ADE817EC0FAA081A4AC7189950C1746EA91A82BF652AE5027D3BA1431BD833F` |

## 2026-12-06 固定 Run 实际验收

**`PARTIALLY_ACCEPTED`。正式 Broker 拒绝该 Run 的凭据预留。**

| 检查 | 实际结果 |
| --- | --- |
| V3 生命周期 | `prepare('postgres', 'desktop-linux', run=ACCEPTANCE_RUN)` 和 `create_only` 通过。Run `ws01st7b2cfa0d90f8480ba130f717` 为 `CREATED_VERIFIED`，容器保持 `created`，Manifest SHA-256 为 `90B16954A4E492A42C74BAF8801DB9CC210C0E1D3DEA7F85FBC494528E968067`，无遗留锁。 |
| PostgreSQL 资源身份 | Engine `48b806ba-e30d-48a2-be42-ae75c0bb41ec`（29.4.0）、容器 `5515f733c1f2712b7bf69346e774cc7bad88dda4cb36556160c467469350c93b`、镜像 `sha256:4e6e670bb069649261c9c18031f0aded7bb249a5b6664ddec29c013a89310d50`、数据网 `7de0084b67c5cc0d9d128339a4a699622f854d164c3627d51cde3b66e9daa9b0`。命名卷身份为 `ws01st7b2cfa0d90f8480ba130f717_test_postgres_data`，驱动 `local`，创建时间 `2026-12-05T16:25:05Z`。 |
| Case A 无凭据网络 | `REAL_DOCKER_PASS`。使用固定 Runtime 和转发器镜像，核验完整 ID、双内部网络和转发器 uplink，Runtime 无默认路由。DNS 指向 `172.31.0.10`，uplink 实测宿主端点 `192.168.65.254:54947`，两段 TCP 探测通过。 |
| 正式 Named Pipe | Broker 为 RUNNING，PID 32368。客户端验证管道 Owner 为 Broker Service SID，以实际 Provisioner SID `S-1-5-21-132827112-4062629672-303359464-1001` 提交 `reserve`，目标为本 Run 的 Case `a`，返回 `DENIED`，未返回凭据 ID。运行时授权未通过。普通身份无法查看配置，磁盘 grant 是否曾发布及拒绝的具体条件仍为 `UNKNOWN`。 |
| 后续路径 | 因授权失败停止。未启动候选 PostgreSQL、初始化控制库、创建 A/B 数据库和角色、签发 mTLS 凭据、交付 stdin、执行 Docker SQL 权限矩阵、撤销、排空或故障恢复。 |
| Windows 回归 | 262 项中 248 通过、5 错误、9 跳过。5 项错误均为 `test_broker_grant` 在初始化时引用已回退源码中的 `GRANT_MANAGER`。保留源码和断言。 |
| 原生 PostgreSQL 回归 | 独立 PostgreSQL 16.15，21 通过、0 失败、0 跳过，其中 9 项使用真实 PostgreSQL。首次启动时临时 socket 路径不符合现有测试防误连规则，9 项在初始化前拒绝。改用符合规则的新临时路径后通过。两次临时实例均已停止。 |
| 现有 PostgreSQL Run | `ws01ste487c4673abc380d9f3258c2` 前后均为 `RUN_READY` 和 `healthy`。容器 ID、启动时间、重启次数 0、网络、卷和挂载一致。Manifest SHA-256 仍为 `B95BC26C67C80DA52DF1DBF6EE2EF52CB475EED23281744DBAB1EFF3D881AAEC`。 |

**保留的候选现场。** 除 V3 登记的容器、数据网、卷、封存输入和 Bootstrap 文件外，Case A 探测 Runtime 为 `cf6400aad80d5816dc9b4b2d0cba57f5b20f307b6b2a20c0b1ca3406428f73f1`，转发容器为 `d1c0abd87c4f43ef4ecce086f9e1e6df86f63c712661dbc4bd3534dc34720341`，专用私网为 `7124dcef46328a21b05ab99224bac518fc1700e802b966a2a31467056da0b352`，uplink 为 `7afe2e8ffb5ef29f21e275593a10b0974678f39e6e2d7cefba15382283bc3ec1`。仅用于解析宿主地址的一次性容器正常退出并自动移除。正式 Broker 保持原 PID，未变更正式 grants。

## 正式 Grant 定点部署审批

**等待一次 UAC 审批。** 当前普通权限未能重验受保护正式制品的实际哈希。SCM 仍为 RUNNING、PID 32368，Service SID 类型为 UNRESTRICTED。已知稳定入口哈希为 `78F9E28ED9BF970CD52AC5628966D14673BB66ACDFD54CEE49EEEEECD94C84D3`，部署会在停启前重新核验稳定入口及解释器、服务身份和代码 ACL。固定 Run Manifest 哈希及候选容器身份一致。现有 PostgreSQL 容器健康、启动时间、重启计数、网络、卷、挂载和 Manifest 哈希保持基线。

| 制品 | SHA-256 |
| --- | --- |
| Broker 候选 `secret_broker_windows.py` | `7742CDFE3258C6554E54635CC63431E266CEE2C54383E05E8F3D65ACF0E6A33A` |
| 普通权限 Grant 客户端 `add_run_grant.py` | `B2C91FE4C233CC4B81DEFE264E6184FC65261B5141AD2A7F780DD3A72E6FFE74` |
| 提升脚本 `Deploy-WS01BrokerGrant.ps1` | `1A14D80B180D5F796FB104CF7B7DBC6AAD4C5364CCBBFD2267AD28801272864B` |
| 启动器 `Launch-WS01BrokerGrant.ps1` | `70846D2C9B9FCA7584B8CE4C6157E163834F06D44EA6209F3D636B7978A7EB49` |

提升阶段只对 `OmniCommerceWS01SecretBroker` 的固定程序入口做备份、暂存、原子替换、一次正常停启及进程 SID、映像和 TCP 核验。若启动失败且核实服务已停止、目标身份已知，则恢复旧程序并启动。未知状态保留现场。提升脚本不访问 Registry 或 `broker.json`。随后普通权限通过已验证服务 Owner 的 Named Pipe 查询目标授权和 Case `a`，确认无冲突后只提交固定 Run 与已登记 Provisioner SID 的精确绑定。Broker 以自己的服务身份校验保护根、原文件、暂存文件和发布结果的原生 Owner/DACL、文件身份和内容。内存授权只在确认持久化后更新。

隔离 Windows 测试通过 254 项、0 失败、9 跳过，包括真实临时 NTFS 保护 DACL、真实隔离 Named Pipe 和独立 Broker 进程重启后读取持久 Grant。Windows PowerShell 5.1 启动链 `-ValidateOnly`、Python AST、V3 封存 Compose 配置与 Git diff 检查通过。原生 PostgreSQL 16.15 的 21 项通过记录沿用此前真实测试。正式 Grant、Docker A/B SQL、撤销、会话排空、异常恢复和资源回收均待执行。

## 本地 Provisioner 真实 Docker 验收

负责人决定本轮 PostgreSQL 路径使用本地 Provisioner、Case 专用密码文件和隔离网络。此前 Broker 部署审批材料不再是此路径的执行依据。本次未向正式 Broker 请求凭据或调整其服务和配置。测试镜像含以前的 Broker 依赖，Windows 全量回归仍执行了原有隔离 Broker 测试。

固定 Run `ws01st7b2cfa0d90f8480ba130f717` 通过 V3 Start 进入 `RUN_READY`。容器 `5515f733c1f2712b7bf69346e774cc7bad88dda4cb36556160c467469350c93b` 使用登记的 PostgreSQL 16 镜像、数据网络 `7de0084b67c5cc0d9d128339a4a699622f854d164c3627d51cde3b66e9daa9b0` 和专用卷。经容器内本地管理连接取得 system identifier `7715873180292333602` 与控制库 OID `16384`，Provisioner 在实际连接时核对这两个值。Provisioner 使用独立非特权短期容器和只读 Bootstrap 挂载，Runtime 没有该管理凭据或 Docker socket。

Case A 的数据库、Owner、Runtime OID 分别为 `16406/16404/16405`，Case B 为 `16414/16412/16413`。两个 Runtime 各有一个独立受 Windows ACL 保护、只读挂载的随机密码文件。它们在各自数据库完成身份校验、读取和写入。双向跨库连接为 SQLSTATE `42501`，跨库查询为 `0A000`，错误和缺失密码为 `28P01`。创建角色、数据库、Schema、临时表、修改 Owner 和更改其他角色 Schema Owner 均为 `42501`。双方均不拥有对方 Schema 的 USAGE，运行时角色不具备高权标志。Case 配置和默认权限由 `PostgresCases` 在创建时验证。

Case A 的真实活动会话使清理返回 `CASE_SESSIONS_ACTIVE`，状态保持 `CLEANUP_INTENT`，后续新连接被拒绝。会话自然结束后重入，A、B 均为 `CLEANUP_COMPLETED`，重复清理返回同一终态。独立 SQL 查询确认两数据库和四角色均不存在，原密码再连接被拒绝。两份新密码文件按登记 NTFS 文件 ID 的句柄核验后删除，六个本轮新增容器按完整 ID、镜像、标签、网络和退出状态核验后删除。空的本轮 Case 凭据目录保留。已存在的候选 PostgreSQL、旧网络探测容器及网络和卷按负责人要求保留。

新增本地运行时身份检查在连接前核对 Run、Case 派生数据库与角色，连接后核对服务端当前数据库和角色。真实 Docker 路径已运行该检查。Windows 270 项中 261 通过、9 跳过、0 失败。独立 PostgreSQL 16.15 原生测试 26 项全部通过，含9项 Windows 跳过的真实 SQL。Python AST、Git diff 检查通过。

状态继续为 `PARTIALLY_ACCEPTED`。本轮实际验证了活动会话拒绝后的重入，尚未证明本地 Provisioner 的独立进程在各持久化阶段崩溃后的完整恢复，尚未把文件身份和 Docker 身份核验封装进可重复使用的正式 Provisioner 入口，也未将运行时身份检查接入正式应用启动路径。候选基础资源仍被明确要求保留，因此全部候选资源回收未完成。上述事项不能用临时验收脚本或原生替身测试替代。

## WS01-02-A 实际结果

状态为 `PARTIALLY_ACCEPTED`。Manifest SHA-256 为 `3EB13AE320874ECE4127B59B71FD37360EEFCD719BBA4B7655C1DBDEC274325D`，Engine 为 `48b806ba-e30d-48a2-be42-ae75c0bb41ec`。V3 容器、镜像、网络、卷、挂载和实际运行配置经现有生命周期检查通过。PostgreSQL system identifier 为 `7715873180292333602`，控制库 OID 为 `16384`。原有受保护 PostgreSQL 容器健康，启动时间、重启计数、网络、卷、挂载和 Manifest 哈希未变。

| 故障点 | 实际 Docker PostgreSQL 结果 |
| --- | --- |
| 数据库创建成功、状态写入之前 | 独立进程在 `DATABASE_CREATED` 检查点被终止，退出码 `-9`。状态为 `ROLES_CREATED`，新数据库被禁止连接，Owner OID 与已登记值一致。新进程恢复到 `CASE_READY`，数据库 OID 保持不变，另一个新进程重复 Provision 返回相同记录。两次独立实验的数据库 OID 为 `16436`、`16444`。 |
| 数据库删除成功、状态写入之前 | 独立进程在 `ROLE_CLEANUP` 检查点被终止，退出码 `-9`。状态为 `DATABASE_CLEANUP` 且数据库不存在，新进程继续清理。 |
| 角色删除事务提交之前 | 独立进程在写入 `CLEANUP_COMPLETED` 前被终止两次，退出码均为 `-9`。数据库回滚两个角色删除，状态为 `ROLE_CLEANUP`，Owner 和 Runtime OID 仍为 `16442`、`16443`。之后独立新进程完成清理，重复清理保持终态。 |
| 活动会话 | 上次真实 Docker 测试验证活动会话阻断及排空后重入。本轮未对该阶段单独终止进程。 |

两个独立 Case `crashc4fa2a7b`、`crashb52d96ac` 均持久化为 `CLEANUP_COMPLETED`，独立 SQL 查询确认相应数据库和角色不存在。本轮创建的两个测试容器分别在核验完整 ID、标签、镜像、网络及退出状态后定点删除。对应随机凭据文件、NTFS File ID `3096224744272131` 和 `2814749767561480`，在实际 ACL 和文件句柄身份核验后删除，空目录保留。另一个只读守卫探针验证真实文件 ID `2814749767561477`、Manifest 摘要不匹配及文件 ID 不匹配拒绝，探针文件已按句柄身份删除。已有候选容器、网络、卷及历史探测资源保留。

新增 `postgres_local_attestation.py` 可在持有 Run 锁、Manifest 与凭据句柄期间检查 V3 资源、ACL、File ID 和凭据内容，并提供操作前后复核回调。新增 `postgres_local_credential.py` 在当前用户受保护目录中保存 Run、Case、File ID 和 HMAC，重入时验证内容。HMAC 密钥受同一 Windows 用户控制，具有该用户或管理员权限的主体属于可信边界。当前 `postgres_local_provision.py` 仍要求调用方提供真实可信的 Docker 和凭据绑定，不能将该文件单独视为已完成的正式入口。

新增 `postgres_local_entry.py` 宿主入口接入了上述守卫，使用固定镜像创建最小权限一次性 Provisioner 容器，检查完整容器 ID、标签、挂载、网络、镜像和只读属性后执行，并在核验退出和 Run 身份后删除该容器。真实 Docker 专用 Case `entryfa78c46e` 经入口两次 Provision 和两次 Cleanup，数据库 OID `16452`、Owner OID `16450`、Runtime OID `16451` 保持一致。引入持久 HMAC 身份记录后，Case `bound27a481fc` 经入口 Provision、Cleanup 和重复 Cleanup，数据库 OID `16633`，Owner OID `16631`，Runtime OID `16632`。独立查询确认上述数据库和角色已删除，测试密码与绑定文件经句柄身份核验后删除。Runtime 交付尚未统一接入。

下表的 20 个测试点直接使用 Case 状态机隔离入口完成。真实活动会话在 `CLEANUP_INTENT` 后中断及恢复再次失败也已验证。尚未证明完整宿主入口持有 Run 锁时被终止后的自动恢复。现有独占锁可在进程崩溃后残留，不能仅凭文件存在与否区分活跃和过期锁。Runtime 只读交付也尚未统一纳入该入口。故本轮尚未达到 WS01-02-A DoD，不进入下一阶段。

阶段矩阵及活动会话共 21 个专用 Case 的 SQL 独立查询为 `21/21 CLEANUP_COMPLETED`、数据库 0、角色 0。两个矩阵测试容器分别按完整 ID `d85ba2b2794c38df7cc0726f7fba6a9edc74c3bab6a42444943f07ffc08aa8de` 和 `4e7c1e5b58ad0c10f7d073197e1ad313aaa3db265b2161f0cb504fc991a0b648`、镜像、标签、网络及退出状态核验后删除。21 份独立随机密码文件逐个核对 NTFS File ID、单链接及 ACL 后经同一文件句柄删除。空目录和控制库非秘密终态记录保留。

宿主入口中断的恢复还要考虑已创建的 Provisioner 辅助容器可能在宿主进程退出后继续执行。仅删除看似过期的 Run 锁会让新的执行者与该容器并发，因此当前对未知锁及辅助容器保留现场并失败关闭。尚需建立能同时绑定锁、执行者与辅助容器的可恢复登记，才能满足本轮完整 DoD。

本轮最终 Windows 完整回归共 275 项，266 通过、9 跳过、0 失败。PostgreSQL 定向测试 31 项中 22 通过、9 跳过，独立 PostgreSQL 16.15 原生回归 26 项通过。Windows 临时 NTFS 测试验证 ACL、实际 File ID、共享句柄的写入及删除拒绝，以及密码原位变化后的 HMAC 失败关闭。Python AST 和 `git diff --check` 通过。全量历史回归包括隔离 Broker 测试，正式 Broker 未参与 PostgreSQL 测试。

## WS01-02-A Runtime 交付复验

真实 Docker Case `deliver6c1a2b` 通过宿主入口 Provision 和 Runtime 检查，数据库 OID `16641`、Owner OID `16639`、Runtime OID `16640`。Runtime 镜像、网络、用户、标签和单一密码绑定挂载经实际容器检查，挂载为只读，未挂载 Bootstrap 或 Docker socket。另一独立容器以相同用户和只读绑定实测可读取自己的文件，写入失败 errno `30`，其他 Case 和管理员凭据路径不存在。Cleanup 后正式 Runtime 重试拒绝连接，数据库及角色已删除。测试容器及凭据和绑定文件按登记身份定点删除。

真实 NTFS 替换测试将密码文件替换为内容相同的不同文件，原文件 ID `4503599627825458`，替换文件 ID `2533274790850872`。宿主验证返回 `CASE_CREDENTIAL_BINDING_INVALID`，恢复原文件后绑定再次通过，测试文件随后清理。

**剩余阻断。** 宿主进程独占锁和辅助容器缺少可恢复的共同登记。宿主被终止后可能保留锁，而已创建容器可能继续运行。当前实现拒绝未知锁及资源，尚未证明新宿主进程可安全识别和接管。尚未执行宿主进程各崩溃点的完整真实故障注入，本阶段不得标记完成。此前九阶段 Case 状态机的 20 次独立进程中断矩阵未改变，不能替代宿主入口故障矩阵。

本轮 Windows 完整回归 275 项中 265 通过、1 错误、9 跳过。错误为既有隔离 Broker 测试清理临时 `registry.identity` 时 Windows 返回共享冲突 WinError 32，单项重跑通过，未修改 Broker 代码。完整回归因此尚未通过。

## 宿主崩溃恢复最终验收检查

本轮重新核对了固定 Run 的 Manifest SHA-256、Engine、容器、镜像、网络、卷和挂载，身份保持一致。Windows 临时文件的真实独立进程实验表明，持锁进程存活时第二进程无法获取字节范围锁，强制终止持锁进程后第二进程能够获取该锁。此实验验证了内核锁能力，正式 Provisioner 尚未接入该机制。

既有隔离 Broker 重启测试原先强制终止子进程，可能在该进程启动的 ACL 查询子进程仍持有文件时进入临时目录清理。测试现通过 stdin 通知服务线程退出，并等待进程正常退出及文件句柄释放，带有有限超时，保留原有断言。具体 WinError 32 的持有进程未被事后捕获，竞争来源为推断。正式 Broker 功能未修改。

正式宿主入口尚缺容器创建意图、已创建容器身份及进程终止后的恢复登记。当前锁文件仍可能在宿主进程终止后保留，已创建的容器也可能继续运行。尚未执行本轮要求的宿主进程故障矩阵，WS01-02-A 继续为 `PARTIALLY_ACCEPTED`。

修改测试后的 Windows 全量回归 275 项，266 通过、0 失败、9 跳过。PostgreSQL 定向回归 31 项，22 通过、9 跳过。AST 及 `git diff --check` 通过。原生 PostgreSQL 16.15 的 26 项结果为上次真实测试，本轮未重复执行。

### 内核锁接入

本地宿主入口现使用 Windows `DELETE_ON_CLOSE` 文件句柄占有既有 Run 锁路径，进程死亡时由内核释放。真实固定 Run 测试中，独立持锁进程 PID `9692` 被强制终止后，新进程成功获取该 Run 锁，退出后锁文件不存在。真实 V3 守卫也已成功持有并释放此锁。历史空锁或其他未知锁继续拒绝并保留现场。

新建辅助容器前检查固定 Run 的 `local-provisioner` 和 `local-runtime` 标签，发现任何未处理的辅助容器即失败关闭。容器创建意图、执行批次和容器身份仍未持久化登记，新进程不能自动判定并接管这些容器，不能将上述安全拒绝视为自动恢复。实际 Docker 进程崩溃故障矩阵尚未执行。

### 现场状态变化

2026-12-06 09:12（UTC+8）复核时，受保护容器 `bee61455e845b9fdd8f8e9ec326fa35d4713c428671323cd13b4e0e10acd260c` 为 `exited`、退出码 255，结束于 09:05:41.875799，原启动时间和重启次数不变。候选容器 `5515f733c1f2712b7bf69346e774cc7bad88dda4cb36556160c467469350c93b` 同为 `exited`、退出码 255，结束于 09:05:41.875782。两个 Manifest 哈希保持原值。Windows 最近启动时间为 09:04:27，Broker 为 STOPPED、状态码 1077。时间相近不构成因果证明，退出原因仍为 UNKNOWN。本轮未重启系统或操作这些服务及容器，已停止依赖真实 Docker 的后续操作。

中断后继续的测试结果：Windows 完整回归 278 项，269 通过、9 跳过、0 失败。PostgreSQL 定向回归 34 项，25 通过、9 跳过。独立进程锁测试使用真实基础解释器及虚拟环境依赖，避免虚拟环境启动器与实际执行进程不一致；强制终止后锁重新获取通过。Python AST 和 `git diff --check` 通过。宿主辅助容器持久登记和自动接管仍未实现，真实 Docker 故障矩阵受现场状态变化阻断。

继续实施时新增 `postgres_local_intent.py`，在 Docker Create 前登记 Run、Case、操作、镜像、网络与随机批次，创建后记录完整容器 ID，容器标签包含同一批次。隔离 NTFS 测试验证意图冲突拒绝、创建后登记及批次不匹配拒绝。此阶段只实现了持久登记和失败关闭，尚未实现中断后识别与自动接管。目录项的断电持久性也未实测。由于候选与受保护 PostgreSQL 容器仍处于 `exited`，本轮未执行真实 Docker 修改或故障注入。

本轮 Windows 完整回归 279 项，270 通过、9 跳过、0 失败。新增意图与批次的隔离测试已包含在回归中。自动恢复、辅助容器和持久意图的一致性，以及真实 Docker 故障恢复仍待完成。

### 负责人授权后的恢复与单项真实故障

负责人授权启动两个已退出的 PostgreSQL 容器。启动前核对两个 Manifest SHA-256、Engine ID、容器完整 ID、镜像、Compose 标签、网络 ID、Volume 创建身份及挂载，两个容器随后均为 `running healthy`。受保护容器启动时间更新为 `2026-12-06T01:32:51.110221920Z`，重启次数为 0，网络 Endpoint ID 因重新连接而变化。两个 Manifest 哈希未改。

本地入口新增 `--recover`。在创建意图及批次存在时，仅当实际匹配容器唯一、完整 ID 及标签、镜像、网络、挂载、命令均符合预期时，才恢复该容器。若先前已登记完整 ID，必须与实际 ID 一致；运行中的容器等待退出，成功后验证结果并精确回收。未知容器、冲突意图和执行失败均保留现场。

真实 Case `recovery3a91c2` 中，宿主进程 `6164` 在 Docker Create 完成、登记容器 ID 之前被强制终止。新进程读取意图，按批次找回唯一容器 `26fcdea3db504cadfa065b79b84c7d1feb9a911e8ba2ba291e2a7b5705ec3f1a` 并恢复，Case 进入 `CASE_READY`，数据库 OID `24579`、Owner OID `24577`、Runtime OID `24578`。随后通过入口 Cleanup，状态为 `CLEANUP_COMPLETED`，测试凭据按 NTFS 文件身份清理。

该结果仅覆盖 Create 后、登记前的一个真实宿主中断点。创建意图存在但找不到容器、容器移除后意图尚未清除、以及失败或多容器状态目前仍需人工处置。运行中终止、Cleanup 中断、恢复再次终止等宿主矩阵尚未完成，WS01-02-A 继续为 `PARTIALLY_ACCEPTED`。

恢复分支修改后的 Windows 全量回归执行 279 项，270 通过、9 跳过、0 失败。另一次回归与本次并行执行，结果同为 270 通过、9 跳过。AST 与 `git diff --check` 通过。固定 Run 当前没有遗留本地意图文件或 Run 锁。

### 九阶段独立进程中断矩阵

所有行均为真实 Docker PostgreSQL。每次在指定点终止独立子进程，退出码为 -9，使用新进程恢复并重复执行。数据库 OID 在被终止时不存在则记为缺失。

| Case | 阶段 | 时点 | 被终止进程 PID | 恢复前状态 | 恢复前数据库 OID | 恢复后状态 | 数据库 OID | Owner OID | Runtime OID |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| mx6d9ef10 | PROVISIONING | before | 7 | 无 | 无 | CASE_READY | 16460 | 16458 | 16459 |
| mx6d9ef11 | PROVISIONING | after | 23 | PROVISIONING | 无 | CASE_READY | 16468 | 16466 | 16467 |
| mx6d9ef12 | ROLES_CREATED | before | 38 | PROVISIONING | 无 | CASE_READY | 16478 | 16476 | 16477 |
| mx6d9ef13 | ROLES_CREATED | after | 53 | PROVISIONING | 无 | CASE_READY | 16488 | 16486 | 16487 |
| mx6d9ef14 | DATABASE_CREATED | before | 68 | ROLES_CREATED | 16496 | CASE_READY | 16496 | 16494 | 16495 |
| mx6d9ef15 | DATABASE_CREATED | after | 83 | ROLES_CREATED | 16504 | CASE_READY | 16504 | 16502 | 16503 |
| mx6d9ef16 | PERMISSIONS_APPLIED | before | 98 | DATABASE_CREATED | 16512 | CASE_READY | 16512 | 16510 | 16511 |
| mx6d9ef17 | PERMISSIONS_APPLIED | after | 113 | PERMISSIONS_APPLIED | 16520 | CASE_READY | 16520 | 16518 | 16519 |
| mx6d9ef18 | CASE_READY | before | 128 | PERMISSIONS_APPLIED | 16528 | CASE_READY | 16528 | 16526 | 16527 |
| mx6d9ef19 | CASE_READY | after | 143 | PERMISSIONS_APPLIED | 16536 | CASE_READY | 16536 | 16534 | 16535 |
| mx6d9ef110 | CLEANUP_INTENT | before | 162 | CASE_READY | 16544 | CLEANUP_COMPLETED | 16544 | 16542 | 16543 |
| mx6d9ef111 | CLEANUP_INTENT | after | 177 | CASE_READY | 16552 | CLEANUP_COMPLETED | 16552 | 16550 | 16551 |
| mx6d9ef112 | DATABASE_CLEANUP | before | 192 | CLEANUP_INTENT | 16560 | CLEANUP_COMPLETED | 16560 | 16558 | 16559 |
| mx6d9ef113 | DATABASE_CLEANUP | after | 207 | DATABASE_CLEANUP | 16568 | CLEANUP_COMPLETED | 16568 | 16566 | 16567 |
| mx6d9ef114 | ROLE_CLEANUP | before | 222 | DATABASE_CLEANUP | 无 | CLEANUP_COMPLETED | 16576 | 16574 | 16575 |
| mx6d9ef115 | ROLE_CLEANUP | after | 237 | ROLE_CLEANUP | 无 | CLEANUP_COMPLETED | 16584 | 16582 | 16583 |
| mx6d9ef116 | CLEANUP_COMPLETED | before | 252 | ROLE_CLEANUP | 无 | CLEANUP_COMPLETED | 16592 | 16590 | 16591 |
| mx6d9ef117 | CLEANUP_COMPLETED | after | 267 | ROLE_CLEANUP | 无 | CLEANUP_COMPLETED | 16600 | 16598 | 16599 |
| mx6d9ef118 | CASE_READY | committed | 278 | CASE_READY | 16608 | CASE_READY | 16608 | 16606 | 16607 |
| mx6d9ef119 | CLEANUP_COMPLETED | committed | 297 | CLEANUP_COMPLETED | 无 | CLEANUP_COMPLETED | 16616 | 16614 | 16615 |

活动会话测试在 CLEANUP_INTENT 持久化后终止独立进程 14，退出码 -9。新进程在会话仍存在时返回失败，终止持有会话的专用测试进程并排空后，新进程及其重复执行均到达 CLEANUP_COMPLETED。数据库 OID 16625，Runtime OID 16624。


### 2026-12-06 宿主运行中断补充证据

本轮在已登记 Engine `48b806ba-e30d-48a2-be42-ae75c0bb41ec`、候选 PostgreSQL 完整容器 ID `5515f733c1f2712b7bf69346e774cc7bad88dda4cb36556160c467469350c93b`、Manifest SHA-256 `3EB13AE320874ECE4127B59B71FD37360EEFCD719BBA4B7655C1DBDEC274325D` 和数据库 system identifier `7715873180292333602`、控制库 OID `16384` 下，使用独立 Case `hostrun9ec14abd42` 进行一次真实宿主中断。通过受控 advisory lock 保持执行窗口，确认辅助容器 `83e14eb7035f59f5964e27b7e91561e8fa7a30e9e8d15c92fb02af13800d73a0` 处于 `running` 后，强制终止独立宿主 PID `8692`。新宿主进程通过原批次恢复同一容器，未在恢复时新建容器，得到 `CASE_READY`，数据库 OID `24587`、Owner OID `24585`、Runtime OID `24586`。后续独立 Cleanup 返回 `CLEANUP_COMPLETED`；SQL 独立查询数据库数和角色数均为 0，按 Case 标签检查无容器残留。三份凭据文件及空目录在核验 ACL、NTFS 文件身份和单链接后通过已验证句柄删除。控制库的 `CLEANUP_COMPLETED` 审计状态按生命周期设计保留。

该结果仅证明运行中断这一项。Cleanup 意图、新连接限制、活动会话排空、数据库及角色删除、意图清除前中断、恢复过程中再次终止，以及无容器、多容器、容器 ID 不符和 Engine 不可访问的本轮真实宿主矩阵均未完成，结果为 `UNKNOWN`，不得以此前 Case 状态机的容器内故障测试替代。已知恢复入口在辅助容器已删除而意图仍存在时无法证明完成并拒绝继续，保留现场。完整测试达到本轮要求前，WS01-02-A 仍为 `PARTIALLY_ACCEPTED`。

Windows 全量回归最初 279 项中 1 项失败、9 项跳过：独立锁测试子进程缺少模块路径，已修复测试启动路径；重跑 279 项，270 通过、0 失败、9 跳过。PostgreSQL 定向回归 35 项，26 通过、0 失败、9 跳过；跳过的真实 Unix socket 测试不计为真实 SQL 通过。本轮没有重跑 PostgreSQL 16 原生全量 SQL 或完整宿主矩阵。


### 2026-12-06 容器删除与 Intent 收尾恢复

宿主入口在辅助容器退出码为 0、容器身份和输出符合操作专属格式后，将规范化的非秘密结果及 SHA-256、退出码与 Run、Case、Action、Batch、容器完整 ID、镜像和网络身份一起原子发布为受保护的 `COMPLETED` 意图，然后才删除容器。恢复时容器仍在则重新核验身份、结果并删除；容器不存在时须有完整回执，并以完整 ID 确认容器不存在，才允许清除 Intent。无回执、多容器、身份不符和 Docker 访问失败仍失败关闭。Intent 已清除后的 `--recover` 拒绝凭空推断成功，普通重复 Cleanup 通过。

真实 Docker PostgreSQL 独立 Case `receipt3fa9d0f04f`：在回执发布后、删除容器前终止宿主 PID `29020`，新进程继续原容器并完成清理。独立 Case `receipt88619bec54`：在删除容器后终止宿主 PID `17652`，恢复进程 PID `33508` 在清理 Intent 前再次被终止，第三进程完成恢复。两个 Case 均验证 Intent 清除后的重复 `--recover` 安全拒绝、重复 Cleanup 成功；独立 SQL 分别确认数据库及角色计数为 0、状态 `CLEANUP_COMPLETED`，辅助容器和凭据文件已清理。

独立 Case `runtimeregress12219539` 经真实 Docker 完成 Provision、Runtime 身份检查和 Cleanup，凭据文件按核验句柄删除；独立 SQL 确认数据库和角色计数为 0。此前 A/B、会话排空与凭据撤销证据不因本次测试而重算。

Windows 全量回归 280 项：271 通过、0 失败、9 跳过；PostgreSQL 定向回归 36 项：27 通过、0 失败、9 跳过。9 项 Unix socket 真实 SQL 测试在 Windows 环境跳过；本轮未重跑 PostgreSQL 16.15 原生全量 SQL。缺少成功回执、容器身份不符及 Engine 不可访问的真实独立宿主进程故障测试，以及完整 WS01-02-A 其余故障矩阵尚未全部完成；本轮不得将 WS01-02-A 或 WS01-02 标记为 ACCEPTED。


### 2026-12-06 应用 Case 连接入口补充

后端数据库入口增加显式 WS-01 Case 模式：提供 Run、Case、database OID 和 runtime role OID 后，使用只读凭据文件及受控容器内 PostgreSQL 地址创建连接，在交给应用前核对当前数据库、角色及其 OID；标识缺失、格式错误、连接失败或身份不符时拒绝，不回退到 `DATABASE_URL`。普通非 WS-01 模式保留既有入口。入口单元测试包含字段缺失、错误 Run/Case、错误 OID、错误实际角色与数据库、凭据缺失及异常信息脱敏；SQLAlchemy 模式选择使用独立子进程检查。

真实 Docker 测试 Case `appcase0938360dfc`：正式 Provisioner 成功创建测试 Case；独立 Runtime 以只读挂载的当前应用连接模块和该 Case 凭据连接真实 PostgreSQL，核验数据库、角色及 OID 通过。随后 Cleanup 成功；独立 SQL 检查数据库及角色均不存在、状态为 `CLEANUP_COMPLETED`，测试辅助容器和凭据文件已回收。该测试验证应用连接模块本身，未在 Docker 内启动完整 FastAPI/SQLAlchemy 应用，不能替代完整应用集成验收。WS01-02 和 WS-01 仍未全部完成。

补充独立 Docker Case `appcase5d92fa9cee`：正确数据库、角色和 OID 连接通过；分别使用错误数据库 OID 与错误角色 OID 均由应用连接模块拒绝。Cleanup 后独立 SQL 结果为数据库 0、角色 0、`CLEANUP_COMPLETED`，按 Case 标签未发现测试容器。正式 FastAPI/SQLAlchemy 容器端到端仍为 UNKNOWN。

本轮 Windows 基础设施回归共 285 项：276 通过、0 失败、9 跳过；PostgreSQL 定向 36 项：27 通过、0 失败、9 跳过。一次先前全量执行因隔离 Broker 测试终止虚拟环境启动器而遗留子进程文件句柄导致 WinError 5；测试进程改为使用实际基础解释器并补充依赖路径，定向 8 项和上述重跑通过。没有修改正式 Broker。


### 2026-12-06 FastAPI / SQLAlchemy 真实 Docker Case

独立 Case `fastapi5cf54a4d8c` 使用固定镜像、内部网络和只读挂载启动真实 FastAPI 应用；在容器内通过 HTTP 请求 `/api/v1/health`，由正式 SQLAlchemy 入口连接该 Case PostgreSQL，数据库健康结果为 `ok`。测试刻意将 Redis 健康目标限定到容器自身未使用端口，因此这不是全服务健康验收。Cleanup 后独立 SQL 查询数据库和角色数量为 0、状态 `CLEANUP_COMPLETED`，按 Case 标签无容器残留，凭据文件已按身份删除。

首次 Case `fastapi0da0ed5cfb` 在容器启动前因探针将目录按文件路径比较而拒绝；该已登记容器经完整 ID、镜像、标签、命令、网络和只读挂载核验后删除，随后正式 Cleanup 与凭据清理成功。修正仅在探针中使用受守卫目录的实际文件身份比较。
