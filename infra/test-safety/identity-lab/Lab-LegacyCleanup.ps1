# The protected sibling receipt preserves the original journal identity and digest
# before cleanup starts. Each flushed record authorizes exactly the following step.
$legacyCleanupSteps = @(
    'LEGACY_CLEANUP_INTENT','SERVICE_DELETE_INTENT','SERVICE_DELETE_PENDING','SERVICE_ABSENT_CONFIRMED',
    'EXE_DELETE_INTENT','EXE_ABSENT_CONFIRMED','ACL_PROBE_DELETE_INTENT','ACL_PROBE_ABSENT_CONFIRMED',
    'PRIVATE_DELETE_INTENT','PRIVATE_ABSENT_CONFIRMED','CLEANUP_PREPARED','RECEIPT_ARCHIVE_INTENT',
    'RECEIPT_ARCHIVED','JOURNAL_DELETE_INTENT','JOURNAL_ABSENT_CONFIRMED','ROOT_DELETE_INTENT',
    'ROOT_ABSENT_CONFIRMED','RECEIPT_DELETE_INTENT'
)
$legacyCompletion = $root + '.cleanup-completed'

function Test-LegacyEntry([string]$Path) {
    try { [void][IO.File]::GetAttributes($Path); return $true }
    catch {
        if ($_.Exception.GetBaseException() -is [IO.FileNotFoundException] -or
            $_.Exception.GetBaseException() -is [IO.DirectoryNotFoundException]) { return $false }
        throw
    }
}

function Get-LegacyBinding {
    [ordered]@{
        Schema=1; Run=$legacyServiceName; Registration=$legacyRegistration; Image=$legacyImage; InstallStage='Configure'
        ExeHash=$LEGACY_INSTALLED_ARTIFACT_HASH
        Exe=('{0}:{1}' -f $legacyVolumeId,$legacyFileId)
        Root=('{0}:{1}' -f $legacyVolumeId,$legacyRootFileId)
        Private=('{0}:{1}' -f $legacyVolumeId,$legacyPrivateFileId)
    }
}

function Assert-LegacyCleanupReceipt($Header) {
    foreach ($pair in (Get-LegacyBinding).GetEnumerator()) {
        if ($Header.($pair.Key) -cne $pair.Value) { throw 'MANUAL_RECOVERY_REQUIRED: cleanup receipt target mismatch.' }
    }
    $pattern = '^'+[regex]::Escape($legacyVolumeId)+':[0-9A-F]{16}$'
    if ($Header.Probe -cnotmatch $pattern -or $Header.Journal -cnotmatch $pattern -or
        $Header.JournalHash -cnotmatch '^[0-9A-F]{64}$') {
        throw 'MANUAL_RECOVERY_REQUIRED: cleanup receipt identity missing.'
    }
}

function Read-LegacyCleanupProgress([string]$Path) {
    Assert-Acl $Path $false ''
    $identity = Get-LabId $Path $false
    if (!$identity.StartsWith($legacyVolumeId+':',[StringComparison]::Ordinal)) {
        throw 'MANUAL_RECOVERY_REQUIRED: cleanup receipt volume mismatch.'
    }
    $handle = [LabNative]::Open($Path,2147483648L,$false)
    try {
        if ([LabNative]::Identity($handle,$false) -cne $identity) { throw 'Cleanup receipt changed.' }
        $stream = [IO.FileStream]::new($handle,[IO.FileAccess]::Read)
        try {
            if ($stream.Length -eq 0 -or $stream.Length -gt 16384) { throw 'MANUAL_RECOVERY_REQUIRED: incomplete cleanup receipt.' }
            $reader = [IO.StreamReader]::new($stream,[Text.UTF8Encoding]::new($false,$true),$false,1024,$true)
            try { $data = $reader.ReadToEnd() } finally { $reader.Dispose() }
            $records = $data.Split([char]10)
            if ($records.Count -lt 3 -or $records[-1] -ne '' -or $records.Count -gt ($legacyCleanupSteps.Count+2)) {
                throw 'MANUAL_RECOVERY_REQUIRED: interrupted or invalid cleanup record.'
            }
            try { $header = $records[0] | ConvertFrom-Json -ErrorAction Stop }
            catch { throw 'MANUAL_RECOVERY_REQUIRED: malformed cleanup receipt.' }
            Assert-LegacyCleanupReceipt $header
            for ($i=1; $i -lt $records.Count-1; $i++) {
                if ($records[$i] -cne $legacyCleanupSteps[$i-1]) {
                    throw 'MANUAL_RECOVERY_REQUIRED: non-monotonic cleanup record.'
                }
            }
            [pscustomobject]@{ Header=$header; Identity=$identity; Step=$records.Count-3 }
        } finally { $stream.Dispose() }
    } finally { $handle.Dispose() }
}

