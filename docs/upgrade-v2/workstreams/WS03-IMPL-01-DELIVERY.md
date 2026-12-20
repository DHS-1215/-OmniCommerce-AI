# WS03-IMPL-01 交付与正式验收记录

项目负责人于 **2026-12-19** 正式批准 **WS03-IMPL-01 = ACCEPTED**。验收范围为 Provider / Model 注册和路由、参数安全边界及其定向修复；WS-03 整体为 **IN_PROGRESS**，WS03-REAL-01 为 **NOT_STARTED**。本记录不代表真实 Provider、真实网络或生产能力已经验收。

本轮工作区分支 `feature/v2-governance-foundation`，HEAD `b578efc893204c502d1547b14c3ac797cb7fe914` 为 WS-02 交付提交；WS03-IMPL-01 相关代码和测试仍在工作区，未指定 WS-03 验收 Commit，不能将上述 HEAD 误写为 WS-03 交付提交。

## 交付范围

- 在既有 Gateway 和 Provider 内交付静态注册、不可变 ResolvedTarget、显式 Provider / Model 映射、操作能力与默认路由校验。默认路由在启动阶段校验；额外模型须明确登记。
- 第一版 `extra_body` 白名单为空；Gateway 与 Provider 校验扩展参数，SSE 在响应开始前完成参数及路由检查。RAG 和内容生成对非法 Prompt 扩展参数明确拒绝。
- Chat、Embedding、Streaming 的 ModelCallLog 使用实际发送的上游模型标识，并记录内部模型及可用的供应商报告标识。路由失败不创建虚假的调用日志；独立审计事务和既有日志失败语义继续继承 WS-02 合同。
- 定向修复 PostgreSQL 故障注入和跨 Provider 隐式登记，并保留 SSE 成功日志失败时的内容与资源清理语义。

## 验证和证据等级

本地最终联合回归 **129 passed、16 skipped、26 条 HTTP 422 常量弃用警告**；跳过项未计入通过数量。执行于 `backend`，使用本机已有依赖缓存、测试用配置及替身，未进行真实外部模型调用。执行会话中的最终命令为：

```powershell
$env:PYTHONDONTWRITEBYTECODE='1'
$env:PYTEST_DISABLE_PLUGIN_AUTOLOAD='1'
$env:JWT_SECRET_KEY='ws03-test-only-signing-key-0123456789'
$env:DATABASE_URL='postgresql+asyncpg://unused:unused@127.0.0.1:1/unused'
$env:LLM_API_KEY=''
.\.venv\Scripts\python.exe -c "import sys,pytest,os; from pathlib import Path; cache=Path(os.environ['LOCALAPPDATA'])/'uv/cache/archive-v0'; sys.path.extend(str(p) for p in sorted(cache.iterdir())); sys.exit(pytest.main(sys.argv[1:]))" -p anyio -p no:cacheprovider tests/test_ws03_parameter_boundary.py tests/test_llm_gateway.py tests/test_provider_stream_cleanup.py tests/test_sse_lifecycle.py tests/test_model_transaction_unit.py tests/test_ws02_route_security.py tests/test_auth_service.py tests/test_rbac_dependencies.py tests/test_sse_postgres.py tests/test_ws02_04_postgres.py -q -rs
```

WS03-PG-VERIFY-01 的隔离 PostgreSQL 专项 **7 passed in 5.27s**。Run 为 `ws01st503967dd939ae2d4b4efc61f`，Case 为 `ws03verifyf01`，Database / Owner / Runtime OID 为 `16421 / 16419 / 16420`。测试在受限 Runtime 身份下执行，模型为替身，数据库为真实隔离 PostgreSQL：

| 指定测试 | 结果与验证边界 |
| --- | --- |
| `test_original_model_error_survives_real_log_error` | PASS；模型替身已调用，日志 INSERT 发生真实 SQLSTATE `22001`，原模型异常对象保留 |
| `test_independent_log_commit_and_failure` | PASS；日志独立提交，业务回滚不撤销日志，日志失败后业务可提交 |
| `test_prompt_foreign_key_visibility` | PASS；未提交引用被拒绝，Prompt 提交后独立日志可引用并读回外键 |
| `test_sse_pool_lifecycle[success]` | PASS；正常完成，资源关闭，连接 checkout / checkin 平衡 |
| `test_sse_pool_lifecycle[disconnect]` | PASS；断连后关闭，checkout / checkin `2 / 2`，最终占用 `0` |
| `test_sse_pool_lifecycle[log_failure]` | PASS；日志 INSERT 返回 `22001`，已输出内容和 `[DONE]` 保留，checkout / checkin `3 / 3`，最终占用 `0` |
| `test_content_and_agent_gateways_keep_business_transaction` | PASS；内容生成及 Agent Gateway 的独立日志和业务事务回滚边界经隔离数据库验证 |

测试由 Case 绑定的受限 Runtime 经 `ws020504_runtime_preflight.py --program /opt/ws02/program.py` 启动 pytest，Runtime Preflight 返回 `RUNTIME_PREFLIGHT_VERIFIED`。原始测试输出保留在执行会话；模型和 HTTP 替身不能作为真实外部 Provider 证据。[测试实现](../../../backend/tests/test_ws02_04_postgres.py) · [SSE 测试](../../../backend/tests/test_sse_postgres.py)

Case 正式 Cleanup 返回 **CLEANUP_COMPLETED**。独立按名称及 OID 核验的数据库 / 角色 / 活动连接数为 **0 / 0 / 0**，Case 凭据目录不存在。WS03-PG-RUN-PROVISION-01 的 Run 在收尾核验时为 **RUN_READY**、PostgreSQL `healthy`；保留该 Run、容器、网络和数据卷，不执行 Run 级清理。容器 `b033e26b81c685f53786d722f4ae2e94683a5c02c9343f021b040f9aaae99e38`，网络 `680395b88af6a225e16369a8d27e80015b218bfcd17f05a623d3b942a8ee1bd3`，卷 `ws01st503967dd939ae2d4b4efc61f_test_postgres_data`。上述是收尾时状态，不替代后续操作前重新核验。

迁移首次尝试退出码为 `3`，stderr 未保留，确切原因未获原始错误证据。随后只读确认 `app` Schema 已存在且属专属 Owner，去掉重复建 Schema 步骤后以专属 Owner 角色执行既有迁移至 `e13_create_auth_account` 成功；该证据缺口保留。

## 遗留风险与后续门槛

- 历史 Prompt 中非空 `extra_body` 的实际配置尚未全面盘点；现有合同会拒绝非空扩展。
- 历史客户端显式模型及跨 Provider 映射尚未全面盘点；未登记或缺少默认映射时明确拒绝。
- `Settings.model_dump()` 等显式序列化可能包含 API Key；真实接入前须处理并验证，不能仅依靠 `repr=False`。
- 真实外部 Provider、真实网络断连及真实供应商成本尚未验证。此前历史 smoke test 记录不替代本次 WS-03 的正式验收。
- WS03-REAL-01 尚未启动；真实调用需专项授权、秘密注入、脱敏输入和预算边界。生产启用还须闭合适用的 WS-07 指标合同及 WS-08 生产容量等跨组门槛。

上述事项不阻止负责人对 WS03-IMPL-01 的本次验收，亦不改变 WS-03 整体尚在进行中的状态。
