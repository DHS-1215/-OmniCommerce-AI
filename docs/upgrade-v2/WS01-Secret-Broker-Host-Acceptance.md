# WS01-02 Windows 宿主机验收

2026-12-05，`PARTIALLY_ACCEPTED`。当前证据来自普通权限 Windows 临时环境及只读基线检查。

## 真实证据与未决项

| 检查 | 结果 | 证据 |
| --- | --- | --- |
| Windows 与执行身份 | REAL_HOST_PASS | Windows 11 Pro x64，Build 26200。当前用户 SID 为 `S-1-5-21-132827112-4062629672-303359464-1001`，完整性为 Medium，Administrators 为 deny-only |
| 服务安装基线 | REAL_HOST_PASS | `sc.exe query OmniCommerceWS01SecretBroker` 返回 1060，目标 ProgramData 路径及其中间目录缺失。因此服务 SID、实际服务目录 Owner/DACL 和正式数据库位置尚无实例可核验 |
| 临时 Windows 进程及 Registry | REAL_HOST_PASS | 通过实际 Broker 服务循环和临时 Named Pipe 创建测试 Case，强制终止进程，再以同一身份启动独立进程，返回相同凭据 ID。重复初始化、密文损坏和字节相同但文件 ID 不同的 SQLite 文件替换均被拒绝 |
| 本机权限负例 | REAL_HOST_PASS | 真实 Windows 受限令牌的管道连接和 Registry 写入被拒绝。客户端核对管道 Owner，错误的 Owner 预期被拒绝。独立 Windows 登录 SID 仍为 UNKNOWN |
| 候选宿主入口 | REAL_HOST_PASS | 普通进程实际加载候选解释器和 pywin32，进入 `StartServiceCtrlDispatcher` 后得到预期的 Win32 1063。服务注册、SCM 调度及服务账户登录仍待验证 |
| Case 适配器故障注入 | SIMULATED_PASS | 回归使用测试 Broker 验证重复发放和撤销回执丢失。Windows 正式服务身份下的等价行为仍待验证 |
| 真实 SCM、虚拟账户、服务重启及整机重启 | UNKNOWN | 尚未安装正式服务，交互身份范围 DPAPI 证据无法确定服务账户下的 DPAPI 行为 |
| Windows 全套测试 | 239 通过，8 跳过，0 失败 | 共发现 247 项。新增 1 项 Windows 独立进程回归。8 项是原生 PostgreSQL SQL 测试，沿用既有 SQL 验收记录，本轮未重复执行 |

PostgreSQL 容器 `bee61455e845b9fdd8f8e9ec326fa35d4713c428671323cd13b4e0e10acd260c` 前后均为 `running`、`healthy`，启动时间 `2026-12-05T04:26:16.132946576Z`，重启次数 0，网络 ID `1ecff5c1393f66c06e06d7585ff9c8366bdb6691fd4daa9b649425a5a49bf031`。命名卷 `ws01ste487c4673abc380d9f3258c2_test_postgres_data`、数据挂载和只读 Bootstrap 文件挂载一致。Manifest 为 `RUN_READY`，SHA-256 为 `B95BC26C67C80DA52DF1DBF6EE2EF52CB475EED23281744DBAB1EFF3D881AAEC`。

回归命令使用仓库独立 Python。

```powershell
$env:PYTHONPATH = 'D:\omni-commerce-ai\infra\test-safety'
& 'D:\omni-commerce-ai\backend\.venv-ws01\Scripts\python.exe' -B -m unittest discover -s infra/test-safety -p 'test_*.py'
```

## 待批准的安装范围

只涉及本机服务 `OmniCommerceWS01SecretBroker`、虚拟账户 `NT SERVICE\OmniCommerceWS01SecretBroker`、服务代码 `C:\Program Files\OmniCommerceAI\WS01\Broker`、数据 `C:\ProgramData\OmniCommerceAI\WS01\SecretBroker`、管道 `\\.\pipe\OmniCommerceWS01SecretBroker.v1`、loopback `127.0.0.1:54947`。安装前重新检查服务与产品目录不存在、端口空闲、路径与祖先无重解析点、普通用户无权替换目标。发生冲突保留现场并停止。

候选包目录是 `C:\Users\2534\AppData\Local\Temp\WS01-Broker-Host-Approval-94c1ba83\payload`。同级 `payload.sha256` 记录 3,524 个文件的相对路径及内容 SHA-256，清单文件 SHA-256 为 `26FD2CBB7958C6742A08C7D864E223FB87A510BB37172D0066339FF80D343BFF`。候选解释器的普通权限导入检查记录为 Python 3.11.16、SQLite 3.53.1。