function Add-LegacyReceiptLine([string]$Path,[string]$Id,[string]$Prefix,[string]$Next) {
    $handle = [LabNative]::Open($Path,3221225472L,$false)
    try {
        if ([LabNative]::Identity($handle,$false) -cne $Id) { throw 'Cleanup receipt replaced.' }
        $stream = [IO.FileStream]::new($handle,[IO.FileAccess]::ReadWrite)
        try {
            $reader = [IO.StreamReader]::new($stream,[Text.UTF8Encoding]::new($false,$true),$false,1024,$true)
            try { $actual = $reader.ReadToEnd() } finally { $reader.Dispose() }
            if ($actual -cne $prefix) { throw 'Cleanup receipt content changed.' }
            [void]$stream.Seek(0,[IO.SeekOrigin]::End)
            $bytes = [Text.Encoding]::UTF8.GetBytes($Next+[char]10)
            $stream.Write($bytes,0,$bytes.Length)
            $stream.Flush($true)
        } finally { $stream.Dispose() }
    } finally { $handle.Dispose() }
}

function Add-LegacyCleanupStep($Progress,[string]$Next) {
    $index = $Progress.Step+1
    if ($index -ge $legacyCleanupSteps.Count -or $Next -cne $legacyCleanupSteps[$index]) { throw 'Invalid cleanup transition.' }
    $current = Read-LegacyCleanupProgress $cleanupReceipt
    if ($current.Identity -cne $Progress.Identity -or $current.Step -ne $Progress.Step) { throw 'Cleanup progress changed.' }
    $prefix = ($Progress.Header | ConvertTo-Json -Compress) + [char]10 +
        (($legacyCleanupSteps[0..$Progress.Step] -join [char]10) + [char]10)
    Add-LegacyReceiptLine $cleanupReceipt $Progress.Identity $prefix $Next
    $Progress.Step = $index
}

