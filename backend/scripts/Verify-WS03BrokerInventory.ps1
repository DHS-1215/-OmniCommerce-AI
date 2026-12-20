# Read-only inventory. Never execute or import files from the package.
[CmdletBinding()]
param()
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$service = Get-CimInstance Win32_Service -Filter "Name='OmniCommerceWS01SecretBroker'"
$code = 'C:\Program Files\OmniCommerceAI\WS01\Broker'
$data = 'C:\ProgramData\OmniCommerceAI\WS01\SecretBroker'
$image = '"' + $code + '\python.exe" -E -s -B "' + $code + '\app\secret_broker_windows.py"'
if ($service.State -ne 'Stopped' -or $service.ProcessId -ne 0 -or $service.StartMode -ne 'Manual' -or
    $service.StartName -ne 'NT SERVICE\OmniCommerceWS01SecretBroker' -or $service.PathName -cne $image) {
    throw 'Unexpected service configuration'
}
function Assert-LocalItem([string]$Path) {
    while ($Path) {
        if ([IO.File]::GetAttributes($Path) -band [IO.FileAttributes]::ReparsePoint) { throw 'Reparse point' }
        $Path = [IO.Path]::GetDirectoryName($Path)
    }
}
function Read-ApprovedFile([string]$Path, [string]$Digest) {
    Assert-LocalItem $Path
    $bytes = [IO.File]::ReadAllBytes($Path)
    $sha = [Security.Cryptography.SHA256]::Create()
    try { $actual = [BitConverter]::ToString($sha.ComputeHash($bytes)).Replace('-', '') }
    finally { $sha.Dispose() }
    if ($actual -cne $Digest) { throw 'Unapproved artifact' }
    return ,$bytes
}
$base = 'C:\Users\2534\AppData\Local\Temp'
$manifest = Read-ApprovedFile "$base\WS01-Broker-Host-Approval-94c1ba83\payload.sha256" '26FD2CBB7958C6742A08C7D864E223FB87A510BB37172D0066339FF80D343BFF'
$null = Read-ApprovedFile "$base\WS01-FIX012-Resume-fcb1d932\Launch-FIX012-GzipFix.ps1" '080D6138E7086CCCAF60D12DFD0A286EC6B07CB4296A2E490F549EDA24E66E09'
$null = Read-ApprovedFile "$base\WS01-FIX012-Resume-fcb1d932\Install-FIX012.ps1" 'FFC88BB0472CE80CF326EC69A8C285B0B2CE08308C9CADEE95E20950EB216492'
$entries = @{}
foreach ($line in ([Text.Encoding]::UTF8.GetString($manifest) -split '\r?\n')) {
    if (!$line) { continue }
    if ($line -cnotmatch '^([0-9A-F]{64})  ([A-Za-z0-9_.+() -]+(?:/[A-Za-z0-9_.+() -]+)*)$') { throw 'Manifest syntax' }
    $key = $Matches[2]
    if ($entries.ContainsKey($key) -or ($key.Split('/') | Where-Object { $_.EndsWith('.') -or $_.Trim() -cne $_ })) { throw 'Manifest path' }
    $entries[$key] = $Matches[1]
}
if ($entries.Count -ne 3524) { throw 'Manifest count' }
function Test-CodeTree([string]$Directory) {
    Assert-LocalItem $Directory
    foreach ($item in Get-ChildItem -LiteralPath $Directory -Force) {
        if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) { throw 'Link in tree' }
        if ($item.PSIsContainer) { Test-CodeTree $item.FullName; continue }
        $name = $item.FullName.Substring($code.Length + 1).Replace('\','/')
        if (!$entries.ContainsKey($name)) { throw 'Unexpected installed file' }
        if ((Get-FileHash -LiteralPath $item.FullName -Algorithm SHA256).Hash -cne $entries[$name]) { throw 'Installed content drift' }
        $entries.Remove($name)
    }
}
Test-CodeTree $code
if ($entries.Count) { throw 'Missing installed file' }
'INVENTORY_MATCH_3524'
[Diagnostics.FileVersionInfo]::GetVersionInfo("$code\python.exe").ProductVersion
foreach ($item in @($code,$data,"$data\registry.sqlite3","$data\registry.identity","$data\broker.json")) {
    Assert-LocalItem $item
    Get-Acl -LiteralPath $item | Select-Object Path,Owner,Sddl
}
if ((Get-Service -Name OmniCommerceWS01SecretBroker).Status -ne 'Stopped') { throw 'Service state changed' }
'ACL_REVIEW_REQUIRED'
