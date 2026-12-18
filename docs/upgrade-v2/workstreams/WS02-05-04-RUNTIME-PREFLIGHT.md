# WS02-05-04 Runtime 辅助容器预检整改

状态：无数据库预检完成；等待下一阶段授权，不代表真实 PostgreSQL 验证通过。

## 根因和证据

上次一次性辅助命令通过 `docker run` 覆盖镜像 CMD 为 `python -B -c ...`，将工作区 `backend/app` 只读挂载到 `/opt/case/app` 并设置 `PYTHONPATH=/opt/case`，但没有指定工作目录。只读镜像 inspect 确认当时使用的 `omni-commerce-ai-backend:latest` 工作目录为 `/app`、Entrypoint 为 null。Dockerfile 也声明 `WORKDIR /app` 并 `COPY . /app`；Compose 未覆盖 backend 工作目录。

本次通过只读 `docker image save` 流检查镜像文件，确认存在 `/app/app/db/session.py`（SHA-256 `02d05caf5dbb1ae6b6cfd24e4eaaf01cc9bed2a2620673f52e1ae402fb801142`），其源码直接以 `settings.database_url` 建立 Engine，没有 CaseIdentity。上次辅助容器记录的实际异常是尝试连接其自身 `::1 / 127.0.0.1:5432` 并被拒绝。新的本机 Python `-c` 无数据库实验验证：工作目录中的 `app` 优先于 PYTHONPATH 指向的另一个 `app`，实际 `app.__file__` 指向工作目录内的应用。

上述镜像内容、启动参数、Python 优先级实验和上次错误共同支持“镜像旧代码遮蔽挂载代码”的根因。上次辅助进程没有记录实际模块 `__file__`，因此不能声称已直接捕获该历史进程的 `__file__`；本轮未重启容器去补造这项证据。

## 测试基础设施改动

- `infra/test-safety/ws020504_runtime_launch.py` 只构造启动参数，不执行 Docker：固定 `--workdir /opt/case` 和 `--entrypoint python`、只读挂载 `/opt/case/app`、Case 记录、源码摘要、凭据、预检和测试程序；只接受固定格式的 Run / Case、网络 ID 和镜像摘要；从 READY 的 V3 Case 记录传递数据库 / Runtime OID，拒绝清单或源码摘要不一致。命令不传入 `DATABASE_URL`，也不嵌入凭据内容。JWT 及幂等 HMAC 配置通过变量名传入，正式测试须由宿主进程单独提供本次 Case 的临时测试值，不得使用生产密钥或记录明文。
- `infra/test-safety/ws020504_runtime_preflight.py` 作为测试程序入口，先检查实际工作目录、`app` 导入来源、两个 Case 工厂源码哈希、原始 V3 Case 记录状态和身份。随后验证 `AsyncSessionLocal` 绑定的 Engine 没有普通数据库 URL，并验证连接池 creator 的闭包指向正式 `_case_connection` / `connect_case`。预检用受控 `asyncpg.connect` 替身捕获实际工厂的 host、port、数据库及角色参数，再与 Case 记录核对；该过程不读取真实密码，也不创建数据库连接。全部通过后才执行传入的测试程序，并输出实际 `session_file` 和 `case_file`。
- 连接前的静态核验并不能证明服务器上 OID 仍然匹配。正式执行时，宿主仍必须通过 WS-01 已验收生命周期 attestation 核验 Engine、网络、Run / Case、原始 Case 记录和凭据身份，并在辅助容器整个生命周期内固定这些只读挂载；工作区快照摘要须由可信宿主从实际文件计算。不能使用手工伪造的 Case 记录替代 attestation。实际连接后的数据库 / Runtime OID 仍由已验收的 `connect_case` 验证，需在新的专属 Case 中实测。

## 无数据库验证

运行：`backend/.venv/Scripts/python.exe -B -m pytest -p no:cacheprovider --basetemp <新建的系统临时目录> infra/test-safety/test_ws020504_runtime_preflight.py -q`，设置 `PYTHONDONTWRITEBYTECODE=1` 和测试进程 `PYTHONPATH=backend`。最终结果：19 通过、0 失败、0 跳过。首次尝试使用 pytest 默认临时根时因已有目录权限拒绝产生 10 项 setup error；随后使用唯一临时目录，修正测试替身参数后重跑通过，没有删除或修改该已有临时根。

测试覆盖工作目录错误、旧应用遮蔽、缺失 / 无效 Case、普通 DATABASE_URL、错误 Engine creator、源码哈希不符、数据库 / Runtime OID 和名称不符、Owner 不符、已清理 Case、实际连接工厂的错误目标，以及预检失败时测试程序不得启动。正例使用当前真实 `app.db.session` / `app.db.ws01_case` 源码和真实 SQLAlchemy Engine 对象，连接函数和密码读取为替身；测试实际检查本机模块 `__file__`。未连接 PostgreSQL、创建 Run / Case 或执行迁移。

本轮未运行新的容器；因此生产镜像内修复后 `/opt/case/app/db/session.py` 的实际 `__file__`、容器内 Engine 及下一次真实 Case 身份仍为 NOT VERIFIED。下一阶段须先取得授权，创建新的专属 Case，再使用经 attestation 的原始 Case 记录和本入口验证；不能复用已清理的 Case。
