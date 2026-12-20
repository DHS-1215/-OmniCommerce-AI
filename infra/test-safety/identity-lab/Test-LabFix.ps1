# Runs only mocked lifecycle adapters and the DPAPI module under the current user.
param([Parameter(Mandatory)][string]$Assembly)
$ErrorActionPreference='Stop'
. (Join-Path $PSScriptRoot 'Lab-Lifecycle.ps1')

$count=0
function Check($Condition,[string]$Message) { if (!$Condition) { throw $Message } }
function Expect-Error([scriptblock]$Operation,[string]$Message) {
    try { & $Operation } catch {
        if ($_.Exception.Message -ne $Message) { throw }
        return
    }
    throw "Expected error: $Message"
}
function Set-LabStage($Stage) { $model.Stage=$Stage }
function Invoke-LabStage($Stage) {
    if ($model.InstallBefore -eq $Stage) { throw 'original-install' }
    switch ($Stage) {
        Root { [void]$model.Have.Add('Root') }
        Private { [void]$model.Have.Add('Private'); [void]$model.Have.Add('Journal') }
        Binary { [void]$model.Have.Add('Binary') }
        Probe { [void]$model.Have.Add('Probe') }
        SERVICE_CREATE_INTENT { [void]$model.Have.Add('Service') }
        Start { [void]$model.Have.Add('Evidence') }
    }
    if ($model.InstallAfter -eq $Stage) { throw 'original-install' }
}
function Assert-CleanupAllowed { if ($model.Unknown) { throw 'unknown-inventory' } }
function Remove-LabResource($Resource) {
    if (!$model.Have.Contains($Resource)) { return }
    if ($model.CleanupBefore -eq $Resource) { throw 'cleanup-before' }
    [void]$model.Have.Remove($Resource)
    $model.Deleted.Add($Resource)
    if ($model.CleanupAfter -eq $Resource) { throw 'cleanup-after' }
}
function New-Model {
    @{ Have=[Collections.Generic.HashSet[string]]::new(); Deleted=[Collections.Generic.List[string]]::new()
       Stage=''; InstallBefore=''; InstallAfter=''; CleanupBefore=''; CleanupAfter=''; Unknown=$false }
}
foreach ($stage in $LabStages) {
    foreach ($when in @('Before','After')) {
        $model=New-Model
        $model["Install$when"]=$stage
        Expect-Error { Invoke-LabInstallWithCompensation } 'original-install'
        Check ($model.Have.Count -eq 0 -and $model.Stage -ceq $stage) "Install $when $stage"
        $count++
    }
}
foreach ($resource in @('Service','Evidence','Backup','Marker','Probe','Binary','Private','Journal','Root')) {
    foreach ($when in @('Before','After')) {
        $model=New-Model
        Invoke-LabInstall
        [void]$model.Have.Add('Backup')
        [void]$model.Have.Add('Marker')
        $model["Cleanup$when"]=$resource
        Expect-Error { Invoke-LabCleanup } "cleanup-$($when.ToLowerInvariant())"
        $model["Cleanup$when"]=''
        Invoke-LabCleanup
        Check ($model.Have.Count -eq 0 -and $model.Deleted.Count -eq 9) "Cleanup $when $resource"
        $count++
    }
}
$model=New-Model
Invoke-LabInstall
$model.Unknown=$true
Expect-Error { Invoke-LabCleanup } 'unknown-inventory'
Check ($model.Deleted.Count -eq 0) 'Unknown artifact was touched'
$count++
$model=New-Model
$model.InstallAfter='Start'
$model.CleanupBefore='Service'
Expect-Error { Invoke-LabInstallWithCompensation } 'original-install'
Check ($model.Have.Contains('Service')) 'Failed compensation destroyed evidence'
$count++
"FAKE_LIFECYCLE_CHECKS=$count"

