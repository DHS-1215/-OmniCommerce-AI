# WS-01 Infrastructure 与安全测试基础

更新日期：2026-11-30。状态：NOT_STARTED。本文是 GOV-001 的规划交付，不代表工作组已启动或能力已验收。事实证据分级见 [基线报告](../BASELINE_REPORT.md)，统一约束见 [开发规范](../DEVELOPMENT_RULES.md)，依赖见 [工作组索引](README.md)。

## 1. 工作组目标

建立独立 Python 环境、锁定依赖和可销毁测试基础，使构建与测试可复现并防止污染开发或生产数据。

## 2. 当前系统基线

此前环境核验确认当前解释器 D:\anac\python.exe 缺多项依赖且部分版本低于声明；未发现锁文件。现有集成测试隔离未证明，详见基线报告。

## 3. 已有能力

已有 pyproject、Dockerfile、Docker Compose、pytest tests 与局部 Mock Session；这些是配置和代码事实，不等于可复现构建或隔离环境已验收。

## 4. 当前缺陷

conftest 仅隔离代理；认证测试使用应用 Session 提交，API 测试默认端口不统一；没有已证明的独立 PostgreSQL 和外部数据清理机制。

## 5. 本次开发范围

Python 独立环境、依赖锁定、Docker、PostgreSQL/Redis/Qdrant/OpenSearch/MinIO 独立测试资源与环境隔离、Fixture、数据清理和可复现构建。为 WS-05 提供隔离测试环境及基础设施合同；必须覆盖失败、中断和并发情况。

## 6. 明确不做的内容

不在本轮安装依赖、启动容器或跑测试；不清空开发卷、不复用生产凭据，不修复业务路由或更换业务存储。不替 WS-05 决定产品 Agent 的任务执行架构、Checkpoint、持久化、调度或恢复方案。

## 7. 目标技术架构

每次运行生成受控标识；测试使用独立数据库实例/数据库及专用低权限身份，外部服务采用独立实例或经证明安全的命名空间。运行前核对目标、可销毁标识和清理边界，默认拒绝未知目标。

## 8. 核心技术选型及理由

Python 环境工具（venv/uv 等）、锁文件方案、镜像固定策略和实例隔离级别为 TBD。以支持 Windows/容器一致性、可复现安装、数据安全和可维护性为选型理由，避免仅靠 APP_ENV 标记。

## 9. 相关代码模块

已存在 `backend/pyproject.toml`、`backend/Dockerfile`、`docker-compose.yml`、`backend/tests/conftest.py`、`backend/app/db/session.py`。新增测试配置/Fixture 的具体位置后续评审确定。

## 10. 前置依赖

GOV-001 验收；需先盘点现有数据与端口归属，只读设计先行。实际创建可销毁资源和安装依赖需在专项范围内获准。

## 11. 下游依赖

WS-02 的 P0 复现修复、WS-00 测试门禁、WS-03 至 WS-07 集成测试均等待本组对应隔离能力；WS-05 使用本组提供的隔离测试环境和基础设施合同，产品 Runtime 方案由 WS-05 负责。

## 12. 开发任务规划

1. 核对解释器、依赖兼容、目标平台并审查锁定方案。
2. 设计独立 PostgreSQL、Redis 数据库/前缀、Qdrant collection、OpenSearch index、MinIO bucket/前缀的隔离矩阵。
3. 设计误连拒绝、Fixture 生命周期及范围化清理；对提交行为不能仅依赖 rollback。
4. 审查后实施环境与构建，验证失败清理、并发与重建；再向下游交付安全运行入口。

## 13. 测试策略

在专用资源中验证干净构建、重复构建、成功/失败清理、并发互不影响。故意输入开发目标应在任何写操作前拒绝；故障中断的残留由有界清理回收，不执行无范围删除。

## 14. 验收标准

解释器和锁定安装可复现；测试资源与开发资源有可核查分界；误连被拒绝；已提交数据和外部对象可清理；无开发数据变化的证据齐全。五类存储逐项验收，不以 PostgreSQL 通过代替全部通过。

## 15. 交付物

环境与依赖清单、隔离资源矩阵、锁定方案及后续获准实现、Fixture 合同、清理/重建说明和验证记录。

