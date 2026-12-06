#Requires -Version 7.0
param([Parameter(Mandatory)][ValidatePattern('^ws01st[0-9a-f]{24}$')][string] $RunId)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$root = Join-Path (Resolve-Path (Join-Path $PSScriptRoot '../..')).Path '.ws01-secrets'
if (!(Test-Path -LiteralPath $root -PathType Container)) { throw 'Protected secret root is missing.' }
$rootItem = Get-Item -LiteralPath $root -Force
if ($rootItem.Attributes -band [IO.FileAttributes]::ReparsePoint) { throw 'Secret root cannot be a reparse point.' }
$acl = Get-Acl -LiteralPath $root
if (!$acl.AreAccessRulesProtected) { throw 'Secret root must not inherit access.' }
$allowed = @([Security.Principal.WindowsIdentity]::GetCurrent().User.Value, 'S-1-5-18')
foreach ($rule in $acl.GetAccessRules($true, $true, [Security.Principal.SecurityIdentifier])) {
    if ($rule.AccessControlType -eq 'Allow' -and $rule.IdentityReference.Value -notin $allowed) { throw 'Unexpected secret root access.' }
}
$target = Join-Path $root $RunId
if (Test-Path -LiteralPath $target) { throw 'Run directory already exists; refusing to overwrite.' }
$dir = Join-Path $target 'redis'
$null = New-Item -ItemType Directory -Path $target
$identity = [Security.Principal.WindowsIdentity]::GetCurrent().User
$system = [Security.Principal.SecurityIdentifier]::new('S-1-5-18')
$runAcl = [Security.AccessControl.DirectorySecurity]::new()
$runAcl.SetOwner($identity)
$runAcl.SetAccessRuleProtection($true, $false)
$inheritance = [Security.AccessControl.InheritanceFlags]'ContainerInherit, ObjectInherit'
foreach ($sid in @($identity, $system)) {
    $rule = [Security.AccessControl.FileSystemAccessRule]::new($sid, 'FullControl', $inheritance, 'None', 'Allow')
    $runAcl.AddAccessRule($rule)
}
Set-Acl -LiteralPath $target -AclObject $runAcl
$null = New-Item -ItemType Directory -Path $dir
$dirItem = Get-Item -LiteralPath $dir -Force
if ($dirItem.Attributes -band [IO.FileAttributes]::ReparsePoint) { throw 'Secret directory cannot be a reparse point.' }
$dirAcl = Get-Acl -LiteralPath $dir
$dirRules = $dirAcl.GetAccessRules($true, $true, [Security.Principal.SecurityIdentifier])
foreach ($rule in $dirRules) {
    if ($rule.AccessControlType -eq 'Allow' -and $rule.IdentityReference.Value -notin $allowed) { throw 'Unexpected secret directory access.' }
}
foreach ($sid in $allowed) {
    if (!(@($dirRules | Where-Object { $_.AccessControlType -eq 'Allow' -and $_.IdentityReference.Value -eq $sid -and ($_.InheritanceFlags -band [Security.AccessControl.InheritanceFlags]::ObjectInherit) }).Count)) {
        throw 'Secret directory does not propagate required access.'
    }
}
function Write-NewSecret([string] $Name, [string] $Content) {
    $path = Join-Path $dir $Name
    $bytes = [Text.UTF8Encoding]::new($false).GetBytes($Content)
    $stream = [IO.File]::Open($path, [IO.FileMode]::CreateNew, [IO.FileAccess]::Write, [IO.FileShare]::None)
    try { $stream.Write($bytes, 0, $bytes.Length); $stream.Flush($true) } finally { $stream.Dispose() }
}
function New-RandomPassword { [Convert]::ToBase64String([Security.Cryptography.RandomNumberGenerator]::GetBytes(32)) }
function Get-PasswordHash([string] $Password) {
    $bytes = [Text.Encoding]::UTF8.GetBytes($Password)
    return [Convert]::ToHexString([Security.Cryptography.SHA256]::HashData($bytes)).ToLowerInvariant()
}
$healthPassword = New-RandomPassword
$runtimePassword = New-RandomPassword
$healthHash = Get-PasswordHash $healthPassword
$runtimeHash = Get-PasswordHash $runtimePassword
$caseAdminPassword = New-RandomPassword
$caseAdminHash = Get-PasswordHash $caseAdminPassword
$lines = @(
    'user default reset off',
    "user ws01-health reset on #$healthHash resetkeys resetchannels -@all +ping",
    "user ws01-runtime reset on #$runtimeHash resetkeys ~ws01:${RunId}:* resetchannels -@all +ping",
    "user ws01-case-admin reset on #$caseAdminHash resetkeys ~ws01:${RunId}:* resetchannels -@all +info|server +acl|getuser +acl|setuser +acl|deluser +client|kill +scan +del"
)
Write-NewSecret 'users.acl' (($lines -join "`n") + "`n")
Write-NewSecret 'health.password' $healthPassword
Write-NewSecret 'runtime.password' $runtimePassword
Write-NewSecret 'case-admin.password' $caseAdminPassword
Write-Output 'Generated separate test-only Redis credentials in the protected, Git-ignored run directory.'