| 关键文件 | SHA-256 |
| --- | --- |
| `python.exe` | `F2BB6D49CDD2FB49D0CE63C2A0143DA37D9A4D52694803C2F92FD31DB7FCB88B` |
| `secret_broker_windows.py` | `78F9E28ED9BF970CD52AC5628966D14673BB66ACDFD54CEE49EEEEECD94C84D3` |
| `secret_broker.py` | `A67A08C708C33669AA615C2A7685F6744C0F524E49FF569ADB89CBC679185F8A` |
| `secret_broker_transport.py` | `3FDFCD7A69BFC570731ECE4EA2DA6EC366EA2F66E2BBD140461200092704EB84` |
| `broker-requirements.txt` | `C1A534D110DE6A70B3B662DF712643A8F424ACCE85A2DEBC852971ADAEC5D42C` |
| `test_secret_broker.py` | `9E4A89EBC74ED0F42F93654C1CE6312FB3BD2532792E8102D105759266787DBD` |

在批准后的管理员会话中先创建受保护的代码目录，用单次读取后的清单字节校验固定摘要，只复制登记的常规文件，拒绝重解析点、路径逃逸和任何多余文件。对**受保护目标**重新校验完整文件清单及哈希后才允许启动。暂存目录只作为输入，管理员会话从 `C:\Windows\System32` 操作，使用绝对系统命令路径，服务从受保护路径启动。代码目录及新建产品父目录由 Administrators 或 SYSTEM 控制，DACL 保护，只给 SYSTEM 和 Administrators 完全控制，为服务 SID 提供所需的读取、执行和遍历。私有数据目录通过当前 `state_acl()` 的精确策略验收，Owner 为服务 SID，保护 DACL 恰有一条服务 SID 的 `(OI)(CI) FullControl`；配置及新建数据文件均要求服务 SID Owner 及单一服务 SID 完全控制。创建配置后，完成 Owner 转移和权限收敛才可首次启动。提升身份不能兑现目标 Owner 或新建对象的 DACL 时停止。

SCM 命令以 Windows 命令提示符的引号规则写出。创建前完成代码目录发布，注册后核验 ImagePath、StartName、SID 类型及服务对象 DACL，再配置和核验私有目录。以下是待批准的指令与顺序。

```bat
C:\Windows\System32\sc.exe query OmniCommerceWS01SecretBroker
C:\Windows\System32\sc.exe create OmniCommerceWS01SecretBroker type= own start= demand binPath= "\"C:\Program Files\OmniCommerceAI\WS01\Broker\python.exe\" -E -s -B \"C:\Program Files\OmniCommerceAI\WS01\Broker\app\secret_broker_windows.py\"" obj= "NT SERVICE\OmniCommerceWS01SecretBroker"
C:\Windows\System32\sc.exe sidtype OmniCommerceWS01SecretBroker unrestricted
C:\Windows\System32\sc.exe qc OmniCommerceWS01SecretBroker
C:\Windows\System32\sc.exe qsidtype OmniCommerceWS01SecretBroker
C:\Windows\System32\sc.exe sdshow OmniCommerceWS01SecretBroker
```

私有 `broker.json` 仅含 `{"host":"127.0.0.1","port":54947,"server_name":"127.0.0.1","grants":{"ws01st88de801455df4859a7243b91":["S-1-5-21-132827112-4062629672-303359464-1001"]}}`。该 Run ID 只供宿主机合成验证，不注册为 Docker Run。首次启动前确认 `registry.sqlite3` 和 `registry.identity` 均不存在。

```bat
C:\Windows\System32\sc.exe start OmniCommerceWS01SecretBroker initialize
C:\Windows\System32\sc.exe queryex OmniCommerceWS01SecretBroker
C:\Windows\System32\sc.exe stop OmniCommerceWS01SecretBroker
C:\Windows\System32\sc.exe start OmniCommerceWS01SecretBroker
C:\Windows\System32\sc.exe queryex OmniCommerceWS01SecretBroker
```

等待明确的 `RUNNING`、`STOPPED` 和新 PID，再核验进程用户与服务 SID、代码及数据 ACL、管道 Owner 和实际拒绝、已登记 Case 的同一凭据 ID 和代次、审计及 SQLite 完整性。错误身份保护通过独立测试入口验证，避免改配已验收服务。破坏性密文、Registry 替换和恢复实验需先登记一个可恢复的隔离副本及准确的元数据。本服务出现首次初始化中途失败时保留原件和 SCM 错误，不重复传入 `initialize`。