## 16. 风险和遗留问题

Conda 共用环境、Docker 卷误用、异步连接跨事件循环、服务名/端口误指向及失败残留。Redis 单库编号未必足够隔离，测试资源清理权限和隔离方式均为 TBD，需按真实拓扑评审；产品任务执行架构由 WS-05 负责。

## WS01-FINAL-01 执行记录

当前状态：`IN_PROGRESS`。Redis Case 适配器增加运行身份校验和本 Case 前缀读写检查，已做 Mock 测试；统一 V3 Case 入口和五服务正式 Docker 验收尚未完成。身份持久绑定、异常恢复及清理安全边界仍需在正式入口实现并验证。不得用历史专项探针或本轮 Mock 测试代替验收。

## WS01-FINAL-02 执行记录

状态为 `IN_PROGRESS`。Redis 接入正式 V3 Case 入口。使用 `lifecycle.py prepare --service redis --context desktop-linux` 生成新 Run，按 Run ID 执行 `new-redis-secrets.ps1`、`create-only` 和获准的 `start`。通过以下入口操作已就绪 Run。

```powershell
python infra/test-safety/lifecycle.py case --run <RUN> --context desktop-linux --case a provision
python infra/test-safety/lifecycle.py case --run <RUN> --context desktop-linux --case a verify --peer b
python infra/test-safety/lifecycle.py case --run <RUN> --context desktop-linux --case a revoke
python infra/test-safety/lifecycle.py case --run <RUN> --context desktop-linux --case a rotate
python infra/test-safety/lifecycle.py case --run <RUN> --context desktop-linux --case a cleanup
python infra/test-safety/lifecycle.py case --run <RUN> --context desktop-linux --case a recover
```

Runtime 凭据文件在 ACL 受保护的 V3 状态根中，与 Case JSON 同名但扩展名为 `.password`，撤销或清理后移除。Redis 进程身份变化时拒绝恢复，已验证的恢复范围限于宿主进程中断且 Redis 进程保持原身份。

真实 Docker Run `ws01stf427b755e53c273b486102e6` 验证 A/B 本范围读写及双向跨 Case key 读写与频道发布拒绝，撤销 A 后原凭据认证失败而 B 保持可访问，A 重新授权获得新代次。宿主进程在写入 `READY`、`REVOKED`、`CLEANED` 前被分别强制终止。三个窗口均在锁持有时拒绝并发恢复，随后由新进程恢复并重复确认。独立查询确认三组 Case ACL 用户和键不存在，Docker 容器、网络、卷及测试凭据均已回收。工作区保留 `ws01-final-02-redis.log`、`ws01-final-02-recovery.log` 和 `ws01-final-02-cleanup.log`。

已建立连接的断开和轮换后旧凭据的再次尝试未在本轮正式验收单独取证，完整中断矩阵仍待补齐。PostgreSQL、Qdrant、OpenSearch 和 MinIO 尚未接入该入口。

## WS01-FINAL-03 执行记录

WS-01 保持 `IN_PROGRESS`。基线为 `54e48f8`，范围为 Qdrant V3 Run 与 Case，复用现有锁、受保护的状态根、原子 Case 记录和 Qdrant JWT 签发合同。使用 `.venv-ws01` 运行。

```powershell
python infra/test-safety/lifecycle.py prepare --service qdrant --context desktop-linux
python infra/test-safety/lifecycle.py create-only --run <RUN> --context desktop-linux
python infra/test-safety/lifecycle.py start --run <RUN> --context desktop-linux --authorize-start
python infra/test-safety/lifecycle.py case --run <RUN> --context desktop-linux --case a provision
python infra/test-safety/lifecycle.py case --run <RUN> --context desktop-linux --case b provision
python infra/test-safety/lifecycle.py case --run <RUN> --context desktop-linux --case a verify --peer b
python infra/test-safety/lifecycle.py case --run <RUN> --context desktop-linux --case a revoke
python infra/test-safety/lifecycle.py case --run <RUN> --context desktop-linux --case a rotate
python infra/test-safety/lifecycle.py case --run <RUN> --context desktop-linux --case a cleanup
```

