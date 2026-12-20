param([switch]$ValidateOnly)

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$service = 'OmniCommerceWS01SecretBroker'
$actor = 'S-1-5-21-132827112-4062629672-303359464-1001'
$broker = 'S-1-5-80-3176165715-686219541-860796021-2122724762-1222709336'
$product = 'C:\Program Files\OmniCommerceAI\WS01\Broker'
$interpreter = "$product\python.exe"
$target = "$product\app\secret_broker_windows.py"
$backup = "$target.ws0102-stable.bak"
$stage = "$target.ws0102-grant.stage"
$rollback = "$target.ws0102-rollback.stage"
$source = 'D:\omni-commerce-ai\infra\test-safety\secret_broker_windows.py'
$oldHash = '78F9E28ED9BF970CD52AC5628966D14673BB66ACDFD54CEE49EEEEECD94C84D3'
$newHash = '7742CDFE3258C6554E54635CC63431E266CEE2C54383E05E8F3D65ACF0E6A33A'
$pythonHash = 'F2BB6D49CDD2FB49D0CE63C2A0143DA37D9A4D52694803C2F92FD31DB7FCB88B'
$scExe = 'C:\Windows\System32\sc.exe'

function Get-BytesHash([byte[]]$Bytes) {
    $algorithm = [Security.Cryptography.SHA256]::Create()
    try { [BitConverter]::ToString($algorithm.ComputeHash($Bytes)).Replace('-', '') }
    finally { $algorithm.Dispose() }
}

function Assert-PinnedHash([string]$Path, [string]$Expected) {
    if ((Get-BytesHash ([IO.File]::ReadAllBytes($Path))) -cne $Expected) {
        throw 'ARTIFACT_HASH_MISMATCH'
    }
}

function Invoke-WS01ScExe([string]$Action) {
    & $scExe $Action $service
    if ($LASTEXITCODE -ne 0) { throw "SCM_${Action}_WIN32_$LASTEXITCODE" }
}

function Assert-TrustedPath([string]$Path) {
    $item = Get-Item -LiteralPath $Path -Force
    if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) { throw 'ARTIFACT_REPARSE_POINT' }
    $acl = Get-Acl -LiteralPath $Path
    $sidType = [Security.Principal.SecurityIdentifier]
    if ($acl.GetOwner($sidType).Value -notin @('S-1-5-18', 'S-1-5-32-544')) {
        throw 'ARTIFACT_OWNER_MISMATCH'
    }
    foreach ($rule in $acl.GetAccessRules($true, $true, $sidType)) {
        if ($rule.AccessControlType -ne 'Allow' -or
            $rule.IdentityReference.Value -notin @('S-1-5-18', 'S-1-5-32-544', $broker) -or
            ($rule.IdentityReference.Value -eq $broker -and ($rule.FileSystemRights.value__ -band 0x500D0156))) {
            throw 'ARTIFACT_DACL_MISMATCH'
        }
    }
}

function New-VerifiedArtifact([string]$Path, [byte[]]$Bytes, [string]$Expected, $Acl) {
    $file = [IO.FileStream]::new($Path, [IO.FileMode]::CreateNew, [IO.FileAccess]::Write,
        [IO.FileShare]::None, 4096, [IO.FileOptions]::WriteThrough)
    try { $file.Write($Bytes, 0, $Bytes.Length); $file.Flush($true) }
    finally { $file.Dispose() }
    if ((Get-Acl -LiteralPath $Path).Sddl -cne $Acl.Sddl) {
        $stagedAcl = [Security.AccessControl.FileSecurity]::new()
        $sections = [Security.AccessControl.AccessControlSections]'Owner, Group, Access'
        $stagedAcl.SetSecurityDescriptorSddlForm($Acl.Sddl, $sections)
        [IO.File]::SetAccessControl($Path, $stagedAcl)
    }
    Assert-TrustedPath $Path
    Assert-PinnedHash $Path $Expected
    if ((Get-Acl -LiteralPath $Path).Sddl -cne $Acl.Sddl) { throw 'ARTIFACT_ACL_CHANGED' }
}

function Get-FixedService {
    $observed = Get-CimInstance -ClassName Win32_Service -Filter "Name='$service'"
    $expected = '"{0}" -E -s -B "{1}"' -f $interpreter, $target
    if ($null -eq $observed -or $observed.PathName -cne $expected -or
        $observed.StartName -ine "NT SERVICE\$service" -or $observed.StartMode -ne 'Manual') {
        throw 'SERVICE_CONFIG_MISMATCH'
    }
    return $observed
}

function Wait-FixedService([string]$State) {
    $watch = [Diagnostics.Stopwatch]::StartNew()
    do {
        $observed = Get-FixedService
        if ($observed.State -eq $State) { return $observed }
        Start-Sleep -Milliseconds 250
    } while ($watch.Elapsed.TotalSeconds -lt 20)
    throw "SCM_STATE_TIMEOUT_${State}_LAST_$($observed.State)_WIN32_$($observed.ExitCode)"
}