另一次授权只处理服务自动启动配置及整机重启。后者会影响所有 Windows 进程及 Docker Desktop，必须安排维护窗口并保留 PostgreSQL 和宿主机重启前快照。禁止将整机重启纳入首次服务安装的授权。

```bat
C:\Windows\System32\sc.exe config OmniCommerceWS01SecretBroker start= auto
C:\Windows\System32\sc.exe qc OmniCommerceWS01SecretBroker
C:\Windows\System32\shutdown.exe /r /t 0
```

重启后复核服务 PID 和令牌、SQLite 持久身份、DPAPI 解封、授权管道连接及拒绝、既有测试 Case 的 ID 和证书代次。Docker Runtime 连通性和真实凭据交付为后续独立验收。

## 第二阶段预检与变更边界

2026-12-05。重新读取固定清单并逐文件重新计算 SHA-256，3,524 项全部匹配。检查候选目录与祖先的重解析点、文件类型、单硬链接以及文件清单的完备性。候选解释器再次成功导入 Windows 服务、Named Pipe、DPAPI、SQLite 和 TLS 依赖。SCM 查询仍为 1060，指定管道不存在，54947 未见 TCP 监听。两个产品目录尚不存在。读取了 `C:\Program Files` 与 `C:\ProgramData` 的 Owner 和 DACL。前者由 TrustedInstaller 拥有，后者由 SYSTEM 拥有。两处原有 ACL 均不在变更范围。

使用普通权限 Windows PowerShell 5.1 将发布命令应用到独立临时 NTFS 目录，3,524 个目标文件全部通过发布后的哈希验证。该实验仅执行发布段，管理员 Owner 转移及 SCM 操作仍未执行。自动审批拦截了临时副本的递归清理。测试副本保留在 `C:\Users\2534\AppData\Local\Temp\WS01-Broker-Publish-Test-c74cb287e59d4bfb850b04c6b391f447`。

`sc.exe showsid OmniCommerceWS01SecretBroker` 返回 SID `S-1-5-80-3176165715-686219541-860796021-2122724762-1222709336`，状态 Inactive。当前进程为未提升的 Provisioner SID `S-1-5-21-132827112-4062629672-303359464-1001`，虚拟账户名称尚不可解析。注册后须核对名称解析、SCM 账户、Service SID 类型与进程 Token。

| 状态 | 第二阶段实际结果 |
| --- | --- |
| REAL_HOST_PASS | 全量候选字节、依赖导入、部署冲突检查和 PostgreSQL 保护快照 |
| REAL_HOST_FAIL | 本次普通权限预检无失败 |
| SIMULATED_PASS | 沿用上一阶段的 Case 测试 Broker 结果 |
| UNKNOWN | 实际服务账户及最终 ACL、正式 DPAPI 和 SQLite、实际管道拒绝、本机 TLS、SCM 正常和异常恢复、整机重启 |

正式 ACL 核验使用以下目标描述符。用服务 SID 全值替换 `<SID>`。代码与数据父目录新建对象的 Owner 为 Administrators 或 SYSTEM，服务 SID 仅能读取和遍历。配置及数据目录最终只授权服务 SID。正常写入的 Registry、身份记录和 SQLite 辅助文件由服务自行创建并核验。

| 对象 | 目标 DACL |
| --- | --- |
| 新建代码项目目录及其专用子目录 | `D:P(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)(A;OICI;0x1200a9;;;<SID>)` |
| 新建数据项目父目录 | `D:P(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)(A;OICI;0x1200a9;;;<SID>)` |
| `SecretBroker` 数据根目录 | `O:<SID>D:P(A;OICI;FA;;;<SID>)` |
| `broker.json` | `O:<SID>D:P(A;;FA;;;<SID>)` |
| 固定 Named Pipe | `O:<SID>D:P(A;;GA;;;<SID>)(A;;0x12019b;;;S-1-5-21-132827112-4062629672-303359464-1001)`，拒绝远程客户端 |

批准后的安装会话固定使用系统 Windows PowerShell 5.1，从 `C:\Windows\System32` 执行。部署前再做一次服务、目录、端口和清单预检。目录用 `[IO.Directory]::CreateDirectory(path, DirectorySecurity)` 原子设置受保护 DACL，发布文件用 `FileMode.CreateNew`。下列命令定义 ACL 操作及归属转移，所有路径均为本轮固定目标。

