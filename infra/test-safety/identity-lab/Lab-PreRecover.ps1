function Import-LegacyReadOnlyHelpers {
    $helpers = [ordered]@{
        'C:\Users\2534\AppData\Local\Temp\WS01-LegacyNtfs-Forensic-Fix008\Ws01ReadOnlyNtfs.dll' =
            '6447268443F7DE731E08E6332625CE951F7CE9274505D34E686ADF7DC75D5D85'
        'C:\Users\2534\AppData\Local\Temp\WS01-Descriptor-Forensic-Fix001\LabDescriptorProbe.dll' =
            '27F620055BF1DF2A901A9999F265FE47C2F06CCAABD9E0A0819D9A4BB3DEAD46'
    }
    foreach ($path in $helpers.Keys) {
        Assert-PlainPath $path $false
        $bytes = [IO.File]::ReadAllBytes($path)
        if ((Get-BytesHash $bytes) -cne $helpers[$path]) { throw 'Read-only helper provenance check failed.' }
        [void][Reflection.Assembly]::Load($bytes)
    }
}

function Assert-LegacyServiceSnapshot {
    $config = (Invoke-SC @('qc',$legacyServiceName)) -join [Environment]::NewLine
    $fields = [ordered]@{
        SERVICE_NAME=$legacyServiceName
        DISPLAY_NAME=($legacyServiceName+'_'+$legacyRegistration)
        BINARY_PATH_NAME=$legacyImage
        SERVICE_START_NAME=('NT SERVICE\'+$legacyServiceName)
        TYPE='10 WIN32_OWN_PROCESS'
        START_TYPE='3 DEMAND_START'
    }
    foreach ($key in $fields.Keys) {
        $pattern = [regex]::Escape($fields[$key]).Replace('\ ','\s+')
        if ($config -cnotmatch ('(?m)^\s*'+$key+'\s*:\s*'+$pattern+'\s*$')) { throw "Service identity mismatch: $key" }
    }
    $status = (Invoke-SC @('queryex',$legacyServiceName)) -join [Environment]::NewLine
    if ($status -notmatch '(?m)^\s*STATE\s*:\s*1\s+STOPPED\s*$' -or
        $status -notmatch '(?m)^\s*PID\s*:\s*0\s*$') { throw 'Legacy service is not stopped with PID 0.' }
    $sidType = (Invoke-SC @('qsidtype',$legacyServiceName)) -join [Environment]::NewLine
    if ($sidType -notmatch '(?m)^\s*SERVICE_SID_TYPE:\s*UNRESTRICTED\s*$') { throw 'Legacy service SID type mismatch.' }
}

function Assert-LegacyOrderedAcl($Actual,[bool]$Directory,[string]$Rights,[string]$Label) {
    $expected = [Security.AccessControl.RawSecurityDescriptor]::new(
        (Get-Descriptor $Directory $Rights).GetSecurityDescriptorBinaryForm(),0)
    $flags = [Security.AccessControl.ControlFlags]'DiscretionaryAclPresent,DiscretionaryAclProtected,DiscretionaryAclDefaulted,DiscretionaryAclAutoInherited,DiscretionaryAclAutoInheritRequired,DiscretionaryAclUntrusted'
    $left = $expected.DiscretionaryAcl
    $right = $Actual.DiscretionaryAcl
    if ($Actual.Owner -ne $expected.Owner -or ($Actual.ControlFlags -band $flags) -ne ($expected.ControlFlags -band $flags) -or
        !$right -or $left.Revision -ne $right.Revision -or $left.Count -ne $right.Count) { throw "Legacy ACL mismatch: $Label" }
    $x = [byte[]]::new($left.BinaryLength)
    $y = [byte[]]::new($right.BinaryLength)
    $left.GetBinaryForm($x,0)
    $right.GetBinaryForm($y,0)
    # Preserve the ordered ACE layout and file-specific permission masks.
    if ([Convert]::ToBase64String($x) -cne [Convert]::ToBase64String($y)) { throw "Legacy ACL mismatch: $Label" }
}

function Assert-LegacyPreRecoverInventory {
    $names = [Collections.Generic.HashSet[string]]::new([StringComparer]::Ordinal)
    foreach ($item in Get-ChildItem -LiteralPath $root -Force -ErrorAction Stop) { [void]$names.Add($item.Name) }
    foreach ($pending in 'phase.txt.pending','phase.txt.publication','phase.txt.publication.draft') {
        if ($names.Contains($pending)) { throw 'MANUAL_RECOVERY_REQUIRED: unfinished journal publication.' }
    }
    if (!$names.SetEquals([string[]]@('IdentityLab.exe','acl-probe.txt','phase.txt','private')) -or
        @(Get-ChildItem -LiteralPath $private -Force -ErrorAction Stop).Count -ne 0) {
        throw 'MANUAL_RECOVERY_REQUIRED: legacy inventory is incomplete or contains an unapproved entry.'
    }
    try {
        [void][IO.File]::GetAttributes($cleanupReceipt)
        throw 'MANUAL_RECOVERY_REQUIRED: archived cleanup receipt exists.'
    } catch {
        if ($_.Exception.GetBaseException() -isnot [IO.FileNotFoundException]) { throw }
    }
}

function Read-LegacyServiceDescriptor {
    [LabDescriptorProbe]::Read()
}

function Assert-LegacyPreRecover {
    if ($name -cne $legacyServiceName -or $binary -cne $legacyImage) { throw 'LEGACY_ARTIFACT_TARGET_MISMATCH' }
    if (!$legacyVolumeId -or !$legacyFileId -or !$legacyRootFileId -or !$legacyPrivateFileId) {
        throw 'LEGACY_ARTIFACT_BINDING_INCOMPLETE'
    }
    Assert-LegacyServiceSnapshot
    $handles = [Collections.Generic.List[Ws01ReadOnlyNtfs]]::new()
    try {
        # Hold the parent directories and verify final paths before reading any artifacts.
        foreach ($path in @([IO.Path]::GetPathRoot($root),[IO.Path]::GetDirectoryName($root),$root,$private)) {
            $handles.Add([Ws01ReadOnlyNtfs]::new($path,$true))
        }
        $rootFile = $handles[2]
        $privateFile = $handles[3]
        if ($rootFile.Identity -cne ('{0}:{1}' -f $legacyVolumeId,$legacyRootFileId) -or
            $privateFile.Identity -cne ('{0}:{1}' -f $legacyVolumeId,$legacyPrivateFileId)) { throw 'Legacy directory identity mismatch.' }
        Assert-LegacyPreRecoverInventory
        foreach ($path in $binary,$journal,$probe) { $handles.Add([Ws01ReadOnlyNtfs]::new($path,$false)) }
        $exeFile = $handles[4]
        $journalFile = $handles[5]
        $probeFile = $handles[6]
        if ($exeFile.Identity -cne ('{0}:{1}' -f $legacyVolumeId,$legacyFileId) -or $exeFile.Size -ne 31232 -or
            $exeFile.Hash() -cne $LEGACY_INSTALLED_ARTIFACT_HASH) { throw 'Legacy EXE identity, size or hash mismatch.' }
        foreach ($h in $handles) {
            if ($h.Volume -cne $legacyVolumeId) { throw 'Unexpected legacy volume boundary.' }
        }
        try { $disk = $journalFile.ReadJournal() | ConvertFrom-Json -ErrorAction Stop }
        catch { throw 'MANUAL_RECOVERY_REQUIRED: invalid legacy journal.' }
        if ($disk.Schema -ne 2 -or $disk.Run -cne $legacyServiceName -or $disk.ServiceInstance -cne $legacyRegistration -or
            $disk.Stage -cne 'Configure' -or $disk.Root -cne $rootFile.Identity -or $disk.Private -cne $privateFile.Identity -or
            $disk.JournalId -cne $journalFile.Identity -or $disk.Corruption -or $disk.EvidencePublication -or
            $disk.CleanupPrepared -or $disk.EvidenceId -or $disk.Nonce -or !$disk.ServiceOriginal -or !$disk.ServiceExpected -or
            !$disk.Artifacts -or @($disk.Artifacts.PSObject.Properties).Count -ne 2 -or
            $disk.Artifacts.'IdentityLab.exe' -cne $exeFile.Identity -or $disk.Artifacts.'acl-probe.txt' -cne $probeFile.Identity -or
            $probeFile.Hash() -cne (Get-BytesHash $probeBytes)) { throw 'MANUAL_RECOVERY_REQUIRED: legacy receipt mismatch.' }
        # Schema 2 binds artifact IDs only. The EXE hash is independently bound above.
        $original = [Security.AccessControl.RawSecurityDescriptor]::new([string]$disk.ServiceOriginal)
        $expected = [Security.AccessControl.RawSecurityDescriptor]::new([string]$disk.ServiceExpected)
        $policy = [Security.AccessControl.RawSecurityDescriptor]::new(('O:SY'+$serviceSddl))
        if ($original.Owner -ne $system -or
            ![LabNative]::ServiceDescriptorsMatch($policy,$expected) -or
            ![LabNative]::ServiceDescriptorsMatch($policy,(Read-LegacyServiceDescriptor))) {
            throw 'Legacy service security descriptor mismatch.'
        }
        Assert-LegacyOrderedAcl ($rootFile.Descriptor()) $true 'ReadAndExecute' 'Root'
        Assert-LegacyOrderedAcl ($privateFile.Descriptor()) $true 'Modify' 'Private'
        Assert-LegacyOrderedAcl ($exeFile.Descriptor()) $false 'ReadAndExecute' 'EXE'
        Assert-LegacyOrderedAcl ($journalFile.Descriptor()) $false '' 'Journal'
        Assert-LegacyOrderedAcl ($probeFile.Descriptor()) $false '' 'Probe'
        Assert-LegacyPreRecoverInventory
        foreach ($h in $handles) { $h.VerifyUnchanged() }
        Assert-LegacyServiceSnapshot
    } finally {
        for ($i=$handles.Count-1;$i -ge 0;$i--) { $handles[$i].Dispose() }
    }
}

function Assert-NoLabAction {
    try { $existing = [Threading.Mutex]::OpenExisting('Global\WS01IdentityLab_9db427a1_admin') }
    catch [Threading.WaitHandleCannotBeOpenedException] { return }
    $existing.Dispose()
    throw 'Another lab action may be active.'
}

function Get-LegacyServiceSid {
    [Security.Principal.NTAccount]::new($account).Translate([Security.Principal.SecurityIdentifier])
}

function Invoke-PreRecover {
    try {
        Assert-NoLabAction
        [void][Reflection.Assembly]::Load((Get-ExecutorPayload))
        Import-LegacyReadOnlyHelpers
        $script:serviceSid = Get-LegacyServiceSid
        Assert-LegacyPreRecover
        Assert-NoLabAction
        [pscustomobject]@{ Status='RECOVER_READY'; Registration=$legacyRegistration }
    } catch {
        $message = $_.Exception.GetBaseException().Message
        $status = if ($message.StartsWith('MANUAL_RECOVERY_REQUIRED:')) { 'MANUAL_RECOVERY_REQUIRED' } else { 'RECOVER_BLOCKED' }
        [pscustomobject]@{ Status=$status; Reason=$message }
    }
}
