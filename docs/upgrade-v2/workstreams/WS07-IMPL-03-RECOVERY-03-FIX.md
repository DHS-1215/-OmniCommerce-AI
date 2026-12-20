# WS07-IMPL-03-RECOVERY-03 Mount 修复

Docker Desktop 在容器 Created 状态下报告 Bootstrap Source 为 `D:\omni-commerce-ai\.ws01-secrets\ws01st65462a20b516af1df8ceeb28\postgres\bootstrap.password`，与封存 Compose 渲染及实际文件一致。Inspect 报告 Destination 为 `/run/ws01/postgres/bootstrap.password`、Type 为 bind、RW 为 false、Mode 为 ro、Propagation 为 rprivate。文件 ACL、规范路径、链接检查和同文件身份通过。原 `gate.same_path(engine_source=True)` 仅接受 Desktop Linux 映射，导致 Windows Source 在 CREATE_ONLY 阶段被判为 SECRET_MOUNT_MISMATCH。

修改 WS-01 已验收的 `gate.py` 和 `lifecycle.py`，限定 Windows Source 兼容条件为 Windows 主机上的 PostgreSQL，以及经 Docker context 核验的本机 `desktop-linux` 命名管道。快照和有效配置两处均继续调用 `gate.same_path`，相同文件、链接、类型、目标、只读、ACL 与资源身份检查继续生效。未变更 Compose、Evaluation 或历史迁移。

在 `test_gate.py` 和 `test_lifecycle.py` 增加本机条件、错误 endpoint 和同文件不匹配的回归。两文件合计 **164 passed**。实际 Docker 中，原容器通过修复后的快照和有效配置复核，新容器通过正式 create-only 和 start，正式 Case verify 通过。详见 [资源和 PostgreSQL 身份](WS07-IMPL-03-DELIVERY.md)。

原 Run 为 FAILED_UNKNOWN，正常 create-only 不接受该状态，保留原历史及资源。通过正式生命周期创建新的专属 Run 和 Bootstrap。未执行原 Run 状态转换或清理。

未发现新的实质性 P0/P1。P2 为原未启动资源留存，正式测试和限定清理待后续审查。分支 `feature/v2-governance-foundation`、HEAD `b578efc893204c502d1547b14c3ac797cb7fe914`，暂存区为空。已跟踪修改 48 → 49，未跟踪文件 114 → 115。文档改动为 DELIVERY、HANDOFF 和本记录。