```powershell
$svcSid = 'S-1-5-80-3176165715-686219541-860796021-2122724762-1222709336'
$code = 'C:\Program Files\OmniCommerceAI\WS01\Broker'
$private = 'C:\ProgramData\OmniCommerceAI\WS01\SecretBroker'
$cfg = Join-Path $private 'broker.json'
$directoryDacl = "D:P(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)(A;OICI;0x1200a9;;;${svcSid})"
function New-BrokerDirectory([string]$path, [string]$sddl) {
    if (Test-Path -LiteralPath $path) { throw "Target already exists: $path" }
    $security = New-Object System.Security.AccessControl.DirectorySecurity
    $security.SetSecurityDescriptorSddlForm($sddl)
    [void][IO.Directory]::CreateDirectory($path, $security)
}

foreach ($path in @('C:\Program Files\OmniCommerceAI','C:\Program Files\OmniCommerceAI\WS01',$code,
                    'C:\ProgramData\OmniCommerceAI','C:\ProgramData\OmniCommerceAI\WS01')) {
    New-BrokerDirectory $path "O:BA$directoryDacl"
}

# 复核代码目录 ACL 后，按下文发布并复核全部目标字节，随后执行前面的 SCM 注册命令。
# 仅在 SCM 核验通过后，配置私有目录。管理员 ACE 仅用于尚未启动的安装阶段。
New-BrokerDirectory $private "O:BAD:P(A;OICI;FA;;;BA)(A;OICI;FA;;;${svcSid})"
$configuration = '{"host":"127.0.0.1","port":54947,"server_name":"127.0.0.1","grants":{"ws01st88de801455df4859a7243b91":["S-1-5-21-132827112-4062629672-303359464-1001"]}}'
$stream = [IO.File]::Open($cfg, [IO.FileMode]::CreateNew, [IO.FileAccess]::Write, [IO.FileShare]::None)
try {
    $bytes = [Text.Encoding]::UTF8.GetBytes($configuration)
    $stream.Write($bytes, 0, $bytes.Length)
    $stream.Flush($true)
} finally { $stream.Dispose() }
foreach ($path in @($cfg, $private)) {
    & 'C:\Windows\System32\icacls.exe' $path /setowner "*$svcSid"
    if ($LASTEXITCODE -ne 0) { throw "Owner transfer failed: $path" }
}
$fileAccess = New-Object System.Security.AccessControl.FileSecurity
$fileAccess.SetSecurityDescriptorSddlForm("D:P(A;;FA;;;${svcSid})", 'Access')
[IO.File]::SetAccessControl($cfg, $fileAccess)
$directoryAccess = New-Object System.Security.AccessControl.DirectorySecurity
$directoryAccess.SetSecurityDescriptorSddlForm("D:P(A;OICI;FA;;;${svcSid})", 'Access')
[IO.Directory]::SetAccessControl($private, $directoryAccess)
```

发布命令在上述目录创建及 ACL 复核之后、SCM 注册之前执行。运行前用 `-NoProfile -NonInteractive`，固定 `PATH=C:\Windows\System32;C:\Windows` 和 `PSModulePath=C:\Windows\System32\WindowsPowerShell\v1.0\Modules`，使用 Windows PowerShell 自带模块。暂存路径内的内容仅作为数据读取。