$dir=Join-Path ([IO.Path]::GetTempPath()) ('ws01-fix001-' + [Guid]::NewGuid().ToString('N'))
[void][IO.Directory]::CreateDirectory($dir)
$record=Join-Path $dir 'evidence.bin'
$backup=Join-Path $dir 'evidence.original'
try {
    $asm=[Reflection.Assembly]::Load([IO.File]::ReadAllBytes($Assembly))
    $method=$asm.GetType('IdentityLab',$true).GetMethod('TestKey',[Reflection.BindingFlags]'Static,NonPublic')
    $testKey=$method.CreateDelegate([Func[string,bool,string]])
    Check ($testKey.Invoke($record,$true) -ceq 'KEY_CREATED_VERIFIED') 'Initial DPAPI failed'
    Check ($testKey.Invoke($record,$false) -ceq 'ORIGINAL_KEY_RESTORED') 'Original key not verified'
    [IO.File]::Copy($record,$backup)
    $bad=[IO.File]::ReadAllBytes($backup)
    $bad[$bad.Length-1]=$bad[$bad.Length-1] -bxor 1
    [IO.File]::WriteAllBytes($record,$bad)
    $damagedHash=(Get-FileHash -LiteralPath $record).Hash
    $rejected=$false
    try { [void]$testKey.Invoke($record,$false) }
    catch { if ($_.Exception.GetBaseException() -isnot [Security.Cryptography.CryptographicException]) { throw }; $rejected=$true }
    Check $rejected 'Corrupt persisted evidence accepted'
    Check ((Get-FileHash -LiteralPath $record).Hash -ceq $damagedHash) 'Corrupted evidence was replaced'
    $nonceValue='1'*32
    $markerPath=Join-Path $dir ("dpapi-rejection."+$nonceValue)
    $observe=$asm.GetType('IdentityLab',$true).GetMethod('ObserveCorruption',[Reflection.BindingFlags]'Static,NonPublic')
    $observeCorruption=$observe.CreateDelegate([Action[string,string,string]])
    $observeCorruption.Invoke($record,$nonceValue,$damagedHash)
    Check (Test-LabDpapiRejection ([IO.File]::ReadAllText($markerPath)) $nonceValue $damagedHash) 'DPAPI module did not publish attributable marker'
    [IO.File]::Delete($markerPath)

    [IO.File]::Copy($backup,$record,$true)
    Check ((Get-FileHash -LiteralPath $record).Hash -ceq (Get-FileHash -LiteralPath $backup).Hash) 'Restore bytes mismatch'
    Check ($testKey.Invoke($record,$false) -ceq 'ORIGINAL_KEY_RESTORED') 'Restored key not verified'
    'DPAPI_CURRENT_USER_MODULE_CHECKS=7'
} finally {
    [IO.File]::Delete($record)
    [IO.File]::Delete($backup)
    [IO.Directory]::Delete($dir)
}
# Exercise production inventory/descriptor checks without evaluating the elevated entry point.
$tokens=$null
$errors=$null
$ast=[Management.Automation.Language.Parser]::ParseFile(
    (Join-Path $PSScriptRoot 'Invoke-ElevatedLab.ps1'),[ref]$tokens,[ref]$errors)
Check ($errors.Count -eq 0) 'Elevated parser errors'
function Import-LabFunction([string]$NameToLoad) {
    $definition=$ast.Find({ param($node)
        $node -is [Management.Automation.Language.FunctionDefinitionAst] -and $node.Name -eq $NameToLoad
    },$false)
    Check ($null -ne $definition) "Missing function $NameToLoad"
    $definition.Extent.Text
}
. ([scriptblock]::Create((Import-LabFunction 'Assert-LabInventory')))
$root='mock-root'
$binary='mock-binary'
$probe='mock-probe'
$private='mock-private'
$journal='mock-journal'
function Assert-PlainPath {}
function Assert-Acl {}
function Get-LabServiceHandle {}
function Test-Path { param($LiteralPath) $LiteralPath -eq $root }
function Read-LabState { return $null }
function Get-ChildItem { [pscustomobject]@{FullName='unknown-file'} }
Expect-Error { Assert-LabInventory } 'MANUAL_RECOVERY_REQUIRED: root has no journal.'
Remove-Item Function:Test-Path,Function:Get-ChildItem

