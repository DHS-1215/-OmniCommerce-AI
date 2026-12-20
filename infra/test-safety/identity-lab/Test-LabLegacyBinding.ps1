param(
    [Parameter(Mandatory)][string]$Assembly,
    [Parameter(Mandatory)][string]$LegacyAssembly
)
$ErrorActionPreference = 'Stop'
[void][Reflection.Assembly]::Load([IO.File]::ReadAllBytes($Assembly))
$entry = Join-Path $PSScriptRoot 'Invoke-ElevatedLab.ps1'
$tokens = $null
$errors = $null
$ast = [Management.Automation.Language.Parser]::ParseFile($entry,[ref]$tokens,[ref]$errors)
if ($errors) { throw ($errors | Out-String) }
foreach ($key in 'RECOVERY_EXECUTOR_HASH','LEGACY_INSTALLED_ARTIFACT_HASH','legacyServiceName','legacyRegistration',
    'legacyImage','legacyVolumeId','legacyFileId') {
    $assignment = $ast.Find({
        param($node)
        $node -is [Management.Automation.Language.AssignmentStatementAst] -and
            $node.Left.Extent.Text -ceq ('$'+$key)
    },$false)
    if (!$assignment) { throw "Missing binding: $key" }
    . ([scriptblock]::Create($assignment.Extent.Text))
}
foreach ($fn in 'Get-BytesHash','Get-ExecutorPayload','Test-LegacyRecoveryTarget','Assert-LegacyArtifactBinding',
    'Assert-LabInventory','Invoke-LabRecovery') {
    $node = $ast.Find({
        param($item)
        $item -is [Management.Automation.Language.FunctionDefinitionAst] -and $item.Name -ceq $fn
    },$false)
    . ([scriptblock]::Create($node.Extent.Text))
}
if ($legacyVolumeId -cne '145D0CFB' -or $legacyFileId -cne '001A0000000C6D6A') { throw 'FIX-008 production identity mismatch' }
$legacyVolumeId = ''
$legacyFileId = ''
function Assert-PlainPath {}
function Assert-Acl {}
function Get-LabServiceHandle { $script:serviceHandle }
function Assert-LabService { $script:verified++ }
function Read-LabState { $disk }
function Invoke-SC { 'DISPLAY_NAME : '+$legacyServiceName+'_'+$legacyRegistration }
function Complete-ArchivedCleanup { throw 'Unexpected archived cleanup path' }
function Recover-LabPublications { throw 'Unexpected publication repair path' }
function Invoke-LabCleanup { $script:cleanupCalls++ }
function Import-PreRecoverSource { {} }
function Import-LegacyCleanupSource { {} }
function Import-LegacyReadOnlyHelpers {}
function Assert-LegacyPreRecover {}
function Invoke-FixedLegacyCleanup { Assert-LabInventory; Invoke-LabCleanup }
function Get-LabId($Path,$Directory) {
    $h = [LabNative]::Open($Path,0x80,[bool]$Directory)
    try { [LabNative]::Identity($h,[bool]$Directory) } finally { $h.Dispose() }
}
function Must-Reject([scriptblock]$Work,[string]$Message) {
    try { & $Work } catch {
        if ($_.Exception.GetBaseException().Message -notlike "*$Message*") { throw }
        return
    }
    throw "Expected rejection: $Message"
}

$source = $Assembly
$payload = Get-ExecutorPayload
if ((Get-BytesHash $payload) -cne $RECOVERY_EXECUTOR_HASH) { throw 'Wrong executor bytes' }
if ((Get-FileHash -LiteralPath $LegacyAssembly).Hash -cne $LEGACY_INSTALLED_ARTIFACT_HASH) { throw 'Wrong historical fixture' }
'INDEPENDENT_EXECUTOR_AND_LEGACY_HASHES PASS'
$source = $LegacyAssembly
Must-Reject { Get-ExecutorPayload } 'Binary provenance check failed'
'LEGACY_CANNOT_LOAD_AS_EXECUTOR PASS'