function Assert-RunningIdentity($Observed) {
    $process = Get-CimInstance -ClassName Win32_Process -Filter "ProcessId=$($Observed.ProcessId)"
    if ($null -eq $process -or $process.ExecutablePath -ine $interpreter) { throw 'PROCESS_IMAGE_MISMATCH' }
    $owner = Invoke-CimMethod -InputObject $process -MethodName GetOwnerSid
    if ($owner.ReturnValue -ne 0 -or $owner.Sid -ne $broker) { throw 'PROCESS_SID_MISMATCH' }
    $tcp = @(Get-NetTCPConnection -State Listen -OwningProcess $Observed.ProcessId -LocalPort 54947)
    if ($tcp.Count -ne 1 -or $tcp[0].LocalAddress -ne '127.0.0.1') { throw 'BROKER_LISTENER_MISMATCH' }
}

$bytes = [IO.File]::ReadAllBytes($source)
if ((Get-BytesHash $bytes) -cne $newHash) { throw 'CANDIDATE_HASH_MISMATCH' }
if ($ValidateOnly) { [Console]::WriteLine('CANDIDATE_HASH_OK'); return }

if ($PSVersionTable.PSVersion.Major -ne 5 -or $PSVersionTable.PSVersion.Minor -ne 1) {
    throw 'WINDOWS_POWERSHELL_51_REQUIRED'
}
$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
if ($identity.User.Value -ne $actor -or !([Security.Principal.WindowsPrincipal]::new($identity)).IsInRole(
        [Security.Principal.WindowsBuiltInRole]::Administrator)) { throw 'APPROVED_ELEVATED_IDENTITY_REQUIRED' }

$moduleRoot = 'C:\Windows\System32\WindowsPowerShell\v1.0\Modules'
Import-Module "$moduleRoot\Microsoft.PowerShell.Utility\Microsoft.PowerShell.Utility.psd1"
Import-Module "$moduleRoot\Microsoft.PowerShell.Management\Microsoft.PowerShell.Management.psd1"
Import-Module "$moduleRoot\Microsoft.PowerShell.Security\Microsoft.PowerShell.Security.psd1"
Import-Module "$moduleRoot\CimCmdlets\CimCmdlets.psd1"
Import-Module "$moduleRoot\NetTCPIP\NetTCPIP.psd1"

foreach ($path in @('C:\Program Files\OmniCommerceAI', 'C:\Program Files\OmniCommerceAI\WS01',
                    $product, "$product\app", $target, $interpreter)) { Assert-TrustedPath $path }
$before = Get-FixedService
if ($before.State -ne 'Running' -or $before.ProcessId -ne 32368) { throw 'SERVICE_BASELINE_CHANGED' }
Assert-RunningIdentity $before
Assert-PinnedHash $interpreter $pythonHash
$old = [IO.File]::ReadAllBytes($target)
if ((Get-BytesHash $old) -cne $oldHash) { throw 'STABLE_HASH_MISMATCH' }
foreach ($path in @($backup, $stage, $rollback)) {
    if (Test-Path -LiteralPath $path) { throw 'DEPLOYMENT_PATH_OCCUPIED' }
}
$acl = Get-Acl -LiteralPath $target
New-VerifiedArtifact $backup $old $oldHash $acl
New-VerifiedArtifact $stage $bytes $newHash $acl
New-VerifiedArtifact $rollback $old $oldHash $acl
Write-Output 'BACKUP_AND_STAGING_VERIFIED'

try {
    if ((Get-FixedService).ProcessId -ne $before.ProcessId) { throw 'SERVICE_BASELINE_CHANGED' }
    Assert-PinnedHash $target $oldHash
    Invoke-WS01ScExe 'stop'
    $null = Wait-FixedService 'Stopped'
    [IO.File]::Replace($stage, $target, [NullString]::Value)
    Assert-PinnedHash $target $newHash
    if ((Get-Acl -LiteralPath $target).Sddl -cne $acl.Sddl) { throw 'ARTIFACT_ACL_CHANGED' }
    Invoke-WS01ScExe 'start'
    $after = Wait-FixedService 'Running'
    if ($after.ProcessId -eq $before.ProcessId) { throw 'SERVICE_PID_NOT_CHANGED' }
    Assert-RunningIdentity $after
    Write-Output "BROKER_DEPLOYED PID=$($after.ProcessId) SHA256=$newHash"
} catch {
    $failure = $_
    try {
        $current = Get-FixedService
        if ($current.State -eq 'Stopped') {
            Assert-TrustedPath $target
            $liveHash = Get-BytesHash ([IO.File]::ReadAllBytes($target))
            if ($liveHash -eq $newHash) {
                Assert-PinnedHash $rollback $oldHash
                [IO.File]::Replace($rollback, $target, [NullString]::Value)
            }
            Assert-PinnedHash $target $oldHash
            if ((Get-Acl -LiteralPath $target).Sddl -cne $acl.Sddl) { throw 'ROLLBACK_ACL_CHANGED' }
            Invoke-WS01ScExe 'start'
            Assert-RunningIdentity (Wait-FixedService 'Running')
            Write-Output 'STABLE_PROGRAM_RESTORED'
        } else {
            Write-Output 'PRESERVED_SERVICE_STATE_FOR_REVIEW'
        }
    } catch { Write-Output "ROLLBACK_FAILED: $($_.Exception.Message)" }
    throw $failure
}