# Native handle tests operate on ordinary NTFS files, with no SCM calls.
$dir=Join-Path ([IO.Path]::GetTempPath()) ('ws01-fix002-' + [Guid]::NewGuid().ToString('N'))
[void][IO.Directory]::CreateDirectory($dir)
$path=Join-Path $dir 'record'
$temp=Join-Path $dir 'record.pending'
$other=Join-Path $dir 'other'
try {
    [IO.File]::WriteAllText($path,'committed')
    [IO.File]::WriteAllText($temp,'partial')
    Check ([IO.File]::ReadAllText($path) -ceq 'committed') 'Partial staging changed destination'
    $staged=[LabNative]::Open($temp,0x80,$false)
    try { $id=[LabNative]::Identity($staged,$false) } finally { $staged.Dispose() }
    $previous=[LabNative]::Open($path,0x80,$false)
    try { $previousId=[LabNative]::Identity($previous,$false) } finally { $previous.Dispose() }
    [LabNative]::ResumeReplace($temp,$path,$previousId,(Get-FileHash -LiteralPath $path).Hash,
        $id,(Get-FileHash -LiteralPath $temp).Hash,4096,$null)
    $bound=[LabNative]::Open($path,0x10080,$false)
    try {
        Check ([LabNative]::Identity($bound,$false) -ceq $id) 'Rename changed staged identity'
        $renameBlocked=$false
        try { [IO.File]::Move($path,$other) } catch {
            $code=$_.Exception.GetBaseException().HResult -band 0xFFFF
            if ($code -notin @(5,32)) { throw }
            $renameBlocked=$true
        }
        Check $renameBlocked 'Open handle did not block replacement'
        $mismatch=$false
        try { [LabNative]::Delete($bound,$false,'wrong-id') } catch {
            if ($_.Exception.GetBaseException().Message -cne 'FILE_IDENTITY_CHANGED') { throw }
            $mismatch=$true
        }
        Check $mismatch 'Wrong file identity deletion did not fail closed'
        [LabNative]::Delete($bound,$false,$id)
    } finally { $bound.Dispose() }
    Check (!(Test-Path -LiteralPath $path)) 'Handle-based deletion did not remove expected object'
    [IO.File]::WriteAllText($path,'replacement')
    $new=[LabNative]::Open($path,0x10080,$false)
    try {
        $rejected=$false
        try { [LabNative]::Delete($new,$false,$id) } catch {
            if ($_.Exception.GetBaseException().Message -cne 'FILE_IDENTITY_CHANGED') { throw }
            $rejected=$true
        }
        Check $rejected 'Replacement was accepted'
    } finally { $new.Dispose() }
    Check ([IO.File]::ReadAllText($path) -ceq 'replacement') 'Replacement side effect'
    'NATIVE_NTFS_CHECKS=7'
} finally {
    foreach($candidate in @($path,$temp,$other)) { [IO.File]::Delete($candidate) }
    [IO.Directory]::Delete($dir)
}

$nonce='1'*32
$digest='A'*64
Check (Test-LabDpapiRejection "DPAPI_UNPROTECT_FAILED $nonce $digest" $nonce $digest) 'Attributed marker rejected'
foreach ($value in @('1053','1064','1067','TOKEN_ERROR',"DPAPI_UNPROTECT_FAILED $('2'*32) $digest",
                       "DPAPI_UNPROTECT_FAILED $nonce $('B'*64)")) {
    Check (!(Test-LabDpapiRejection $value $nonce $digest)) 'Unattributed failure incorrectly accepted'
}
'DPAPI_ATTRIBUTION_CHECKS=7'
# Probe a real NTFS junction without changing target content or requiring symlink privilege.
$testRoot=Join-Path ([IO.Path]::GetTempPath()) ('ws01-reparse-' + [Guid]::NewGuid().ToString('N'))
$target=Join-Path $testRoot 'target'
$link=Join-Path $testRoot 'junction'
[void][IO.Directory]::CreateDirectory($target)
try {
    New-Item -ItemType Junction -Path $link -Target $target | Out-Null
    $rejected=$false
    try { ([LabNative]::Open($link,0x80,$true)).Dispose() }
    catch { if ($_.Exception.GetBaseException().Message -cne 'UNSAFE_FILE_IDENTITY') { throw }; $rejected=$true }
    Check $rejected 'Reparse substitution accepted'
    Check ([IO.Directory]::Exists($target)) 'Junction target changed'
    'NATIVE_REPARSE_CHECKS=2'
} finally {
    if ([IO.Directory]::Exists($link)) { [IO.Directory]::Delete($link) }
    [IO.Directory]::Delete($target)
    [IO.Directory]::Delete($testRoot)
}