```powershell
$inputRoot = 'C:\Users\2534\AppData\Local\Temp\WS01-Broker-Host-Approval-94c1ba83'
$approvalHash = '26FD2CBB7958C6742A08C7D864E223FB87A510BB37172D0066339FF80D343BFF'
$hasher = [Security.Cryptography.SHA256]::Create()
function ContentHash([byte[]]$bytes) {
    [BitConverter]::ToString($hasher.ComputeHash($bytes)).Replace('-', '')
}
function Assert-BrokerPath([string]$path) {
    while ($path) {
        if ([IO.File]::GetAttributes($path) -band [IO.FileAttributes]::ReparsePoint) {
            throw "Reparse point rejected: $path"
        }
        $path = [IO.Path]::GetDirectoryName($path)
    }
}
$manifestPath = Join-Path $inputRoot 'payload.sha256'
Assert-BrokerPath $manifestPath
$manifestBytes = [IO.File]::ReadAllBytes($manifestPath)
if ((ContentHash $manifestBytes) -cne $approvalHash) { throw 'Unapproved package manifest' }
$entries = @{}
foreach ($line in ([Text.Encoding]::UTF8.GetString($manifestBytes) -split '\r?\n')) {
    if ($line -eq '') { continue }
    if ($line -cnotmatch '^([0-9A-F]{64})  ([A-Za-z0-9_.+() -]+(?:/[A-Za-z0-9_.+() -]+)*)$') {
        throw 'Invalid manifest line'
    }
    $hash = $Matches[1]
    $relative = $Matches[2]
    if (($relative.Split('/') | Where-Object { $_ -in @('.','..') -or $_.EndsWith('.') -or $_.Trim() -cne $_ }) -or
        $entries.ContainsKey($relative)) { throw 'Invalid manifest path' }
    $entries[$relative] = $hash
}
if ($entries.Count -ne 3524) { throw 'Unexpected manifest inventory' }
Assert-BrokerPath $code
if ([IO.Directory]::GetFileSystemEntries($code).Length -ne 0) { throw 'Code directory is not empty' }
foreach ($relative in $entries.Keys) {
    $file = $relative.Replace('/', '\')
    $source = Join-Path (Join-Path $inputRoot 'payload') $file
    $target = Join-Path $code $file
    Assert-BrokerPath $source
    $bytes = [IO.File]::ReadAllBytes($source)
    if ((ContentHash $bytes) -cne $entries[$relative]) { throw "Source hash mismatch: $relative" }
    $parent = [IO.Path]::GetDirectoryName($target)
    [void][IO.Directory]::CreateDirectory($parent)
    Assert-BrokerPath $parent
    $stream = [IO.File]::Open($target, [IO.FileMode]::CreateNew, [IO.FileAccess]::Write, [IO.FileShare]::None)
    try {
        $stream.Write($bytes, 0, $bytes.Length)
        $stream.Flush($true)
    } finally { $stream.Dispose() }
    if ((ContentHash ([IO.File]::ReadAllBytes($target))) -cne $entries[$relative]) {
        throw "Destination hash mismatch: $relative"
    }
}
if ([IO.Directory]::GetFiles($code, '*', [IO.SearchOption]::AllDirectories).Length -ne $entries.Count) {
    throw 'Unexpected destination inventory'
}
```

命令失败立即停止后续步骤。若服务已注册而未启动，保持 `demand`、保留目录与只读 SCM 诊断。若已启动且验收失败，先确认准确的 ImagePath、账户、PID，再在获批范围内停止该服务。保留 Registry、身份密文、非秘密审计和错误码。恢复前按已登记的目录及文件 ID、安装包摘要和 SCM 身份复核现场。仅在确认无初始化产物时讨论重试首次初始化；状态不明时先提交恢复方案。删除服务、改换账户、替换或重新绑定 Registry 及操作其他服务均需要单独授权。

服务异常退出验证只允许针对本次登记的 Broker 服务 PID，核对进程令牌、映像路径与 SCM PID 后执行，保留之前已写入的测试数据。服务恢复后对照测试凭据 ID、证书代次和撤销墓碑，记录管道及 mTLS 正负例。不对正式数据根执行破坏性文件替换。

## 首次正式安装结果

2026-12-05 18:14（UTC+8），`REAL_HOST_FAIL`。UAC 启动的 Windows PowerShell 5.1 进程以 40 退出。其 UTF-16LE 脚本 SHA-256 为 `2286D622A79115BF3AC50E89054F7F6AB58A48DBF92B0A336BB0FD765B6E78BC`，批准的候选包清单 SHA-256 未变。

提权包装器将原生 SCM 执行函数命名为 `Sc`。Windows PowerShell 5.1 优先解析内置别名 `sc`，该别名指向 `Set-Content`。原计划的查询在工作目录写了一个 6 字节文件。代码发布段走到服务注册阶段后失败。退出后的独立 `C:\Windows\System32\sc.exe queryex OmniCommerceWS01SecretBroker` 返回 1060。管道未出现，TCP 54947 未见监听。

| 首次尝试后的对象 | 只读证据 |
| --- | --- |
| `C:\Windows\System32\query OmniCommerceWS01SecretBroker` | 2026-12-05 18:14:23.878（UTC+8）创建，SHA-256 `15DDE4716A5D8AFD36247AD535F2251E29112BF75D9CDF898A0443D1D5F608B8` 与 `1060` 加 CRLF 完全匹配。原样保留 |
| `C:\Program Files\OmniCommerceAI`、`C:\ProgramData\OmniCommerceAI` | 18:14:23 创建。普通权限读取 ACL 被拒绝，内部子目录、正式目标文件哈希与 Registry 是否存在需受控只读复核 |
| 服务、Named Pipe、TLS | SCM 1060，未见对应管道或端口监听。服务令牌、DPAPI、SQLite、mTLS、撤销、服务重启及备份恢复均为 UNKNOWN |
| 现有 PostgreSQL Run | 前后保持 `RUN_READY`、`healthy`，容器及网络身份、启停数据、卷、挂载和 Manifest SHA-256 一致 |