`prepare` 为本 Run 生成引导密钥，文件留在受保护的 V3 状态根中并以文件身份绑定。现有 Compose 环境合同接收该密钥，环境键值不会写进 Run Manifest。Case 记录使用创建前生成的绑定值命名独立 Collection，授权代次变化不改变 Collection。持久授权以 Qdrant 登记集合中的 Case 点为准。Qdrant 检查 JWT 所属 Case 和代次是否匹配已激活的登记点，撤销先同步更改登记，再验证旧令牌被拒绝。JWT 从受保护的 Case `.token` 文件交付，最长有效期一小时，撤销时移除。宿主中断后使用同一正式入口的 `recover`。

真实 Docker Run `ws01stefee89db5d75244e0477624c` 的 A/B 均通过本 Collection 读写及双向跨 Collection 读写拒绝，错误密钥和访问授权登记集合的 Runtime JWT 被拒绝。A 从代次 `2ed74bbcd14a9e686bacd1bd47f86ba2` 换到 `c7cb9ea8e56139b8407a5248c68b3366`，撤销和重授权后均验证原 JWT 被拒绝，B 保持可用。原始记录为 `ws01-final-03-run.log` 和 `ws01-final-03-cases.log`。本轮自动化定向测试 119 项通过，含 103 项身份和门禁测试、14 项共享 V3 合同测试及 2 项 Qdrant 模拟拒绝测试。对应日志为 `ws01-final-03-tests.log`、`ws01-final-03-contract-tests.log` 和 `ws01-final-03-provider-tests.log`。

Redis 遗留项保持登记。历史真实专项证据覆盖旧连接断开，正式入口仍待单独取证。Redis 换代后再次尝试旧凭据和 Redis 进程重启后的恢复仍未完成，本轮未改变 Redis 身份合同。Qdrant 令牌到期后的长时间中断恢复和 Docker 服务进程重启未包含在本轮宿主进程矩阵中。

通过 `test_v3_qdrant_recovery_docker.py <RUN> <CASE-PREFIX>` 从正式入口启动独立宿主进程。Collection 创建、绑定、签发、激活、撤销和清理前后合计 12 次进程终止均完成恢复，六组重复恢复返回一致状态。激活前与清理副作用后，持锁进程尚存时发起的两次并发恢复均被拒绝。主日志为 `ws01-final-03-recovery.log`。

独立管理请求返回空 Collection 列表，8 组已经清理的 Case 留有非秘密回执，旧 JWT 均被拒绝。测试容器、内部网络、卷及引导密钥按身份回收，并独立确认不存在。日志为 `ws01-final-03-cleanup.log`。首个已生成引导密钥但未通过镜像配置校验的预备 Run 也确认没有创建 Docker 资源，其密钥已回收。

## WS01-FINAL-04 执行记录

WS-01 保持 `IN_PROGRESS`。基线为 `381e445`。OpenSearch 通过 `lifecycle.py prepare --service opensearch`、`create-only` 和获准的 `start` 初始化专用 TLS 节点与 Security Plugin，再通过同一入口的 `case provision/verify/revoke/rotate/cleanup/recover` 执行 Case 操作。统一入口持有 V3 Run 锁并复核 Docker、Cluster UUID 和文件身份。适配器绑定 Index UUID 与独立 Role，Runtime 使用 Security Plugin 客户端证书身份映射，不创建内部密码用户。

管理员签发材料和 Runtime 证书私钥使用当前 Windows 用户的 DPAPI 加密持久化。容器客户端在 tmpfs 短暂使用解密材料。节点 TLS 私钥沿用服务所需的专用只读 PEM 挂载，宿主文件受 NTFS ACL 保护。证书撤销通过删除对应 Role Mapping 并验证数据访问被拒绝完成，TLS 客户端证书自身不依赖 CA 撤销列表。

恢复环境后，真实 Docker Run `ws01st1101a1ee713dc51b179818ce` 达到 `RUN_READY`。A/B 分别通过 Index UUID、证书身份和 Role 校验，各自读写、双向跨 Index 读写拒绝、无凭据访问拒绝和 Runtime 管理接口拒绝通过。A 撤销后旧证书访问被拒绝，B 保持可用。A 换代保留原 Index UUID，新证书可用且旧证书仍被拒绝。入口证据为 `ws01-final-04-retry.log` 和 `ws01-final-04-retry-cases.log`。