# Extract only the function under test. Neither its surrounding entry point nor native SCM is run.
. ([scriptblock]::Create((Import-LabFunction 'Assert-LabService')))
$held=[pscustomobject]@{ Current='original' }
$held | Add-Member ScriptMethod Descriptor { $this.Current }
$held | Add-Member ScriptMethod Verify {
    param($binary,$account,$complete,$descriptor,$instance)
    if ($this.Current -cne $descriptor) { throw 'descriptor changed' }
    if ($instance -cne ('a'*32)) { throw 'registration changed' }
}
function Get-LabServiceHandle { $held }
$script:state=[pscustomobject]@{ ServiceOriginal=''; ServiceExpected='target'; ServiceInstance=('a'*32) }
Expect-Error { Assert-LabService $false } 'MANUAL_RECOVERY_REQUIRED: SCM registration has no verified receipt.'
$script:state.ServiceOriginal='original'
Assert-LabService $false
$held.Current='target'
Assert-LabService $true
$held.Current='replacement'
$rejected=$false
try { Assert-LabService $true } catch {
    if ($_.Exception.GetBaseException().Message -ne 'descriptor changed') { throw }
    $rejected=$true
}
Check $rejected 'Replacement descriptor accepted'
'MOCK_SERVICE_RECEIPT_CHECKS=4'
# The production Recover routine is called with fake service / persistence and
# a real temporary original and backup. Stop/Start never reach SCM in this harness.
. ([scriptblock]::Create((Import-LabFunction 'Restore-LabEvidence')))
function Get-BytesHash([byte[]]$Bytes) {
    $sha=[Security.Cryptography.SHA256]::Create()
    try { [BitConverter]::ToString($sha.ComputeHash($Bytes)).Replace('-','') } finally { $sha.Dispose() }
}
$held | Add-Member ScriptMethod Stop { }
function Assert-LabService { }
function Assert-CompleteInstallation { }
function Get-LabId { 'fake-id' }
function Write-BoundEvidence($Bytes,$AllowedHashes) {
    [IO.File]::WriteAllBytes($record,$Bytes)
}
function Set-CorruptionStage([string]$Stage) {
    $script:state.Corruption=$Stage
    if ($script:cut -eq $Stage) { throw 'simulated-interruption' }
}
function Start-Lab {
    if ($script:cut -eq 'Start') { throw 'simulated-interruption' }
    Check ((Get-FileHash -LiteralPath $record).Hash -ceq $script:state.OriginalHash) 'Start got corrupted bytes'
}
$dir=Join-Path ([IO.Path]::GetTempPath()) ('ws01-recover-' + [Guid]::NewGuid().ToString('N'))
[void][IO.Directory]::CreateDirectory($dir)
$record=Join-Path $dir 'evidence.bin'
$backup=Join-Path $dir 'evidence.original'
try {
    $original=[Text.Encoding]::ASCII.GetBytes('original-backup')
    [IO.File]::WriteAllBytes($backup,$original)
    $count=0
    foreach($start in @('BACKUP_INTENT','BACKUP_COMMITTED','CORRUPTION_INTENT','CORRUPTION_APPLIED',
                        'DPAPI_REJECTION_OBSERVED','RESTORE_INTENT','RESTORE_COMMITTED')) {
        foreach($interruption in @('RESTORE_COMMITTED','Start','RECOVERY_VERIFIED')) {
            $initial=if ($start -eq 'RESTORE_COMMITTED') { $original } else { [byte[]]@(1,2,3) }
            [IO.File]::WriteAllBytes($record,$initial)
            $script:state=[pscustomobject]@{ Corruption=$start; Artifacts=[pscustomobject]@{'evidence.original'='fake-id'}
                OriginalHash=(Get-BytesHash $original) }
            $script:cut=$interruption
            Expect-Error { Restore-LabEvidence } 'simulated-interruption'
            $script:cut=''
            Restore-LabEvidence
            Restore-LabEvidence
            Check ($script:state.Corruption -ceq 'RECOVERY_VERIFIED') 'Recovery did not commit'
            Check ((Get-FileHash -LiteralPath $record).Hash -ceq $script:state.OriginalHash) 'Wrong restored bytes'
            $count++
        }
    }
    "MOCK_RECOVERY_RETRY_SCENARIOS=$count"
} finally {
    [IO.File]::Delete($record)
    [IO.File]::Delete($backup)
    [IO.Directory]::Delete($dir)
}