普通权限回归在 Windows PowerShell 5.1 中确认别名优先级。修正后的包装器使用无冲突的 `Invoke-WS01ScExe`，以 `ProcessStartInfo` 直接调用固定系统路径，成功获得预期的 SCM 只读查询退出码 1060。候选包及 Broker 源码均未改动。安装前置条件现已改变，首次安装命令不能直接重放。

下一次操作需单独批准。先只读取证核对两个产品目录的 Owner、完整 DACL、NTFS 身份及逐文件摘要，确认无未知对象和无已初始化 Registry，再提交绑定已发布现场的恢复或续装命令。涉及移除 System32 意外文件时，另行批准，并在删除前核对固定绝对路径、身份、SHA-256 及链接数。Windows 整机重启授权保留至服务级验收完成后。

## FIX-012 续装审批

FIX-011 确认正式代码 3,524 个文件与固定清单一致，安装代码树的身份与 ACL 证据摘要为 `E2FBA1816FE53AE7333529F357A2523DE26F3BCB92DD22D83168FA4F43B6C567`。数据父目录 `C:\ProgramData\OmniCommerceAI\WS01` 的 File ID 为 `002500000003FBCC`，目录为空。代码树根 File ID 为 `001D00000003F86A`，卷序列号均为 `145D0CFB`。普通权限复核得到 SCM 1060，服务 SID 状态 Inactive，指定管道和端口空闲。现有 PostgreSQL Run 的容器身份、健康、启动时间、重启计数和资源挂载与基线一致。临时目录中的公开候选重新核对了全部 3,524 项并重现 FIX-011 候选身份摘要。

| 审批对象 | SHA-256 |
| --- | --- |
| `C:\Users\2534\AppData\Local\Temp\WS01-FIX012-Resume-fcb1d932\Launch-FIX012.ps1` | `D7B98E57FDAF9B4A9C24E9735D783C9B66E727AADCAF1BD525DB7F478BAA5FE8` |
| `C:\Users\2534\AppData\Local\Temp\WS01-FIX012-Resume-fcb1d932\Install-FIX012.ps1` | `FFC88BB0472CE80CF326EC69A8C285B0B2CE08308C9CADEE95E20950EB216492` |

**下列命令须等项目负责人明确批准后执行。** 普通权限读取一次启动器字节，校验并从同一批字节生成 ScriptBlock。启动器固定安装脚本摘要，由 Windows PowerShell 5.1 的提升进程再次核对实际执行字节。普通权限通过 `-ValidateOnly` 和错误摘要拒绝测试。

```powershell
$file = 'C:\Users\2534\AppData\Local\Temp\WS01-FIX012-Resume-fcb1d932\Launch-FIX012.ps1'
$bytes = [IO.File]::ReadAllBytes($file)
$sha = [Security.Cryptography.SHA256]::Create()
try { $hash = [BitConverter]::ToString($sha.ComputeHash($bytes)).Replace('-', '') }
finally { $sha.Dispose() }
if ($hash -cne 'D7B98E57FDAF9B4A9C24E9735D783C9B66E727AADCAF1BD525DB7F478BAA5FE8') { throw 'FIX-012 launcher hash mismatch' }
& ([scriptblock]::Create([Text.UTF8Encoding]::new($false,$true).GetString($bytes)))
```

提升阶段先核对 FIX-011 的五个目录身份、安装树内的逐文件身份与 SHA-256、Owner、DACL、候选清单、意外文件和空数据父目录。任何差异都在首次服务写操作前拒绝。然后以 demand 注册 `OmniCommerceWS01SecretBroker`，账户为 `NT SERVICE\OmniCommerceWS01SecretBroker`，配置 unrestricted Service SID，读取实际 SCM 配置和 DACL。封存代码目录与 ACL 保持现状。仅新建 `C:\ProgramData\OmniCommerceAI\WS01\SecretBroker` 和该目录的 `broker.json`，数据根最终保护 DACL 为仅服务 SID 的 `(OI)(CI) FullControl`，Owner 为服务 SID。最后以 `initialize` 首次启动，通过 SCM PID 查询实际进程 User SID 与映像路径。

预期 SCM 状态为 1060、STOPPED、RUNNING。错误时输出失败阶段并保留现场。启动器不删除服务、覆盖代码、触碰 System32 意外文件或自动重试初始化。首启保持 `demand`。正常停启、异常退出验证、mTLS 和撤销验证属于服务级后续操作，须在首次运行证据核对后执行。正式目录复验、注册和首次启动仍为 UNKNOWN。本次未触发 UAC。