先前受 Windows 提交内存不足影响的 127 项定向回归在重试中全部通过。新增激活校验失败撤销映射的定向测试也通过。日志为 `ws01-final-04-retry-tests.log` 和 `ws01-final-04-provider-tests.log`。失败测试 Run 的已知容器、网络、卷和密钥，经身份核验后回收，保留非秘密回执与 `ws01-final-04-negative-cleanup.log`。

同一 Run 上，通过正式入口对 Index 创建、身份绑定、凭据签发、激活、撤销、清理分别作前后进程终止，共 12 个终止点。六组均经新进程恢复并验证重复执行一致，激活和清理阶段的两次并发恢复均被拒绝。独立查询确认 A/B 和六个故障 Case 的 Index、Role、Role Mapping 及密文凭据均不存在。Docker 容器、内部网络、专用卷和引导凭据文件按身份回收并确认无残留。[记录文件名] `ws01-final-04-recovery.log` 与 `ws01-final-04-cleanup.log`。

本轮恢复范围为 Case 阶段宿主进程终止。OpenSearch 服务重启和 Run 引导进程终止未纳入矩阵。PostgreSQL 与 MinIO 的统一入口接入，以及此前 Redis、Qdrant 的遗留验证仍未完成。

## WS01-FINAL-05 执行记录

WS-01 保持 `IN_PROGRESS`。基线为 `044d270`。MinIO 使用 `lifecycle.py prepare --service minio`、`create-only`、获准的 `start` 和统一 `case` 入口。Case 适配器在 V3 Run 锁内操作，复核 Docker 配置和数据卷身份，使用随机绑定值、现存 Bucket 的专用标签和精确 IAM Policy 核对资源归属。Runtime 仅获本桶对象读写、列举和删除权限。Root 引导材料和 Runtime 凭据使用 Windows DPAPI 加密持久化，客户端通过容器 tmpfs 临时接收对应凭据。

真实 Docker Run `ws01st38d96268cd6ccf8c9eecec16` 达到 `RUN_READY`。两个独立非 Root 用户各自完成对象读写、列举和删除，验证双向跨桶列举、读写、桶标签管理和 MinIO 用户管理拒绝。错误密钥及身份错配被拒绝。撤销 A 后旧凭据读写失败，B 保持可用，A 换代后新凭据可用且旧代次仍失效。日志为 `ws01-final-05-run.log` 和 `ws01-final-05-cases.log`。MinIO 和共享 V3 定向回归 113 项通过，日志为 `ws01-final-05-tests.log`。

Bucket 创建、Policy 配置、身份绑定、签发、激活、撤销和清理前后共 14 个独立宿主进程终止点全部恢复通过。七组重复恢复结果一致，激活和清理期间的两次并发恢复均被拒绝。核验身份后重启同一 MinIO 测试容器，新进程通过正式入口恢复 Case，原 Bucket 及授权继续可用，旧代次仍失效。日志为 `ws01-final-05-recovery.log` 和 `ws01-final-05-restart.log`。

十个 Case 完成清理。独立管理查询确认 Bucket 列表为空、Case Policy、Runtime 用户和密文凭据均不存在，Docker 容器、网络、卷和 Root 引导密文按身份回收。日志为 `ws01-final-05-cleanup.log`。保留非秘密清理回执供幂等恢复使用。PostgreSQL 正式接入及宿主恢复缺口、Redis 活动连接撤销与换代复验及服务重启、Qdrant 服务重启与令牌过期中断、OpenSearch 服务重启与引导中断仍在遗留清单。

## WS01-FINAL-06 执行记录

WS-01 保持 `IN_PROGRESS`。基线为 `8be0a66`。只为新建的一次性测试 Run 使用 `lifecycle.py prepare --service postgres --context desktop-linux --authorize-local-postgres` 登记本地凭据模式。按既有 PostgreSQL 引导合同准备该 Run 的只读 `bootstrap.password` 后，通过 `create-only` 和授权的 `start` 启动。统一 `lifecycle.py case` 入口经 V3 锁和 Docker 实体校验，接入已固定镜像的本地辅助容器、`PostgresCases` SQL 状态机和 HMAC 绑定的只读凭据文件。正式 Broker、Registry 与 Grant 的外部授权流程继续独立。

