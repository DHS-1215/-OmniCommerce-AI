param([Parameter(Mandatory)][ValidateSet('Install','Restart','Cleanup','CorruptionTest','Recover','RecoverGeneral','PreRecover')][string]$Action)
$ErrorActionPreference = 'Stop'
$name = 'WS01IdentityLab_9db427a1'
$root = 'C:\ProgramData\WS01IdentityLab_9db427a1'
$source = 'C:\Users\2534\AppData\Local\Temp\WS01IdentityLab_9db427a1_fix006\IdentityLab.exe'
$RECOVERY_EXECUTOR_HASH = '75FA3F2168F546E44D972E51B6D16739CCF66D35EEEE7EF00B75C2428163F4ED'
$LEGACY_INSTALLED_ARTIFACT_HASH = '63B613E3FBB505F7FB1FC401A5D436F042763E674F2501956E405B131AD53787'
$legacyServiceName = 'WS01IdentityLab_9db427a1'
$legacyRegistration = '0dd5bc676f314d46a806ae040ec7aa2a'
$legacyImage = 'C:\ProgramData\WS01IdentityLab_9db427a1\IdentityLab.exe'
# FIX-008 read-only acquisition for this registration.
$legacyVolumeId = '145D0CFB'
$legacyFileId = '001A0000000C6D6A'
$legacyRootFileId = '002D0000000C6262'
$legacyPrivateFileId = '00460000000C65A7'
$legacyRecovery = $false
$binary = Join-Path $root 'IdentityLab.exe'
$private = Join-Path $root 'private'
$record = Join-Path $private 'evidence.bin'
$backup = Join-Path $private 'evidence.original'
$probe = Join-Path $root 'acl-probe.txt'
$journal = Join-Path $root 'phase.txt'
$cleanupReceipt = $root + '.cleanup-receipt'
$script:state = $null
$script:rootHandle = $null
$parentHandle = $null
$script:privateHandle = $null
$script:serviceHandle = $null
$account = 'NT SERVICE\' + $name
$caller = 'S-1-5-21-132827112-4062629672-303359464-1001'
$sc = 'C:\Windows\System32\sc.exe'
$admin = [Security.Principal.SecurityIdentifier]::new('S-1-5-32-544')
$system = [Security.Principal.SecurityIdentifier]::new('S-1-5-18')
$serviceSddl = "D:P(A;;GA;;;SY)(A;;GA;;;BA)(A;;CCLC;;;$caller)"
$probeBytes = [Text.Encoding]::ASCII.GetBytes('identity-lab-acl-probe-v1')
$core = Join-Path 'D:\omni-commerce-ai\infra\test-safety\identity-lab' 'Lab-Lifecycle.ps1'
$coreBytes = [IO.File]::ReadAllBytes($core)

function Get-BytesHash([byte[]]$Bytes) {
    $sha = [Security.Cryptography.SHA256]::Create()
    try { [BitConverter]::ToString($sha.ComputeHash($Bytes)).Replace('-','') } finally { $sha.Dispose() }
}
if ((Get-BytesHash $coreBytes) -ne '097D131C3FD744FE61999C5D15CCF137405E5E491B37DD2DEC3A94400A458E55') { throw 'Lifecycle source hash mismatch.' }
. ([scriptblock]::Create([Text.Encoding]::UTF8.GetString($coreBytes).TrimStart([char]0xFEFF)))

function Import-PreRecoverSource {
    $path = Join-Path (Split-Path -Parent $core) 'Lab-PreRecover.ps1'
    $bytes = [IO.File]::ReadAllBytes($path)
    if ((Get-BytesHash $bytes) -cne '53EF324A3E93DC1FB55D13B64E353D2926E6622E0C975BAED81E2177D505E871') {
        throw 'PreRecover source hash mismatch.'
    }
    [scriptblock]::Create([Text.Encoding]::UTF8.GetString($bytes).TrimStart([char]0xFEFF))
}