获批后，两份原始脚本哈希重新核对一致。原启动器在调用 `Start-Process -Verb RunAs` 前，因 `GZipStream` 构造函数参数的重载歧义退出，普通权限 Windows PowerShell 5.1 同样复现。未出现 UAC，未执行安装脚本。SCM 复核仍为 1060。

保留旧候选，新待审批启动器为 `C:\Users\2534\AppData\Local\Temp\WS01-FIX012-Resume-fcb1d932\Launch-FIX012-GzipFix.ps1`，SHA-256 为 `080D6138E7086CCCAF60D12DFD0A286EC6B07CB4296A2E490F549EDA24E66E09`。仅把压缩及解压参数改为显式枚举。无 UAC 往返测试已验证 Windows PowerShell 5.1 能恢复并核对原始安装脚本字节，测试以打印摘要替代执行安装。安装脚本及操作范围未变。原审批命令绑定旧启动器，新启动器须重新批准后执行。

### FIX-012 获批续装结果

2026-12-05 19:36:51（UTC+8），执行一次获批 GZip 修正版。两个脚本 SHA-256 与批准值一致。提升进程 PID 20816，退出码 0。提升前置检查复核了既有正式目录和 3,524 个文件，随后 SCM 创建服务，首次初始化并启动。正式发布文件未覆盖。

`REAL_HOST_PASS`。独立普通权限 SCM 查询确认 `RUNNING`、PID 18300、`DEMAND_START`、`WIN32_OWN_PROCESS`、SID 类型 `UNRESTRICTED`，账户为 `NT SERVICE\OmniCommerceWS01SecretBroker`，映像指向受保护发布目录。安装器通过实际进程核对 User SID `S-1-5-80-3176165715-686219541-860796021-2122724762-1222709336`。指定 Named Pipe 可见，唯一 TCP 54947 监听为 `127.0.0.1:54947`，属于同一 PID。首次就绪条件已通过服务进程的 Registry ACL、SQLite 文件身份与 DPAPI 解封门禁。独立普通权限读取私有目录 ACL 被拒绝，两份 Registry 文件的 File ID 查询均返回 Win32 5。意外文件 SHA-256 与 FIX-011 一致。

`UNKNOWN`。普通权限无法独立读取服务进程 User SID、Registry 文件的实际 NTFS ID 或完整 SDDL。Named Pipe 授权及拒绝、TLS/mTLS 握手、撤销和跨进程恢复未在本阶段执行。无服务级模拟结果计入本次验收，未观察到本次续装失败。服务保持运行，等待下一阶段授权。

## FIX-013 正式接口验收

使用既有获批的宿主机验收 Run `ws01st88de801455df4859a7243b91`，会话前缀 `fix013-5b1ca4be6d21`，通过正式 Named Pipe 和本机 mTLS 测试。该 Run 与 PostgreSQL 容器的 Run 不同。测试过程中只在内存中处理秘密。

| 结果 | 检查 |
| --- | --- |
| REAL_HOST_PASS | 授权 Provisioner 可连接。真实 Windows 受限令牌打开管道返回 Win32 5。未授予的 Run、错误 Case 凭据 ID 均被正式接口拒绝 |
| REAL_HOST_PASS | 无客户端证书和不受信证书被 TLS 拒绝。A/B 证书通过 mTLS 并各取本 Case 不同的密码。双向跨 Case 调用被客户端适配器拒绝，直接伪造请求中的 Case 也被 Broker 拒绝 |
| REAL_HOST_PASS | 重复 reserve 返回同一凭据 ID，A/B ID 各异。两份 SCRAM verifier 与各自的 mTLS 密码在内存中匹配。轮换增加代次，旧证书即刻失去取密权限，新证书仍取得原密码 |
| REAL_HOST_PASS | A/B 撤销和重复撤销均返回同一墓碑，已撤销证书无法取密。独立客户端进程重连后不能重新 reserve 这两个 Case |
| REAL_HOST_PASS | 正式服务进程在发放时读取并解密 Registry 中的长期材料，FIX-012 首启已通过 DPAPI 解封门禁 |
| REAL_HOST_PASS | 单独的 `expiry` Case 在证书有效期内取密成功，等待 Broker 签发的证书在 19:52:21（UTC+8）自然到期后，真实 TLS 连接以 SSL 错误拒绝。随后通过正式接口撤销该 Case |
| SIMULATED_PASS | Windows 定向自动化回归 11/11 通过，使用临时 Registry 和测试 Broker，不计入正式服务验证数量 |
| UNKNOWN | 真实 Docker 容器身份和 TLS 客户端的绑定。宿主测试只验证签发回执绑定 Run、Case 和测试容器标识，以及服务按证书指纹选择 Case。实际 Docker 进程的身份和证书安装由后续 Docker Runtime 集成核验 |
| UNKNOWN | 服务停止、重启和异常恢复，以及该过程中 Registry File ID、ACL、DPAPI、证书代次和墓碑保持性。当前令牌申请 SERVICE_START 或 SERVICE_STOP 的查询句柄均获 Win32 5 |