真实 PostgreSQL 16 Docker Run `ws01sted1968e4b77afbe64b9591e9` 上，A/B 两个 Runtime 独立读写。跨库连接和管理操作被拒绝，错误 Role 和密码被拒绝。状态由 Cluster 系统标识、控制库 OID、数据库与角色 OID 以及宿主凭据代次绑定。撤销禁用登录、清除 SCRAM 验证材料、撤回 CONNECT 并终止已核验的当前 Runtime 会话。已建立的 A 会话随后无法读数据，旧密码无法重连，B 仍可访问。A 换代后继续使用原数据库和角色 OID，旧密码被拒绝。日志为 `ws01-final-06-run.log` 与 `ws01-final-06-cases.log`。

通过正式入口实际强制终止 19 个独立宿主进程，覆盖意图、凭据签发、Owner 与 Runtime Role、数据库创建、身份绑定、激活、撤销和数据清理前后，并覆盖数据库已删除而辅助容器回执尚未发布的窗口。新进程核验并接续原辅助容器，数据库创建后持锁期间的并发恢复被拒绝。独立重启同一测试容器后，正式入口复核活动代次，旧密码继续失效。重启与宿主中断矩阵分别验证，未覆盖数据库进程和辅助进程同时异常退出。日志为 `ws01-final-06-recovery.log` 与 `ws01-final-06-restart.log`。

独立 SQL 查询确认 Case 数据库、专用 Owner 和 Runtime Role、遗留会话及未完成登记均为零。测试容器、网络、卷和凭据按身份回收，非秘密回执保留。定向自动化回归 138 项通过。日志为 `ws01-final-06-cleanup.log` 与 `ws01-final-06-tests.log`。Redis、Qdrant 和 OpenSearch 的既有遗留问题继续登记，等待集中收尾和五服务统一回归。

为保留历史本地辅助入口的行为，V3 测试表初始化和新增撤销换代操作使用专用协议参数。参数接线后在第二个独立 Run `ws01st5b73fcdddb4f1a362825a709` 重验创建、Runtime 读写、撤销会话、换代、旧密码拒绝和清理。第二个 Run 同样经独立 SQL 和 Docker 核验回收。日志为 `ws01-final-06-compatible.log`。

## WS01-FINAL-07 执行记录

WS-01 保持 `IN_PROGRESS`，基线为 `fd23f74`。本轮使用 `backend/.venv-ws01` 和 `desktop-linux`，各 Run 经正式 `prepare`、`create-only`、授权的 `start` 和 `case` 入口执行。测试脚本只在指定故障窗口暂停或终止进程，并独立核对服务身份、权限和清理结果。

| 遗留项 | 正式入口证据 | 原始日志 |
| --- | --- | --- |
| Redis 活动连接撤销、换代与服务重启 | Run `ws01stc3e3fc946bc35a350ded2138` 已认证的 A 连接在撤销后没有收到读请求的响应并断开，B 的同一连接仍读到原值。A 轮换后新凭据工作，旧密码认证失败。相同容器重启后 Redis 进程 ID 改变，新宿主进程核验 A 的同代次凭据、持久化的测试值和 B 的已撤销代次。 | `ws01-final-07-redis-retry-run.log`、`ws01-final-07-redis-retry.log` |
| Qdrant 待激活 JWT 过期与服务重启 | Run `ws01st425941d1edb70e18f0fa6cbf` 在 A 的授权记录为 `ACTIVATING`、Qdrant grant 为 `inactive` 时终止宿主 PID 12616，并发恢复被拒绝。测试 TTL 为 90 秒，实时时间跨过到期点后由新进程恢复，A 在原 Collection 上使用新代次，旧 JWT 被拒绝，B 的正在使用的代次未变化。同一容器实际重启后，A 新代次仍可读写，B 已撤销的未过期 JWT 被拒绝。 | `ws01-final-07-qdrant-run.log`、`ws01-final-07-qdrant.log` |
| OpenSearch Run 引导中断与服务重启 | Run `ws01st721c6dddd9526c9d234bc22c` 在 Docker 容器已启动、Manifest 仍为 `STARTING/DISPATCHING` 时终止宿主 PID 20196。并发授权启动被锁拒绝，新进程以相同 Docker 资源完成引导并达到 `RUN_READY`。服务重启后，新进程核验原 Cluster UUID、A/B Index UUID、Role 和 Role Mapping。A 的现有证书继续工作，B 的旧证书被拒绝，B 换代后再次通过双向 A/B 隔离。 | `ws01-final-07-opensearch-run.log`、`ws01-final-07-opensearch.log` |
| PostgreSQL 数据库及辅助进程同时异常退出 | Run `ws01st4e896bf76044fd1053a35337` 在 `database-after` 处终止宿主 PID 24748。正式状态保留 `PROVISIONING` 和辅助容器的 `CREATED` 意图。一次 Docker kill 令数据库与辅助容器均以 137 退出。新进程在同一数据库容器恢复后重启已登记的同一辅助容器，接续 SQL 日志，A 的数据库、Owner、Runtime OID 仍为 16421、16419、16420，Case 授权代次保持一致。重复恢复、双向隔离、B 的有效凭据和旧密码拒绝均通过。 | `ws01-final-07-postgres-retry-run.log`、`ws01-final-07-postgres-retry.log` |