function Invoke-SC([string[]]$Parts) {
    $output = & $sc @Parts
    $code = $LASTEXITCODE
    if ($code -ne 0) { throw "SCM $( $Parts[0] ) exit=$code $( $output -join ' ' )" }
    $output
}
function Assert-PlainPath([string]$Path, [bool]$Directory) {
    $item = Get-Item -LiteralPath $Path -Force
    if ($item.PSIsContainer -ne $Directory -or ($item.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
        throw "Unexpected path type: $Path"
    }
}
function Get-Descriptor([bool]$Directory,[string]$ServiceRights) {
    $acl = if ($Directory) { [Security.AccessControl.DirectorySecurity]::new() } else { [Security.AccessControl.FileSecurity]::new() }
    $acl.SetAccessRuleProtection($true,$false)
    $acl.SetOwner($admin)
    $inherit = if ($Directory) { 'ContainerInherit,ObjectInherit' } else { 'None' }
    foreach ($sid in @($admin,$system)) {
        $acl.AddAccessRule([Security.AccessControl.FileSystemAccessRule]::new($sid,'FullControl',$inherit,'None','Allow'))
    }
    if ($ServiceRights) {
        $acl.AddAccessRule([Security.AccessControl.FileSystemAccessRule]::new($serviceSid,$ServiceRights,$inherit,'None','Allow'))
    }
    $acl
}
function Get-AceFingerprint($Acl) {
    @($Acl.GetAccessRules($true,$true,[Security.Principal.SecurityIdentifier]) | ForEach-Object {
        '{0}:{1}:{2}:{3}:{4}' -f $_.IdentityReference.Value,[int]$_.AccessControlType,[int]$_.FileSystemRights,[int]$_.InheritanceFlags,[int]$_.PropagationFlags
    } | Sort-Object) -join '|'
}
function Assert-Acl([string]$Path,[bool]$Directory,[string]$Rights) {
    Assert-PlainPath $Path $Directory
    $actual = Get-Acl -LiteralPath $Path
    $expectedAcl = Get-Descriptor $Directory $Rights
    if ($actual.GetOwner($admin.GetType()) -ne $admin -or !$actual.AreAccessRulesProtected -or
        (Get-AceFingerprint $actual) -ne (Get-AceFingerprint $expectedAcl)) { throw "Lab ACL mismatch: $Path" }
}
function New-LabDirectory([string]$Path,[string]$Rights) {
    if (Test-Path -LiteralPath $Path) { throw 'Directory already exists.' }
    [void][IO.Directory]::CreateDirectory($Path,(Get-Descriptor $true $Rights))
    Assert-Acl $Path $true $Rights
}
function Write-NewBytes([string]$Path,[byte[]]$Bytes,[string]$Rights) {
    $file = [IO.FileStream]::new($Path,[IO.FileMode]::CreateNew,
        [Security.AccessControl.FileSystemRights]::WriteData,[IO.FileShare]::None,
        4096,[IO.FileOptions]::WriteThrough,(Get-Descriptor $false $Rights))
    try { [LabNative]::WriteStaged($file,$Bytes,$null) } finally { $file.Dispose() }
    Assert-Acl $Path $false $Rights
    if ((Get-FileHash -LiteralPath $Path).Hash -cne (Get-BytesHash $Bytes)) { throw 'Staged file integrity mismatch.' }
}
function Get-LabId([string]$Path,[bool]$Directory) {
    $handle = [LabNative]::Open($Path,0x80,$Directory)
    try { [LabNative]::Identity($handle,$Directory) } finally { $handle.Dispose() }
}
function Read-LabJson([string]$Path,[string]$Identity) {
    $handle=[LabNative]::Open($Path,2147483648,$false)
    try {
        if ([LabNative]::Identity($handle,$false) -cne $Identity) { throw 'JSON identity changed.' }
        $stream=[IO.FileStream]::new($handle,[IO.FileAccess]::Read)
        try {
            if ($stream.Length -gt 65536) { throw 'JSON too large.' }
            $reader=[IO.StreamReader]::new($stream,[Text.UTF8Encoding]::new($false,$true))
            try { $reader.ReadToEnd() | ConvertFrom-Json } finally { $reader.Dispose() }
        } finally { $stream.Dispose() }
    } finally { $handle.Dispose() }
}
function Assert-JournalData($Data,[string]$Identity) {
    if ($Data.Schema -ne 2 -or $Data.Run -cne $name -or !$Data.Artifacts -or
        $Data.JournalId -cne $Identity -or $Data.Root -cne (Get-LabId $root $true) -or
        $Data.Stage -notin ($LabStages + @('SERVICE_REGISTERED_UNVERIFIED','SERVICE_DACL_VERIFIED','RECOVERY_REQUIRED'))) {
        throw 'MANUAL_RECOVERY_REQUIRED: unknown or legacy journal.'
    }
}
function New-PublicationReceipt([string]$Purpose,[string]$Target,[string]$Stage,[byte[]]$Bytes,[string]$Rights) {
    $previousId=''
    $previousHash=''
    if (Test-Path -LiteralPath $Target) {
        if ($Purpose -eq 'Journal') { Assert-Acl $Target $false '' } else { Assert-EvidenceAcl $Target }
        $previousId=Get-LabId $Target $false
        $previousHash=[LabNative]::FileHash($Target,$previousId,65536)
    }
    Write-NewBytes $Stage ([byte[]]@()) $Rights
    [pscustomobject]@{
        Version=1; Run=$name; Purpose=$Purpose; Root=(Get-LabId $root $true)
        Target=$Target; Stage=$Stage; PreviousId=$previousId; PreviousHash=$previousHash
        NextId=(Get-LabId $Stage $false); NextHash=(Get-BytesHash $Bytes)
    }
}
function Write-PublicationStage($Receipt,[byte[]]$Bytes) {
    $handle=[LabNative]::Open($Receipt.Stage,1073741824,$false)
    try {
        if ([LabNative]::Identity($handle,$false) -cne $Receipt.NextId) { throw 'Publication staging identity changed.' }
        $stream=[IO.FileStream]::new($handle,[IO.FileAccess]::Write)
        try {
            if ($stream.Length -ne 0) { throw 'Publication stage is not empty.' }
            [LabNative]::WriteStaged($stream,$Bytes,$null)
        } finally { $stream.Dispose() }
    } finally { $handle.Dispose() }
}
function Assert-PublicationReceipt($Receipt,[string]$Purpose,[string]$Target,[string]$Stage) {
    if ($Receipt.Version -ne 1 -or $Receipt.Run -cne $name -or $Receipt.Purpose -cne $Purpose -or
        $Receipt.Root -cne (Get-LabId $root $true) -or $Receipt.Target -cne $Target -or
        $Receipt.Stage -cne $Stage -or $Receipt.NextId -cnotmatch '^[0-9A-F]{8}:[0-9A-F]{16}$' -or
        $Receipt.NextHash -cnotmatch '^[0-9A-F]{64}$' -or
        ([bool]$Receipt.PreviousId -ne [bool]$Receipt.PreviousHash) -or
        ($Receipt.PreviousId -and ($Receipt.PreviousId -cnotmatch '^[0-9A-F]{8}:[0-9A-F]{16}$' -or
            $Receipt.PreviousHash -cnotmatch '^[0-9A-F]{64}$')) -or
        $Receipt.PreviousId -ceq $Receipt.NextId) {
        throw 'MANUAL_RECOVERY_REQUIRED: publication receipt does not match.'
    }
}
function Resume-JournalPublication {
    $stage=$journal+'.pending'
    $ticket=$journal+'.publication'
    if (Test-Path -LiteralPath ($ticket+'.draft')) { throw 'MANUAL_RECOVERY_REQUIRED: uncommitted publication receipt.' }
    if (!(Test-Path -LiteralPath $ticket)) {
        if (Test-Path -LiteralPath $stage) { throw 'MANUAL_RECOVERY_REQUIRED: unregistered journal stage.' }
        return
    }
    Assert-Acl $ticket $false ''
    $ticketId=Get-LabId $ticket $false
    try {
        $receipt=Read-LabJson $ticket $ticketId
        Assert-PublicationReceipt $receipt 'Journal' $journal $stage
        $candidate=if (Test-Path -LiteralPath $stage) { $stage } else { $journal }
        Assert-Acl $candidate $false ''
        Assert-JournalData (Read-LabJson $candidate $receipt.NextId) $receipt.NextId
        if (Test-Path -LiteralPath $journal) { Assert-Acl $journal $false '' }
        [LabNative]::ResumeReplace($stage,$journal,$receipt.PreviousId,$receipt.PreviousHash,
            $receipt.NextId,$receipt.NextHash,65536,$null)
        Remove-LabFile $ticket $ticketId $false
    } catch { throw "MANUAL_RECOVERY_REQUIRED: journal publication failed verification. $($_.Exception.GetBaseException().Message)" }
}
function Save-LabState {
    $ticket=$journal+'.publication'
    if ((Test-Path -LiteralPath $ticket) -or (Test-Path -LiteralPath ($ticket+'.draft'))) {
        throw 'MANUAL_RECOVERY_REQUIRED: recover journal before saving.'
    }
    if (Test-Path -LiteralPath $journal) {
        Assert-Acl $journal $false ''
        $currentId=Get-LabId $journal $false
        Assert-JournalData (Read-LabJson $journal $currentId) $currentId
        if ($script:state.JournalId -cne $currentId) { throw 'Journal state has changed.' }
    }
    $receipt=New-PublicationReceipt 'Journal' $journal ($journal+'.pending') ([byte[]]@()) ''
    $script:state | Add-Member -Force NoteProperty JournalId $receipt.NextId
    $bytes=[Text.Encoding]::UTF8.GetBytes(($script:state | ConvertTo-Json -Depth 10 -Compress))
    $receipt.NextHash=Get-BytesHash $bytes
    $data=[Text.Encoding]::UTF8.GetBytes(($receipt | ConvertTo-Json -Compress))
    Write-NewBytes ($ticket+'.draft') $data ''
    [LabNative]::CommitStage(($ticket+'.draft'),$ticket,$false,(Get-BytesHash $data),(Get-LabId ($ticket+'.draft') $false),$null)
    Write-PublicationStage $receipt $bytes
    Resume-JournalPublication
}
function Read-LabState {
    if ((Test-Path -LiteralPath ($journal+'.pending')) -or
        (Test-Path -LiteralPath ($journal+'.publication')) -or (Test-Path -LiteralPath ($journal+'.publication.draft'))) {
        throw 'MANUAL_RECOVERY_REQUIRED: explicit journal recovery required.'
    }
    if (!(Test-Path -LiteralPath $journal)) { return $null }
    Assert-Acl $journal $false ''
    $identity=Get-LabId $journal $false
    $data=Read-LabJson $journal $identity
    Assert-JournalData $data $identity
    $data
}
function New-LabFile([string]$Path,[byte[]]$Bytes,[string]$Rights) {
    $temp = $Path + '.pending'
    $base = [IO.Path]::GetFileName($Path)
    $existing = $script:state.Artifacts.PSObject.Properties[$base]
    if ($existing) {
        $candidate = if (Test-Path -LiteralPath $Path) { $Path } else { $temp }
        Assert-Acl $candidate $false $Rights
        [LabNative]::ResumeNew($temp,$Path,(Get-BytesHash $Bytes),[string]$existing.Value)
        return
    }
    Write-NewBytes $temp $Bytes $Rights
    $id = Get-LabId $temp $false
    $script:state.Artifacts | Add-Member -NotePropertyName $base -NotePropertyValue $id -ErrorAction Stop
    Save-LabState
    if ((Get-LabId $temp $false) -cne $id) { throw 'Staged identity changed.' }
    [LabNative]::CommitStage($temp,$Path,$false,(Get-BytesHash $Bytes),$id,$null)
    if ((Get-LabId $Path $false) -cne $id) { throw 'Published identity changed.' }
}
function Set-LabStage([string]$Stage) {
    Write-Output "INSTALL_STAGE=$Stage"
    if ($Stage -eq 'Root') { return }
    $script:state.Stage = $Stage
    Save-LabState
}
function Get-LabServiceHandle {
    if ($script:serviceHandle) { return $script:serviceHandle }
    try { $script:serviceHandle = [LabNative+Service]::new($name) }
    catch {
        $cause = $_.Exception.GetBaseException()
        if ($cause -isnot [ComponentModel.Win32Exception] -or $cause.NativeErrorCode -ne 1060) { throw }
        return $null
    }
    $script:serviceHandle
}
function Assert-LabService([bool]$Complete) {
    $service = Get-LabServiceHandle
    if (!$service) { throw 'Service is missing.' }
    $original = $script:state.ServiceOriginal
    if (!$original) { throw 'MANUAL_RECOVERY_REQUIRED: SCM registration has no verified receipt.' }
    $target = $script:state.ServiceExpected
    $observed = $service.Descriptor()
    if (!$Complete -and $observed -ceq $original) { $target = $original }
    $service.Verify($binary,$account,$Complete,$target,$script:state.ServiceInstance)
}
function Start-Lab([string[]]$Arguments) {
    Assert-LabService $true
    $script:serviceHandle.Start($Arguments)
    $script:serviceHandle.Wait(4)
}
function Invoke-LabStage([string]$Stage) {
    switch ($Stage) {
        'Root' {
            New-LabDirectory $root 'ReadAndExecute'
            $script:rootHandle = [LabNative]::Open($root,0x80,$true)
            $script:state = [pscustomobject]@{
                Schema=2; Run=$name; Root=(Get-LabId $root $true); Stage='Root'
                Artifacts=[pscustomobject]@{}; Private=''; ServiceOriginal=''; ServiceExpected=''
                ServiceInstance=[guid]::NewGuid().ToString('N')
                Corruption=''; Nonce=''; OriginalHash=''; DamageHash=''; EvidenceId=''; RejectionObserved=$false; CleanupPrepared=$false
            }
            Save-LabState
        }
        'Private' {
            New-LabDirectory $private 'Modify'
            $script:privateHandle = [LabNative]::Open($private,0x80,$true)
            $script:state.Private = Get-LabId $private $true
            Save-LabState
        }
        'Binary' { New-LabFile $binary $payload 'ReadAndExecute' }
        'Probe' { New-LabFile $probe $probeBytes '' }
        'SERVICE_CREATE_INTENT' {
            $script:serviceHandle=[LabNative+Service]::Register($name,$script:state.ServiceInstance)
            Set-LabStage 'SERVICE_REGISTERED_UNVERIFIED'
            $service = Get-LabServiceHandle
            $actual = $service.Descriptor()
            $owner = ([Security.AccessControl.RawSecurityDescriptor]::new($actual)).Owner
            if ($owner -ne $admin -and $owner -ne $system) { throw 'MANUAL_RECOVERY_REQUIRED: unexpected service owner.' }
            $service.Verify($binary,$account,$false,$actual,$script:state.ServiceInstance)
            if ($service.State() -ne 1) { throw 'Unexpected new service state.' }
            $script:state.ServiceOriginal = $actual
            $script:state.ServiceExpected = ([Security.AccessControl.RawSecurityDescriptor]::new(
                ('O:' + $owner.Value + $serviceSddl))).GetSddlForm('Owner, Access')
            Save-LabState
        }
        'Configure' {
            Assert-LabService $false
            $script:serviceHandle.Configure($serviceSddl)
            Assert-LabService $true
            Set-LabStage 'SERVICE_DACL_VERIFIED'
        }
        'Start' {
            Assert-LabInventory
            Start-Lab @('initial')
            Assert-LabInventory
            if (!(Test-Path -LiteralPath $record)) { throw 'Expected DPAPI evidence missing.' }
            $script:state.EvidenceId = Get-LabId $record $false
            Save-LabState
        }
    }
}
function Assert-EvidenceAcl([string]$Path) {
    Assert-PlainPath $Path $false
    $acl=Get-Acl -LiteralPath $Path
    if ($Path -ceq $record -and $acl.AreAccessRulesProtected) {
        Assert-Acl $Path $false 'Modify'
        return
    }
    $parentAcl=Get-Descriptor $true 'Modify'
    $actual=@($acl.GetAccessRules($true,$true,[Security.Principal.SecurityIdentifier]))
    $parent=@($parentAcl.GetAccessRules($true,$true,[Security.Principal.SecurityIdentifier]))
    $expectedRules=@($parent | ForEach-Object { '{0}:{1}' -f $_.IdentityReference.Value,[int]$_.FileSystemRights } | Sort-Object)
    $rules=@($actual | ForEach-Object {
        if (!$_.IsInherited -or $_.AccessControlType -ne 'Allow' -or $_.InheritanceFlags -ne 'None' -or
            $_.PropagationFlags -ne 'None') { throw 'Unexpected evidence ACE.' }
        '{0}:{1}' -f $_.IdentityReference.Value,[int]$_.FileSystemRights
    } | Sort-Object)
    if ($acl.AreAccessRulesProtected -or $acl.GetOwner($admin.GetType()) -ne $serviceSid -or
        ($rules -join '|') -ne ($expectedRules -join '|')) { throw 'Evidence DACL mismatch.' }
}
function Get-ExecutorPayload {
    Assert-PlainPath $source $false
    $bytes = [IO.File]::ReadAllBytes($source)
    if ((Get-BytesHash $bytes) -cne $RECOVERY_EXECUTOR_HASH) { throw 'Binary provenance check failed.' }
    return ,$bytes
}

function Test-LegacyRecoveryTarget {
    if (Get-LabServiceHandle) {
        $config = (Invoke-SC @('qc',$name)) -join "`n"
        $display = [regex]::Match($config,'(?im)^\s*DISPLAY_NAME\s*:\s*([^\r\n]+)')
        if (!$display.Success) { throw 'Recovery service display name is unknown.' }
        if ($display.Groups[1].Value.Trim() -ceq ($legacyServiceName+'_'+$legacyRegistration)) { return $true }
    }
    foreach ($path in @($journal,$cleanupReceipt)) {
        if (Test-Path -LiteralPath $path) {
            Assert-Acl $path $false ''
            $saved = Read-LabJson $path (Get-LabId $path $false)
            if ($saved.ServiceInstance -ceq $legacyRegistration) { return $true }
        }
    }
    if (Test-Path -LiteralPath $binary) {
        Assert-Acl $binary $false 'ReadAndExecute'
        return [LabNative]::FileHash($binary,(Get-LabId $binary $false),16777216) -ceq $LEGACY_INSTALLED_ARTIFACT_HASH
    }
    return $false
}

function Assert-LegacyArtifactBinding($Disk,[string]$InstalledImage) {
    if ($Action -cne 'Recover' -or $name -cne $legacyServiceName -or $Disk.Run -cne $legacyServiceName -or
        $Disk.ServiceInstance -cne $legacyRegistration -or $binary -cne $legacyImage -or $InstalledImage -cne $legacyImage -or
        $Disk.Stage -cne 'Configure' -or $Disk.Corruption -or $Disk.EvidencePublication -or $Disk.CleanupPrepared) {
        throw 'LEGACY_ARTIFACT_TARGET_MISMATCH'
    }
    if ($legacyVolumeId -cnotmatch '^[0-9A-F]{8}$' -or $legacyFileId -cnotmatch '^[0-9A-F]{16}$' -or
        $legacyFileId -ceq '0000000000000000') { throw 'LEGACY_ARTIFACT_BINDING_INCOMPLETE' }
    $identity = "${legacyVolumeId}:${legacyFileId}"
    $entry = $Disk.Artifacts.PSObject.Properties['IdentityLab.exe']
    if (!$entry -or $entry.Value -cne $identity) { throw 'LEGACY_ARTIFACT_RECEIPT_MISMATCH' }
    Assert-Acl $InstalledImage $false 'ReadAndExecute'
    if ([LabNative]::FileHash($InstalledImage,$identity,16777216) -cne $LEGACY_INSTALLED_ARTIFACT_HASH) {
        throw 'LEGACY_ARTIFACT_HASH_MISMATCH'
    }
}

function Assert-LabInventory {
    if (!(Test-Path -LiteralPath $root)) {
        if (Get-LabServiceHandle) { throw 'MANUAL_RECOVERY_REQUIRED: service without protected root.' }
        return
    }
    Assert-Acl $root $true 'ReadAndExecute'
    $disk = Read-LabState
    if (!$disk) {
        if ((Get-LabServiceHandle) -or @(Get-ChildItem -LiteralPath $root -Force).Count) {
            throw 'MANUAL_RECOVERY_REQUIRED: root has no journal.'
        }
        # A matching ACL by itself does not establish ownership of an orphan root.
        throw 'MANUAL_RECOVERY_REQUIRED: root identity was not committed.'
    }
    $script:state = $disk
    if ($legacyRecovery) {
        Assert-LegacyArtifactBinding $disk $binary
        Assert-LabService $false
        if ($script:serviceHandle.State() -ne 1) { throw 'LEGACY_SERVICE_NOT_STOPPED' }
    }
    if ($disk.EvidencePublication) { throw 'MANUAL_RECOVERY_REQUIRED: use Recover for pending evidence publication.' }
    if ($disk.Corruption -and $disk.Corruption -notin @('BACKUP_INTENT','BACKUP_COMMITTED','CORRUPTION_INTENT',
        'CORRUPTION_APPLIED','DPAPI_REJECTION_OBSERVED','RESTORE_INTENT','RESTORE_COMMITTED','RECOVERY_VERIFIED')) {
        throw 'MANUAL_RECOVERY_REQUIRED: unknown corruption phase.'
    }
    foreach ($item in @(Get-ChildItem -LiteralPath $root -Force)) {
        if ($item.FullName -eq $journal -or $item.FullName -eq $private) { continue }
        $base=$item.Name -replace '\.pending$',''
        if ($base -notin @('IdentityLab.exe','acl-probe.txt')) { throw 'MANUAL_RECOVERY_REQUIRED: unknown root entry.' }
        $receipt=$disk.Artifacts.PSObject.Properties[$base]
        Assert-Acl $item.FullName $false $(if ($base -eq 'IdentityLab.exe') {'ReadAndExecute'} else {''})
        if (!$receipt -or (Get-LabId $item.FullName $false) -cne $receipt.Value) { throw 'MANUAL_RECOVERY_REQUIRED: unknown staged identity.' }
        if ($legacyRecovery -and $base -eq 'IdentityLab.exe') {
            if ($item.FullName -cne $legacyImage) { throw 'LEGACY_ARTIFACT_TARGET_MISMATCH' }
            continue
        }
        $expectedHash=if ($base -eq 'IdentityLab.exe') {$RECOVERY_EXECUTOR_HASH} else {Get-BytesHash $probeBytes}
        if ((Get-FileHash -LiteralPath $item.FullName).Hash -cne $expectedHash) { throw 'Lab artifact hash mismatch.' }
    }
    if (Test-Path -LiteralPath $private) {
        Assert-Acl $private $true 'Modify'
        if (!$disk.Private -or $disk.Private -cne (Get-LabId $private $true)) { throw 'MANUAL_RECOVERY_REQUIRED: private identity unknown.' }
        foreach ($item in @(Get-ChildItem -LiteralPath $private -Force)) {
            if ($item.FullName -eq $record -and $disk.Stage -in @('Start','SERVICE_READY')) {
                Assert-EvidenceAcl $record
                if ($disk.EvidenceId -and (Get-LabId $record $false) -cne $disk.EvidenceId) { throw 'Evidence ID changed.' }
            } elseif ($item.FullName -in @($backup,($backup+'.pending')) -and $disk.Corruption) {
                Assert-Acl $item.FullName $false ''
                $receipt=$disk.Artifacts.PSObject.Properties['evidence.original']
                if (!$receipt -or (Get-LabId $item.FullName $false) -cne $receipt.Value -or
                    (Get-FileHash -LiteralPath $item.FullName).Hash -cne $disk.OriginalHash) { throw 'Backup identity unknown.' }
            } elseif ($disk.Nonce -match '^[0-9a-f]{32}$' -and
                $item.FullName -eq (Join-Path $private ('dpapi-rejection.'+$disk.Nonce))) {
                Assert-EvidenceAcl $item.FullName
            } else { throw 'MANUAL_RECOVERY_REQUIRED: unknown private entry.' }
        }
    }
    if (Get-LabServiceHandle) {
        Assert-LabService ($disk.Stage -in @('SERVICE_DACL_VERIFIED','Start','SERVICE_READY'))
        if (!(Test-Path -LiteralPath $binary)) { throw 'Service binary missing.' }
    }
}
function Complete-ArchivedCleanup {
    if (!(Test-Path -LiteralPath $cleanupReceipt)) { return $false }
    $heldReceipt=[LabNative]::Open($cleanupReceipt,0x80010000L,$false)
    try {
        Assert-Acl $cleanupReceipt $false ''
        $stream=[IO.FileStream]::new($heldReceipt,[IO.FileAccess]::Read)
        try {
            if ($stream.Length -gt 65536) { throw 'MANUAL_RECOVERY_REQUIRED: oversized receipt.' }
            $reader=[IO.StreamReader]::new($stream,[Text.Encoding]::UTF8,$true,1024,$true)
            try {
                $saved=$reader.ReadToEnd() | ConvertFrom-Json
                [LabNative]::VerifyReceipt($heldReceipt,[string]$saved.JournalId,(Test-Path -LiteralPath $journal))
            } finally { $reader.Dispose() }
            if ($saved.Schema -ne 2 -or $saved.Run -cne $name -or !$saved.CleanupPrepared -or
                (Get-LabServiceHandle)) { throw 'MANUAL_RECOVERY_REQUIRED: cleanup receipt is not applicable.' }
            if (Test-Path -LiteralPath $root) {
                Assert-Acl $root $true 'ReadAndExecute'
                if (@(Get-ChildItem -LiteralPath $root -Force).Count) { throw 'MANUAL_RECOVERY_REQUIRED: root is no longer empty.' }
                if ($script:rootHandle) { $script:rootHandle.Dispose(); $script:rootHandle=$null }
                Remove-LabFile $root $saved.Root $true
            }
            [LabNative]::Delete($heldReceipt,$false,[string]$saved.JournalId)
        } finally { $stream.Dispose() }
    } finally { $heldReceipt.Dispose() }
    return $true
}
function Assert-CleanupAllowed {
    Assert-LabInventory
    if ($script:state -and $script:state.Corruption -and $script:state.Corruption -ne 'RECOVERY_VERIFIED') {
        throw 'MANUAL_RECOVERY_REQUIRED: run Recover before Cleanup.'
    }
    if ((Test-Path -LiteralPath $record) -and !$script:state.EvidenceId) {
        throw 'MANUAL_RECOVERY_REQUIRED: evidence has no committed identity.'
    }
}
function Remove-LabFile([string]$Path,[string]$Identity,[bool]$Directory) {
    if (!(Test-Path -LiteralPath $Path)) { return }
    [LabNative]::DeletePath($Path,$Directory,$Identity)
}
function Remove-LabResource([string]$Resource) {
    if ($Resource -eq 'Service') {
        $service=Get-LabServiceHandle
        if ($service) {
            $complete=$script:state.Stage -in @('SERVICE_DACL_VERIFIED','Start','SERVICE_READY')
            Assert-LabService $complete
            $service.Stop()
            Assert-CleanupAllowed
            Assert-LabService $complete
            $service.Delete()
            $service.Dispose()
            $script:serviceHandle=$null
            [LabNative+Service]::RequireAbsent($name)
        }
        return
    }
    if (!$script:state) { return }
    switch ($Resource) {
        'Root' { [void](Complete-ArchivedCleanup) }
        'Private' {
            if ($script:privateHandle) { $script:privateHandle.Dispose(); $script:privateHandle=$null }
            Remove-LabFile $private $script:state.Private $true
        }
        'Journal' {
            [LabNative+Service]::RequireAbsent($name)
            if (@(Get-ChildItem -LiteralPath $root -Force | Where-Object FullName -cne $journal).Count) {
                throw 'Unexpected object before cleanup commit.'
            }
            $script:state.CleanupPrepared=$true
            Save-LabState
            Assert-Acl $journal $false ''
            [LabNative]::ArchiveReceipt($journal,$cleanupReceipt,$script:state.JournalId)
        }
        'Evidence' { Remove-LabFile $record $script:state.EvidenceId $false }
        'Marker' {
            if ($script:state.Nonce) {
                $marker=Join-Path $private ('dpapi-rejection.'+$script:state.Nonce)
                if (Test-Path -LiteralPath $marker) {
                    $held=[LabNative]::Open($marker,0x80010000L,$false)
                    try {
                        Assert-EvidenceAcl $marker
                        $stream=[IO.FileStream]::new($held,[IO.FileAccess]::Read)
                        try {
                            if ($stream.Length -gt 256) { throw 'MANUAL_RECOVERY_REQUIRED: oversized marker.' }
                            $reader=[IO.StreamReader]::new($stream,[Text.Encoding]::UTF8,$true,1024,$true)
                            try { $observed=$reader.ReadToEnd() } finally { $reader.Dispose() }
                            if (!(Test-LabDpapiRejection $observed $script:state.Nonce $script:state.DamageHash)) {
                                throw 'MANUAL_RECOVERY_REQUIRED: invalid marker.'
                            }
                            [LabNative]::Delete($held,$false,[LabNative]::Identity($held,$false))
                        } finally { $stream.Dispose() }
                    } finally { $held.Dispose() }
                }
            }
        }
        default {
            $path=@{ Backup=$backup; Probe=$probe; Binary=$binary }[$Resource]
            $entry=$script:state.Artifacts.PSObject.Properties[[IO.Path]::GetFileName($path)]
            if ($entry) {
                Remove-LabFile $path $entry.Value $false
                Remove-LabFile ($path+'.pending') $entry.Value $false
            }
        }
    }
}
function Assert-CompleteInstallation {
    Assert-LabInventory
    if (!$script:state -or $script:state.Stage -ne 'SERVICE_READY' -or $script:state.CleanupPrepared -or !(Get-LabServiceHandle) -or
        !$script:state.EvidenceId -or !(Test-Path -LiteralPath $record) -or !(Test-Path -LiteralPath $probe)) {
        throw 'Incomplete lab.'
    }
}
function Resume-EvidencePublication {
    $stage=$record+'.replacement'
    $receipt=$script:state.EvidencePublication
    if (!$receipt) {
        if (Test-Path -LiteralPath $stage) { throw 'MANUAL_RECOVERY_REQUIRED: unregistered evidence stage.' }
        return
    }
    Assert-PublicationReceipt $receipt 'Evidence' $record $stage
    if (!$receipt.PreviousId -or $receipt.PreviousId -cne $script:state.EvidenceId -or
        ($script:state.Corruption -eq 'CORRUPTION_INTENT' -and
            ($receipt.NextHash -cne $script:state.DamageHash -or $receipt.PreviousHash -cne $script:state.OriginalHash)) -or
        ($script:state.Corruption -eq 'RESTORE_INTENT' -and
            ($receipt.NextHash -cne $script:state.OriginalHash -or
             $receipt.PreviousHash -notin @($script:state.OriginalHash,$script:state.DamageHash))) -or
        $script:state.Corruption -notin @('CORRUPTION_INTENT','RESTORE_INTENT')) {
        throw 'MANUAL_RECOVERY_REQUIRED: inconsistent evidence publication intent.'
    }
    Assert-EvidenceAcl $record
    $backupReceipt=$script:state.Artifacts.PSObject.Properties['evidence.original']
    Assert-Acl $backup $false ''
    if (!$backupReceipt -or [LabNative]::FileHash($backup,[string]$backupReceipt.Value,4096) -cne $script:state.OriginalHash) {
        throw 'MANUAL_RECOVERY_REQUIRED: original backup missing or invalid.'
    }
    if (Test-Path -LiteralPath $stage) { Assert-Acl $stage $false 'Modify' }
    try {
        [LabNative]::ResumeReplace($stage,$record,$receipt.PreviousId,$receipt.PreviousHash,
            $receipt.NextId,$receipt.NextHash,4096,$null)
    } catch { throw "MANUAL_RECOVERY_REQUIRED: evidence publication failed verification. $($_.Exception.GetBaseException().Message)" }
    Assert-EvidenceAcl $record
    $script:state.EvidenceId=$receipt.NextId
    $script:state.EvidencePublication=$null
    $script:state.Corruption=if ($script:state.Corruption -eq 'RESTORE_INTENT') { 'RESTORE_COMMITTED' } else { 'CORRUPTION_APPLIED' }
    Save-LabState
}
function Write-BoundEvidence([byte[]]$Bytes,[string[]]$AllowedHashes) {
    if ($Bytes.Length -le 32 -or $Bytes.Length -gt 4096) { throw 'Invalid replacement record length.' }
    if ($script:state.EvidencePublication -or (Test-Path -LiteralPath ($record+'.replacement'))) {
        throw 'MANUAL_RECOVERY_REQUIRED: recover pending evidence publication first.'
    }
    $receipt=New-PublicationReceipt 'Evidence' $record ($record+'.replacement') $Bytes 'Modify'
    if ($receipt.PreviousId -cne $script:state.EvidenceId -or $receipt.PreviousHash -notin $AllowedHashes) {
        throw 'MANUAL_RECOVERY_REQUIRED: prior evidence differs.'
    }
    $script:state | Add-Member -Force NoteProperty EvidencePublication $receipt
    Save-LabState
    Write-PublicationStage $receipt $Bytes
    Resume-EvidencePublication
}
function Reset-IncompleteRestoration {
    $receipt=$script:state.EvidencePublication
    if ($script:state.Corruption -ne 'RESTORE_INTENT') { return $false }
    Assert-PublicationReceipt $receipt 'Evidence' $record ($record+'.replacement')
    $backupReceipt=$script:state.Artifacts.PSObject.Properties['evidence.original']
    Assert-Acl $backup $false ''
    if (!$backupReceipt -or $receipt.NextHash -cne $script:state.OriginalHash -or
        [LabNative]::FileHash($backup,[string]$backupReceipt.Value,4096) -cne $script:state.OriginalHash) {
        throw 'MANUAL_RECOVERY_REQUIRED: original backup missing or invalid.'
    }
    # If replacement already happened, keep the receipt for normal reconciliation.
    if ((Get-LabId $record $false) -ceq $receipt.NextId) { return $false }
    Assert-EvidenceAcl $record
    if ($receipt.PreviousId -cne $script:state.EvidenceId -or
        $receipt.PreviousHash -notin @($script:state.OriginalHash,$script:state.DamageHash) -or
        [LabNative]::FileHash($record,$receipt.PreviousId,4096) -cne $receipt.PreviousHash) {
        throw 'MANUAL_RECOVERY_REQUIRED: restore target changed.'
    }
    if (Test-Path -LiteralPath $receipt.Stage) {
        Assert-Acl $receipt.Stage $false 'Modify'
        $digest=[LabNative]::FileHash($receipt.Stage,$receipt.NextId,4096)
        if ($digest -ceq $receipt.NextHash) { return $false }
        $original=[IO.File]::ReadAllBytes($backup)
        $partial=[IO.File]::ReadAllBytes($receipt.Stage)
        if ($partial.Length -ge $original.Length -or
            (Get-BytesHash $partial) -cne (Get-BytesHash ([byte[]]@($original | Select-Object -First $partial.Length)))) {
            throw 'MANUAL_RECOVERY_REQUIRED: unexpected bytes in restore stage.'
        }
        # Delete only the registered partial copy. Both durable objects remain.
        Remove-LabFile $receipt.Stage $receipt.NextId $false
    }
    $script:state.EvidencePublication=$null
    Save-LabState
    return $true
}
function Recover-LabPublications {
    Resume-JournalPublication
    $disk=Read-LabState
    if (!$disk) { return }
    $script:state=$disk
    if ($disk.EvidencePublication) {
        Assert-Acl $private $true 'Modify'
        if ($disk.Private -cne (Get-LabId $private $true)) { throw 'Private directory identity changed.' }
        Assert-LabService $true
        $script:serviceHandle.Stop()
        if (!(Reset-IncompleteRestoration)) { Resume-EvidencePublication }
    } elseif (Test-Path -LiteralPath ($record+'.replacement')) {
        throw 'MANUAL_RECOVERY_REQUIRED: unregistered evidence stage.'
    }
}
function Import-LegacyCleanupSource {
    $path = Join-Path (Split-Path -Parent $core) 'Lab-LegacyCleanup.ps1'
    $bytes = [IO.File]::ReadAllBytes($path)
    if ((Get-BytesHash $bytes) -cne '5276170F1934669ED676938D791E6B9A943961F9AC892E49EB8AC623AAF7CE85') {
        throw 'Legacy cleanup source hash mismatch.'
    }
    [scriptblock]::Create([Text.Encoding]::UTF8.GetString($bytes).TrimStart([char]0xFEFF))
}

function Invoke-LabRecovery {
    if (!$legacyVolumeId -or !$legacyFileId) { throw 'LEGACY_ARTIFACT_BINDING_INCOMPLETE' }
    . (Import-PreRecoverSource)
    . (Import-LegacyCleanupSource)
    Import-LegacyReadOnlyHelpers
    Invoke-FixedLegacyCleanup
}

function Invoke-LabGeneralRecovery {
    if ((Test-Path -LiteralPath ($root+'.cleanup-completed')) -or (Test-LegacyRecoveryTarget)) {
        throw 'The fixed legacy target requires its dedicated Recover action.'
    }
    if (Complete-ArchivedCleanup) { return }
    Recover-LabPublications
    Assert-LabInventory
    if ($script:state -and $script:state.Corruption) { Restore-LabEvidence }
    else { Invoke-LabCleanup }
}
function Set-CorruptionStage([string]$Stage) {
    $script:state.Corruption=$Stage
    Save-LabState
    Write-Output "CORRUPTION_STAGE=$Stage"
}
function Restore-LabEvidence {
    Assert-CompleteInstallation
    $service=Get-LabServiceHandle
    if (!$script:state.Corruption) { throw 'No recovery intent.' }
    if ($script:state.Corruption -eq 'RECOVERY_VERIFIED') {
        if ((Get-FileHash -LiteralPath $record).Hash -cne $script:state.OriginalHash) { throw 'Recovered bytes changed.' }
        return
    }
    Assert-LabService $true
    $service.Stop()
    $pending=$backup+'.pending'
    if (!(Test-Path -LiteralPath $backup) -and (Test-Path -LiteralPath $pending)) {
        $receipt=$script:state.Artifacts.PSObject.Properties['evidence.original']
        if (!$receipt) { throw 'MANUAL_RECOVERY_REQUIRED: unregistered backup stage.' }
        [LabNative]::ResumeNew($pending,$backup,$script:state.OriginalHash,[string]$receipt.Value)
    }
    $entry=$script:state.Artifacts.PSObject.Properties['evidence.original']
    if (!$entry -and $script:state.Corruption -eq 'BACKUP_INTENT' -and
        !(Test-Path -LiteralPath $pending) -and !(Test-Path -LiteralPath $backup)) {
        $bytes=[IO.File]::ReadAllBytes($record)
        if ((Get-BytesHash $bytes) -cne $script:state.OriginalHash) { throw 'Original evidence no longer matches.' }
        New-LabFile $backup $bytes ''
        $entry=$script:state.Artifacts.PSObject.Properties['evidence.original']
    }
    if (!$entry -or !(Test-Path -LiteralPath $backup) -or (Get-LabId $backup $false) -cne $entry.Value) {
        throw 'MANUAL_RECOVERY_REQUIRED: no committed backup.'
    }
    $original=[IO.File]::ReadAllBytes($backup)
    if ((Get-BytesHash $original) -cne $script:state.OriginalHash) { throw 'Backup integrity mismatch.' }
    # Restore only a known original or intentionally damaged record from its verified backup.
    if ($script:state.Corruption -ne 'RESTORE_COMMITTED') {
        Set-CorruptionStage 'RESTORE_INTENT'
        Write-BoundEvidence $original @($script:state.OriginalHash,$script:state.DamageHash)
    }
    if ((Get-FileHash -LiteralPath $record).Hash -cne $script:state.OriginalHash) {
        throw 'MANUAL_RECOVERY_REQUIRED: committed restoration differs from backup.'
    }
    Set-CorruptionStage 'RESTORE_COMMITTED'
    Start-Lab @('restore',$script:state.Nonce,$script:state.OriginalHash)
    Assert-CompleteInstallation
    Set-CorruptionStage 'RECOVERY_VERIFIED'
}
function Read-RejectionMarker([string]$Path) {
    $id=Get-LabId $Path $false
    $handle=[LabNative]::Open($Path,2147483648,$false)
    try {
        if ([LabNative]::Identity($handle,$false) -cne $id) { throw 'Marker identity changed.' }
        $stream=[IO.FileStream]::new($handle,[IO.FileAccess]::Read)
        try {
            if ($stream.Length -gt 128) { throw 'Unexpected marker length.' }
            $reader=[IO.StreamReader]::new($stream,[Text.Encoding]::ASCII)
            try { $reader.ReadToEnd() } finally { $reader.Dispose() }
        } finally { $stream.Dispose() }
    } finally { $handle.Dispose() }
}
function Invoke-CorruptionTest {
    Assert-CompleteInstallation
    if ($script:state.Corruption) { throw 'Corruption test already attempted. Use Recover.' }
    Assert-LabService $true
    $script:serviceHandle.Stop()
    $original=[IO.File]::ReadAllBytes($record)
    if ($original.Length -le 32 -or $original.Length -gt 4096) { throw 'Invalid evidence length.' }
    $damaged=[byte[]]$original.Clone()
    $damaged[$damaged.Length-1]=$damaged[$damaged.Length-1] -bxor 1
    $script:state.Nonce=[Guid]::NewGuid().ToString('N')
    $script:state.OriginalHash=Get-BytesHash $original
    $script:state.DamageHash=Get-BytesHash $damaged
    Set-CorruptionStage 'BACKUP_INTENT'
    New-LabFile $backup $original ''
    Set-CorruptionStage 'BACKUP_COMMITTED'
    Set-CorruptionStage 'CORRUPTION_INTENT'
    Write-BoundEvidence $damaged @($script:state.OriginalHash)
    Set-CorruptionStage 'CORRUPTION_APPLIED'
    $fault=$null
    try {
        Assert-LabService $true
        try { $script:serviceHandle.Start(@('corruption',$script:state.Nonce,$script:state.DamageHash)) }
        catch {
            $cause=$_.Exception.GetBaseException()
            if ($cause -isnot [ComponentModel.Win32Exception]) { throw }
            Write-Output "SCM_START_CODE=$($cause.NativeErrorCode)"
        }
        $script:serviceHandle.Wait(1)
        $marker=Join-Path $private ('dpapi-rejection.'+$script:state.Nonce)
        Assert-EvidenceAcl $marker
        $stamp=Read-RejectionMarker $marker
        if (!(Test-LabDpapiRejection $stamp $script:state.Nonce $script:state.DamageHash) -or
            (Get-FileHash -LiteralPath $record).Hash -cne $script:state.DamageHash) {
            throw 'UNKNOWN: DPAPI attribution missing.'
        }
        $script:state.RejectionObserved=$true
        Set-CorruptionStage 'DPAPI_REJECTION_OBSERVED'
    } catch { $fault=$_ }
    try { Restore-LabEvidence } catch {
        if ($fault) { Write-Warning "Original corruption-test failure: $fault" }
        throw
    }
    if ($fault) { throw $fault }
}

if ($Action -ceq 'PreRecover') {
    try { . (Import-PreRecoverSource) }
    catch {
        [pscustomobject]@{ Status='RECOVER_BLOCKED'; Reason=$_.Exception.GetBaseException().Message }
        return
    }
    Invoke-PreRecover
    return
}

if (![Security.Principal.WindowsPrincipal]::new([Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole(
        [Security.Principal.WindowsBuiltInRole]::Administrator)) { throw 'Elevated token required.' }
Assert-PlainPath 'C:\ProgramData' $true
# Derive the deterministic service SID before registering the service.
$sidOutput = (Invoke-SC @('showsid',$name)) -join ' '
$matchesSid = [regex]::Matches($sidOutput,'S-1-5-80(?:-\d+){5}')
if ($matchesSid.Count -ne 1) { throw 'Service SID derivation unknown.' }
$serviceSid = [Security.Principal.SecurityIdentifier]::new($matchesSid[0].Value)
$mutex = [Threading.Mutex]::new($false,'Global\WS01IdentityLab_9db427a1_admin')
$ownsMutex = $false
$operationError = $null
try {
    try { $ownsMutex = $mutex.WaitOne(0) }
    catch [Threading.AbandonedMutexException] { $ownsMutex = $true }
    if (!$ownsMutex) { throw 'Another lab action owns the mutex.' }
    $payload = Get-ExecutorPayload
    [void][Reflection.Assembly]::Load($payload)
    $parentHandle = [LabNative]::Open('C:\ProgramData',0x80,$true)
    if (Test-Path -LiteralPath $root) {
        Assert-Acl $root $true 'ReadAndExecute'
        $script:rootHandle=[LabNative]::Open($root,0x80,$true)
        if (Test-Path -LiteralPath $private) {
            Assert-Acl $private $true 'Modify'
            $script:privateHandle=[LabNative]::Open($private,0x80,$true)
        }
    }
    switch ($Action) {
        'Install' {
            if ((Get-LabServiceHandle) -or (Test-Path -LiteralPath $root) -or (Test-Path -LiteralPath $cleanupReceipt)) { throw 'Lab name or path collision.' }
            Invoke-LabInstallWithCompensation
        }
        'Restart' {
            Assert-CompleteInstallation
            if ($script:state.Corruption -and $script:state.Corruption -ne 'RECOVERY_VERIFIED') { throw 'Use Recover first.' }
            $script:serviceHandle.Stop()
            Assert-CompleteInstallation
            Start-Lab @()
        }
        'Recover' { Invoke-LabRecovery }
        'RecoverGeneral' { Invoke-LabGeneralRecovery }
        'CorruptionTest' { Invoke-CorruptionTest }
        'Cleanup' {
            if (!(Complete-ArchivedCleanup)) { Invoke-LabCleanup }
            [LabNative+Service]::RequireAbsent($name)
            if (Test-Path -LiteralPath $root) { throw 'Cleanup unconfirmed.' }
            'SERVICE_AND_LAB_DIRECTORY_ABSENT'
        }
    }
} catch {
    $operationError = $_
    throw
} finally {
    $releaseErrors = @()
    foreach ($handle in @($script:serviceHandle,$script:privateHandle,$script:rootHandle,$parentHandle)) {
        if ($handle) {
            try { $handle.Dispose() } catch { $releaseErrors += $_ }
        }
    }
    if ($ownsMutex) {
        try { $mutex.ReleaseMutex() } catch { $releaseErrors += $_ }
    }
    try { $mutex.Dispose() } catch { $releaseErrors += $_ }
    if ($releaseErrors.Count) {
        if (!$operationError) { throw $releaseErrors[0] }
        foreach ($releaseError in $releaseErrors) {
            Write-Warning ('Resource release failed after operation error: '+$releaseError.Exception.Message)
        }
    }
}