function Get-LegacyCleanupScmState {
    try { $svc = Get-LabServiceHandle }
    catch {
        $errorCode = $_.Exception.GetBaseException()
        if ($errorCode -is [ComponentModel.Win32Exception] -and $errorCode.NativeErrorCode -eq 1072) { return 'Pending' }
        throw
    }
    if (!$svc) { return 'Absent' } # Get-LabServiceHandle only maps Win32 1060 to absence.
    $svc.Verify($legacyImage,('NT SERVICE\'+$legacyServiceName),$true,('O:SY'+$serviceSddl),$legacyRegistration)
    if ($svc.State() -ne 1) { throw 'MANUAL_RECOVERY_REQUIRED: legacy service is not stopped.' }
    return 'Present'
}

function Remove-VerifiedLegacyService {
    $svc = Get-LabServiceHandle
    try { $svc.Delete() }
    catch {
        $cause = $_.Exception.GetBaseException()
        if ($cause -isnot [ComponentModel.Win32Exception] -or $cause.NativeErrorCode -ne 1072) { throw }
    }
    # Release the pinned handle before querying for the SCM tombstone.
    $svc.Dispose()
    $script:serviceHandle = $null
}

function Get-LegacyCleanupObjects($Header) {
    @(
        @{ Path=$binary; Id=$Header.Exe; Hash=$Header.ExeHash; Rights='ReadAndExecute'; Directory=$false; Intent=4; Absent=5 }
        @{ Path=$probe; Id=$Header.Probe; Hash=(Get-BytesHash $probeBytes); Rights=''; Directory=$false; Intent=6; Absent=7 }
        @{ Path=$private; Id=$Header.Private; Rights='Modify'; Directory=$true; Intent=8; Absent=9 }
        @{ Path=$journal; Id=$Header.Journal; Hash=$Header.JournalHash; Rights=''; Directory=$false; Intent=13; Absent=14 }
        @{ Path=$root; Id=$Header.Root; Rights='ReadAndExecute'; Directory=$true; Intent=15; Absent=16 }
    )
}

function Assert-LegacyCleanupObject($Object) {
    $handle = [Ws01ReadOnlyNtfs]::new($Object.Path,$Object.Directory)
    try {
        Assert-LegacyOrderedAcl ($handle.Descriptor()) $Object.Directory $Object.Rights $Object.Path
        if ($handle.Identity -cne $Object.Id -or ($Object.Hash -and $handle.Hash() -cne $Object.Hash)) {
            throw 'MANUAL_RECOVERY_REQUIRED: cleanup object identity or hash mismatch.'
        }
        $handle.VerifyUnchanged()
    } finally { $handle.Dispose() }
}

function Assert-LegacyCleanupProgress($Progress,$Objects) {
    $state = Get-LegacyCleanupScmState
    if (($Progress.Step -eq 0 -and $state -cne 'Present') -or
        ($Progress.Step -eq 2 -and $state -eq 'Present') -or
        ($Progress.Step -ge 3 -and $state -cne 'Absent')) {
        throw 'MANUAL_RECOVERY_REQUIRED: SCM state contradicts cleanup intent.'
    }
    foreach ($object in $Objects) {
        if (Test-LegacyEntry $object.Path) {
            if ($Progress.Step -ge $object.Absent) { throw 'MANUAL_RECOVERY_REQUIRED: deleted object reappeared.' }
            Assert-LegacyCleanupObject $object
        } elseif ($Progress.Step -lt $object.Intent) {
            throw 'MANUAL_RECOVERY_REQUIRED: object absent before deletion intent.'
        }
    }
    if (Test-LegacyEntry $root) {
        $allowed = [string[]]@('IdentityLab.exe','acl-probe.txt','private','phase.txt')
        foreach ($item in Get-ChildItem -LiteralPath $root -Force -ErrorAction Stop) {
            if ($item.Name -cnotin $allowed) { throw 'MANUAL_RECOVERY_REQUIRED: unknown cleanup inventory entry.' }
        }
    }
    if ((Test-LegacyEntry $private) -and @(Get-ChildItem -LiteralPath $private -Force -ErrorAction Stop).Count) {
        throw 'MANUAL_RECOVERY_REQUIRED: unexpected private inventory.'
    }
    return $state
}

function Remove-LegacyCleanupObject($Object) {
    if (!(Test-LegacyEntry $Object.Path)) { return }
    Assert-LegacyCleanupObject $Object
    if ($Object.Directory) {
        if (@(Get-ChildItem -LiteralPath $Object.Path -Force -ErrorAction Stop).Count) {
            throw 'MANUAL_RECOVERY_REQUIRED: cleanup directory is not empty.'
        }
        if ($Object.Path -ceq $private -and $script:privateHandle) { $script:privateHandle.Dispose(); $script:privateHandle=$null }
        if ($Object.Path -ceq $root -and $script:rootHandle) { $script:rootHandle.Dispose(); $script:rootHandle=$null }
    }
    [LabNative]::DeletePath($Object.Path,$Object.Directory,$Object.Id)
    if (Test-LegacyEntry $Object.Path) { throw 'MANUAL_RECOVERY_REQUIRED: deleted path still present.' }
}

function Complete-LegacyCleanup {
    Assert-Acl $legacyCompletion $false ''
    $terminalId = Get-LabId $legacyCompletion $false
    $file = [Ws01ReadOnlyNtfs]::new($legacyCompletion,$false)
    try {
        if ($file.Identity -cne $terminalId) { throw 'Terminal receipt replaced.' }
        $lines = $file.ReadJournal().Split([char]10)
    } finally { $file.Dispose() }
    $completed = $lines.Count -eq 3 -and $lines[1] -ceq 'CLEANUP_COMPLETED' -and $lines[2] -ceq ''
    if (!$completed -and !($lines.Count -eq 2 -and $lines[1] -ceq '')) {
        throw 'MANUAL_RECOVERY_REQUIRED: incomplete terminal receipt.'
    }
    try { $terminal = $lines[0] | ConvertFrom-Json -ErrorAction Stop }
    catch { throw 'MANUAL_RECOVERY_REQUIRED: invalid terminal receipt.' }
    Assert-LegacyCleanupReceipt $terminal.Binding
    $pattern = '^'+[regex]::Escape($legacyVolumeId)+':[0-9A-F]{16}$'
    if ($terminal.Step -cne 'RECEIPT_DELETE_INTENT' -or $terminalId -cnotmatch $pattern -or
        $terminal.ReceiptId -cnotmatch $pattern -or (Test-LegacyEntry $root) -or (Get-LegacyCleanupScmState) -cne 'Absent') {
        throw 'MANUAL_RECOVERY_REQUIRED: terminal cleanup evidence is inconsistent.'
    }
    if (Test-LegacyEntry $cleanupReceipt) {
        if ($completed) { throw 'MANUAL_RECOVERY_REQUIRED: deleted receipt reappeared.' }
        $pending = Read-LegacyCleanupProgress $cleanupReceipt
        if ($pending.Identity -cne $terminal.ReceiptId -or $pending.Step -ne $legacyCleanupSteps.Count-1 -or
            ($pending.Header | ConvertTo-Json -Compress) -cne ($terminal.Binding | ConvertTo-Json -Compress)) {
            throw 'MANUAL_RECOVERY_REQUIRED: terminal receipt deletion is not authorized.'
        }
        [LabNative]::DeletePath($cleanupReceipt,$false,$terminal.ReceiptId)
    }
    if (Test-LegacyEntry $cleanupReceipt) { throw 'Cleanup receipt absence is unconfirmed.' }
    if (!$completed) { Add-LegacyReceiptLine $legacyCompletion $terminalId ($lines[0]+[char]10) 'CLEANUP_COMPLETED' }
    'CLEANUP_COMPLETED'
}

function Invoke-FixedLegacyCleanup {
    if ($name -cne $legacyServiceName -or $binary -cne $legacyImage) { throw 'LEGACY_ARTIFACT_TARGET_MISMATCH' }
    if ($legacyRegistration -cnotmatch '^[0-9a-f]{32}$' -or $legacyVolumeId -cnotmatch '^[0-9A-F]{8}$' -or
        @($legacyFileId,$legacyRootFileId,$legacyPrivateFileId | Where-Object { $_ -cnotmatch '^[0-9A-F]{16}$' }).Count) {
        throw 'LEGACY_ARTIFACT_BINDING_INCOMPLETE'
    }
    if (Test-LegacyEntry $legacyCompletion) { Complete-LegacyCleanup; return }
    if (!(Test-LegacyEntry $cleanupReceipt)) {
        Assert-LegacyPreRecover
        $disk = Read-LabState
        Assert-LegacyArtifactBinding $disk $binary
        if ((Get-LegacyCleanupScmState) -cne 'Present') { throw 'Legacy service is absent before cleanup intent.' }
        $header = Get-LegacyBinding
        $header.Probe = $disk.Artifacts.'acl-probe.txt'
        $header.Journal = $disk.JournalId
        $header.JournalHash = [LabNative]::FileHash($journal,$disk.JournalId,65536)
        Assert-LegacyCleanupReceipt ([pscustomobject]$header)
        $initial = ($header | ConvertTo-Json -Compress)+[char]10+$legacyCleanupSteps[0]+[char]10
        Write-NewBytes $cleanupReceipt ([Text.Encoding]::UTF8.GetBytes($initial)) ''
    }
    $progress = Read-LegacyCleanupProgress $cleanupReceipt
    $objects = Get-LegacyCleanupObjects $progress.Header
    try {
        while ($true) {
            $state = Assert-LegacyCleanupProgress $progress $objects
            $stage = $legacyCleanupSteps[$progress.Step]
            switch ($stage) {
                'SERVICE_DELETE_INTENT' {
                    if ($state -eq 'Present') { Remove-VerifiedLegacyService }
                }
                'SERVICE_DELETE_PENDING' {
                    if ($state -ne 'Absent') { throw 'SERVICE_DELETE_PENDING: waiting for SCM error 1060.' }
                }
                'RECEIPT_DELETE_INTENT' {
                    $terminal = [ordered]@{ Step='RECEIPT_DELETE_INTENT'; ReceiptId=$progress.Identity; Binding=$progress.Header }
                    $record = ($terminal | ConvertTo-Json -Compress -Depth 5)+[char]10
                    Write-NewBytes $legacyCompletion ([Text.Encoding]::UTF8.GetBytes($record)) ''
                    Complete-LegacyCleanup
                    return
                }
            }
            foreach ($object in $objects) {
                if ($progress.Step -eq $object.Intent) { Remove-LegacyCleanupObject $object }
            }
            Add-LegacyCleanupStep $progress $legacyCleanupSteps[$progress.Step+1]
        }
    } catch {
        $_.Exception.Data['LegacyCleanupStage'] = $legacyCleanupSteps[$progress.Step]
        Write-Warning ('Legacy cleanup stopped at committed stage '+$legacyCleanupSteps[$progress.Step])
        throw
    }
}