Redis 使用 AOF 保留 Case 数据。新进程只有在 Docker 身份和持久化配置匹配时才恢复稳定的 Case 授权。旧 Run 保留原配置合同。Qdrant 待激活凭据过期时先确认并撤销该代次的 grant，再签发新代次。测试 TTL 仅能在创建一次性 Qdrant Run 时显式指定，正式默认仍为 3600 秒。PostgreSQL 仅为显式登记的 V3 本地 Run 重放符合原持久化意图且被强制终止的辅助容器，回执取自最近一次执行。

Redis 用新 Run `ws01stb09ebcd48afc9cd07af86dc3` 补验服务重启后为 B 换代，确认旧凭据保持失效，两组有效凭据仍双向隔离。该 Run 经独立服务查询和 Docker 核验回收。日志为 `ws01-final-07-redis-recheck-run.log` 和 `ws01-final-07-redis-recheck.log`。

Qdrant 用新 Run `ws01stf204a8c0cc9527b033933dfe` 再次等待待激活 JWT 实际过期，并补验服务重启后为 B 换代，旧 JWT 保持失效，两组有效 JWT 仍双向隔离。授权 grant、Collection、凭据和 Docker 资源均经独立核验回收。日志为 `ws01-final-07-qdrant-recheck-run.log` 和 `ws01-final-07-qdrant-recheck.log`。

OpenSearch 已验证容器启动后、Security Plugin 导入前的引导恢复。若进程断在 `SECURITY_INITIALIZING` 内部且导入完成回执尚未持久化，当前仍返回 `OPENSEARCH_BOOTSTRAP_REQUIRES_REVIEW` 并保留现场。该更窄窗口的自动恢复或安全回收尚无真实证据。

服务独立查询确认各 Case 命名空间、授权及凭据清理完成。Redis 查询 ACL 和键，Qdrant 查询 Collection 和 grant，OpenSearch 查询 Index、Role 和 Role Mapping，PostgreSQL 查询数据库、角色和会话。Docker 按 Run 身份核对容器、网络和卷；各脚本保留非秘密状态与回执。Redis 首次连接测试未获得可判定的 EOF，原始结果和清理分别保留在 `ws01-final-07-redis.log`、`ws01-final-07-redis-first-cleanup.log`。PostgreSQL 首次准备缺少该新目录的 SYSTEM 访问条目，未创建 Docker 资源，凭据已清理并使用新 Run 重试。首轮日志为 `ws01-final-07-postgres-run.log`。

Windows 定向回归共 177 项通过。共享 V3 合同与 Docker Mock 为 148 项通过，服务定向测试为 29 项通过。9 项需要显式配置的一次性原生 PostgreSQL 16 socket，未运行。合并收集的首次回归因旧 Mock 文件重新装载 `gate`，导致 9 项引用不同的异常类；分两个 Python 进程重跑通过。对应日志为 `ws01-final-07-targeted-tests.log`、`ws01-final-07-v3-contract-tests.log` 和 `ws01-final-07-provider-tests-final.log`。MinIO 保留 FINAL-05 真实 Docker 证据，本轮仅运行定向回归。五服务统一回归留在 FINAL-08。