$root = Join-Path $env:TEMP ('WS01LegacyBinding_'+[guid]::NewGuid().ToString('N'))
if (([IO.DriveInfo]::new([IO.Path]::GetPathRoot($root))).DriveFormat -ne 'NTFS') { throw 'NTFS required' }
[void][IO.Directory]::CreateDirectory($root)
$binary = Join-Path $root 'IdentityLab.exe'
$legacyImage = $binary
$journal = Join-Path $root 'phase.txt'
$private = Join-Path $root 'private'
$cleanupReceipt = $root+'.cleanup-receipt'
$name = $legacyServiceName
$Action = 'Recover'
$legacyRecovery = $true
$script:verified = 0
$script:cleanupCalls = 0
$script:serviceHandle = [pscustomobject]@{}
$script:serviceHandle | Add-Member ScriptMethod State { 1 }
[IO.File]::Copy($LegacyAssembly,$binary)
$id = Get-LabId $binary $false
$disk = [pscustomobject]@{
    Run=$legacyServiceName; ServiceInstance=$legacyRegistration; Stage='Configure'
    Artifacts=[pscustomobject]@{'IdentityLab.exe'=$id}
}
$extra = Join-Path $root 'unknown'
$pending = $binary+'.pending'
$original = $binary+'.original'
try {
    if (!(Test-LegacyRecoveryTarget)) { throw 'Legacy target not selected' }
    Must-Reject { Invoke-LabRecovery } 'LEGACY_ARTIFACT_BINDING_INCOMPLETE'
    Must-Reject { Assert-LabInventory } 'LEGACY_ARTIFACT_BINDING_INCOMPLETE'
    if ($script:verified -ne 0 -or $script:cleanupCalls -ne 0) { throw 'Incomplete binding reached service verification or cleanup' }
    'MISSING_VOLUME_AND_FILE_ID PASS'
    $legacyVolumeId,$legacyFileId = $id.Split(':')
    Invoke-LabRecovery
    if ($script:verified -eq 0 -or $script:cleanupCalls -ne 1) { throw 'Bound inventory did not reach mocked cleanup' }
    'RECORDED_LEGACY_NTFS_INVENTORY PASS'

    foreach ($key in 'Run','ServiceInstance','Stage') {
        $old = $disk.$key
        try {
            $disk.$key = 'unexpected'
            Must-Reject { Assert-LegacyArtifactBinding $disk $binary } 'LEGACY_ARTIFACT_TARGET_MISMATCH'
        } finally { $disk.$key = $old }
        "$key SAFE_REFUSAL"
    }
    $name = 'OtherService'
    Must-Reject { Assert-LegacyArtifactBinding $disk $binary } 'LEGACY_ARTIFACT_TARGET_MISMATCH'
    $name = $legacyServiceName
    Must-Reject { Assert-LegacyArtifactBinding $disk $extra } 'LEGACY_ARTIFACT_TARGET_MISMATCH'
    'SERVICE_AND_IMAGE_PATH SAFE_REFUSAL'

    foreach ($field in 'Volume','File') {
        $wrong = if ($field -eq 'Volume') { "00000000:${legacyFileId}" } else { "${legacyVolumeId}:0000000000000001" }
        $oldVolume,$oldFile = $legacyVolumeId,$legacyFileId
        try {
            $legacyVolumeId,$legacyFileId = $wrong.Split(':')
            $disk.Artifacts.'IdentityLab.exe' = $wrong
            Must-Reject { Assert-LegacyArtifactBinding $disk $binary } 'PUBLICATION_ID_OR_LENGTH_CHANGED'
        } finally {
            $legacyVolumeId,$legacyFileId = $oldVolume,$oldFile
            $disk.Artifacts.'IdentityLab.exe' = $id
        }
        "$field SAFE_REFUSAL"
    }
    [IO.File]::WriteAllText($binary,'changed bytes with the same File ID')
    Must-Reject { Assert-LegacyArtifactBinding $disk $binary } 'LEGACY_ARTIFACT_HASH_MISMATCH'
    [IO.File]::WriteAllBytes($binary,[IO.File]::ReadAllBytes($LegacyAssembly))
    'SAME_ID_WRONG_HASH SAFE_REFUSAL'
    [IO.File]::Move($binary,$original)
    Must-Reject { Assert-LabInventory } 'cannot find'
    [IO.File]::Copy($LegacyAssembly,$binary)
    Must-Reject { Assert-LegacyArtifactBinding $disk $binary } 'PUBLICATION_ID_OR_LENGTH_CHANGED'
    [IO.File]::Delete($binary)
    [IO.File]::Move($original,$binary)
    'MISSING_AND_REPLACED_EXE SAFE_REFUSAL'

    foreach ($path in $extra,$pending) {
        [IO.File]::WriteAllText($path,'unknown')
        try { Must-Reject { Assert-LabInventory } 'unknown' }
        finally { [IO.File]::Delete($path) }
    }
    'UNKNOWN_FILES_AND_STAGE SAFE_REFUSAL'
    $Action = 'Install'
    Must-Reject { Assert-LegacyArtifactBinding $disk $binary } 'LEGACY_ARTIFACT_TARGET_MISMATCH'
    $legacyRecovery = $false
    Must-Reject { Assert-LabInventory } 'Lab artifact hash mismatch'
    'NEW_INSTALL_DOES_NOT_ACCEPT_LEGACY_HASH PASS'
} finally {
    foreach ($path in $binary,$original,$pending,$extra) { [IO.File]::Delete($path) }
    [IO.Directory]::Delete($root)
}