后续授权范围仅限该 Broker。事前保存服务 PID、映像和账户 SID、Registry 的卷序列号和 File ID、非秘密凭据代次以及撤销记录，然后按固定服务名正常停止并启动。异常恢复仅在重新确认 SCM PID、映像和 User SID 后终止该 Broker 进程，再通过 SCM 启动，均不传 `initialize`。如普通令牌无法获取必要权限，须单独批准 UAC。

正式接口脚本的 21 项断言全部通过，失败 0 项。A、B 和 expiry 的最终撤销检查全部通过。测试前后 Broker 均为 RUNNING，PID 18300，虚拟账户和 SID 类型一致。指定管道可见，唯一 TCP 54947 监听为 `127.0.0.1:54947`，属于该 PID。普通权限读取 `registry.sqlite3` 和 `registry.identity` 的 NTFS File ID 仍返回 Win32 5。PostgreSQL Run `ws01ste487c4673abc380d9f3258c2` 的状态、健康、容器 ID、启动时间、零重启、网络、卷、挂载及 Manifest SHA-256 前后均一致。

WS01-02 收尾前重新核对运行中服务、指定管道、loopback 监听、Registry 身份查询权限和既有 PostgreSQL Run。正式恢复试验及 Docker 端到端操作统一列入[集中审批](WS01-PostgreSQL-Case-Acceptance.md#集中授权范围)。

最终审批准备新增固定服务恢复探针。已用真实普通权限进程句柄验证映像、User SID 和启动时间读取，用模拟 SCM 验证 PID 或启动时间变化时不会调用终止，以及终止操作只使用已经核验的同一进程句柄。独立 SQLite fixture 的 Backup API 测试验证了已提交 WAL、证书代次和撤销墓碑。生产 Registry 副本的同机 DPAPI 恢复、正式服务启停及异常退出仍未执行。当前 Broker 保持 RUNNING，PID 18300，仅监听 loopback。Windows 整机重启本轮为 DEFERRED。

最终执行口径调整。正式 Registry 隔离备份恢复与 Windows 重启均为 `DEFERRED`，移交 WS-08。正常服务停启及受控异常退出后的正式 Registry 身份、SQLite、DPAPI、代次和撤销墓碑保持性继续作为本轮强制项。现场复核为 `RUNNING`、PID 18300、`DEMAND_START`、SID 类型 `UNRESTRICTED`、指定 Named Pipe 和唯一 `127.0.0.1:54947` 监听。当前只做普通权限复核，等待集中授权。

负责人提供的 Broker 收尾报告完成于 2026-12-05 21:49:33（UTC+8），SHA-256 为 `9D321C5DA736FD2DB561F795BA36A979DC95A92976121F3A733319049249D324`。记录确认正常重启持久化、异常恢复持久化和跨重启撤销墓碑均 PASS，进程序列为 18300、32724、15140、37416。现场独立查询确认最终 PID 37416 为 RUNNING，唯一 TCP 54947 监听仍为 loopback。本轮未重复服务控制或变更 grants。SCM 自动恢复策略仍延期，非阻断。详见[最终联合验收执行结果](WS01-PostgreSQL-Case-Acceptance.md#最终-docker-联合验收执行结果)。

Docker 网络门禁复验通过。正式 Broker 始终监听 `127.0.0.1:54947`，PID 37416。Runtime 经独占的定点 TCP 转发路径通过真实 mTLS、错误服务端 SAN 拒绝和撤销后拒绝，测试使用已有宿主机验收 Run 专用 Case 并完成撤销。未改变服务、主机防火墙、ACL 或 grants。证据见 [Docker 网络门禁](WS01-PostgreSQL-Case-Acceptance.md#runtime-到-broker-的网络门禁复验)。

新 Docker Run 的固定脚本经单次 UAC 后在 `PRECHECK` 返回 Win32 5，未进入配置发布。Broker 状态、PID、端口和管道保持不变，未停启服务。失败 API 未知，详见 [新 Run 精确授权审批](WS01-PostgreSQL-Case-Acceptance.md#新-run-精确授权审批)。