最终只读复查覆盖本轮八个 Run，包括首次失败和两个补验 Run。按精确标签查询的服务容器、辅助容器、网络、卷数量均为零，各 Run 的引导凭据目录均不存在。日志为 `ws01-final-07-independent-cleanup.log`。

## WS01-FINAL-07-R1 OpenSearch 引导恢复

基线为 `31a1ec0`。先前的 `SECURITY_INITIALIZING` 分支统一拒绝恢复，无法区分安全索引缺失、导入仍在运行、配置部分写入和配置已完整但宿主回执丢失。本轮在现有 V3 Run 锁内持久化集群 UUID 和导入意图，继续使用 Run 已封存的 Docker、TLS 和八份配置文件身份。容器 tmpfs 中的内核文件锁覆盖实际 `securityadmin` 进程，宿主退出后运行中的导入仍然排斥恢复执行者。

正式 `lifecycle.py start --authorize-start` 核对集群、管理员证书、单节点上的 Security Plugin 版本，并通过保护索引的只读查询严格比对八种配置文档、索引 UUID 和插件健康。完整配置允许补写回执。只有精确的目标索引不存在响应允许重试，且实际导入前在同一容器锁内再次检查。部分配置、额外配置、内容不符及身份不明保留原状态和资源供复核。旧版无集群绑定的 `SECURITY_INITIALIZING` 意图继续拒绝自动接管。

| Docker 场景 | 结果 | Run 和原始日志 |
| --- | --- | --- |
| 导入完成后、回执写入前强制终止 | 独立查询显示同一 Security Index UUID 和八份文档版本，恢复和重复恢复均未重写配置。锁持有时并发请求被拒绝。 | `ws01st0180b5fee3ea37e5e6395673`，`ws01-final-07-r1-receipt.log` |
| SecurityAdmin JVM 正在运行时强制终止宿主 | 宿主 PID 10852 终止时观察到容器内 SecurityAdmin PID 676。恢复先收到 `OPENSEARCH_SECURITY_IMPORT_ACTIVE`。原导入完成后，新进程核验八份文档并补写 `RUN_READY`。 | `ws01stb0997b869598d853df0bf684`，`ws01-final-07-r1-during-retry.log` |
| 持久化导入意图后、启动工具前强制终止 | 经真实查询确认安全索引不存在，新进程执行导入并达到 `RUN_READY`，重复恢复保留索引 UUID 和文档版本。 | `ws01st11e1721449d4c0cbd23a1582`，`ws01-final-07-r1-retry.log` |
| SecurityAdmin 实际只写入 roles 文档 | 恢复返回 `OPENSEARCH_SECURITY_CONFIG_PARTIAL_OR_EXTRA`，保留 `STARTING`、容器、卷及原文档版本。正式 Case 清理入口拒绝该状态。 | `ws01st9b03dc025180e735cb7b8321`，`ws01-final-07-r1-partial-retry.log` |

FINAL-07 原八个 Run 按精确标签和凭据目录再次独立复查，结果均为零，见 `ws01-final-07-r1-prior-cleanup.log`。原报告的导入内部边界描述没有关联另一个当时保留的 Run。本轮部分导入 Run 为新建的一次性故障样本。正式恢复与 Case 清理先证明失败关闭，随后测试程序独立核验容器、网络、卷和专有引导材料归属，再回收整个专用环境。相关日志保留容器 ID、网络 ID、卷、Cluster UUID、Security Index UUID、凭据目录及删除回执。R1 的八个 Run 独立复查见 `ws01-final-07-r1-independent-cleanup.log`。首次导入中断探针在 Docker 启动前查询进程失败，首次部分导入探针遇到单文档导入后的工具非零退出。两次均保留原日志并核验回收，再用新 Run 复验。

OpenSearch 定向自动化 7 项通过，日志为 `ws01-final-07-r1-tests.log`。本轮补齐 FINAL-07 登记的 OpenSearch 引导恢复证据。WS-01 维持 `IN_PROGRESS`，下一阶段执行 FINAL-08 五服务统一回归。
