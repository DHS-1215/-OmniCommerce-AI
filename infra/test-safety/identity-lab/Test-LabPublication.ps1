param([Parameter(Mandatory)][string]$Assembly)
$ErrorActionPreference='Stop'
$asm=[Reflection.Assembly]::Load([IO.File]::ReadAllBytes($Assembly))
$base=Join-Path ([IO.Path]::GetTempPath()) ('ws01-publish-'+[Guid]::NewGuid().ToString('N'))
[void][IO.Directory]::CreateDirectory($base)
function Check($ok,$message) { if (!$ok) { throw $message } }
function Id($path) {
    $h=[LabNative]::Open($path,0x80,$false)
    try { [LabNative]::Identity($h,$false) } finally { $h.Dispose() }
}
function Hash($path) { (Get-FileHash -LiteralPath $path).Hash }
function Must-Fail([scriptblock]$operation,[string]$message='') {
    try { & $operation } catch {
        if ($message -and $_.Exception.GetBaseException().Message -cne $message) { throw }
        return
    }
    throw 'Expected rejection.'
}
function Write-Stage($path,$bytes,$cut) {
    $stream=[IO.FileStream]::new([string]$path,[IO.FileMode]::CreateNew,[IO.FileAccess]::Write,[IO.FileShare]::None,4096,[IO.FileOptions]::WriteThrough)
    try {
        $hook=[Action[string]]{ param($point) if ($cut -ceq $point) { throw "injected-$point" } }
        [LabNative]::WriteStaged($stream,$bytes,$hook)
    } finally { $stream.Dispose() }
}
try {
    $old=[Text.Encoding]::ASCII.GetBytes('original-committed-v1')
    $new=[Text.Encoding]::ASCII.GetBytes('complete-candidate-v2')
    $oldHash=[LabNative]::Hash($old)
    $newHash=[LabNative]::Hash($new)
    $count=0
    foreach ($kind in @('Journal','EXE','Evidence')) {
        foreach ($cut in @('CREATE','PARTIAL','BEFORE_FLUSH','AFTER_FLUSH','HASH','RENAME','VERIFIED','PUBLISHED')) {
            $path=Join-Path $base $kind
            $stage=$path+'.pending'
            $replace=$kind -ne 'EXE'
            if ($replace) { [IO.File]::WriteAllBytes($path,$old); $oldId=Id $path }
            try {
                switch ($cut) {
                    'CREATE' {
                        [IO.File]::WriteAllBytes($stage,$old)
                        Must-Fail { Write-Stage $stage $new '' }
                    }
                    { $_ -in @('PARTIAL','BEFORE_FLUSH','AFTER_FLUSH') } {
                        Must-Fail { Write-Stage $stage $new $cut } "injected-$cut"
                    }
                    default {
                        Write-Stage $stage $new ''
                        $newId=Id $stage
                        switch ($cut) {
                            'HASH' { Must-Fail {
                                if ($replace) { [LabNative]::ResumeReplace($stage,$path,$oldId,$oldHash,$newId,$oldHash,4096,$null) }
                                else { [LabNative]::CommitStage($stage,$path,$false,$oldHash,$newId,$null) }
                            } $(if ($replace) { 'INCOMPLETE_PUBLICATION_STAGE' } else { 'STAGED_CONTENT_OR_ID_CHANGED' }) }
                            'RENAME' {
                                if (!$replace) { [IO.File]::WriteAllBytes($path,$old); $oldId=Id $path }
                                $hold=[LabNative]::Open($path,0x80,$false)
                                try { Must-Fail {
                                    if ($replace) { [LabNative]::ResumeReplace($stage,$path,$oldId,$oldHash,$newId,$newHash,4096,$null) }
                                    else { [LabNative]::CommitStage($stage,$path,$false,$newHash,$newId,$null) }
                                } }
                                finally { $hold.Dispose() }
                            }
                            default {
                                $hook=[Action[string]]{ param($point) if ($cut -ceq $point) { throw "injected-$point" } }
                                Must-Fail {
                                    if ($replace) { [LabNative]::ResumeReplace($stage,$path,$oldId,$oldHash,$newId,$newHash,4096,$hook) }
                                    else { [LabNative]::CommitStage($stage,$path,$false,$newHash,$newId,$hook) }
                                } "injected-$cut"
                            }
                        }
                    }
                }
                if ($cut -eq 'PUBLISHED') {
                    Check (!(Test-Path -LiteralPath $stage)) 'Published stage still exists'
                    Check ((Hash $path) -ceq $newHash -and (Id $path) -ceq $newId) 'Published ID/hash mismatch'
                    if (!$replace) { [LabNative]::ResumeNew($stage,$path,$newHash,$newId) }
                    "$kind $cut PASS hash=$newHash id=$newId"
                } else {
                    if ($replace -or $cut -eq 'RENAME') {
                        Check ((Hash $path) -ceq $oldHash -and (Id $path) -ceq $oldId) 'Committed file changed before publish'
                    } else { Check (!(Test-Path -LiteralPath $path)) 'Uncommitted target exposed' }
                    if ($cut -eq 'PARTIAL') { Check ((Hash $stage) -cne $newHash) 'Partial candidate appeared complete' }
                    if ($cut -eq 'VERIFIED' -and !$replace) {
                        [LabNative]::ResumeNew($stage,$path,$newHash,$newId)
                        [LabNative]::ResumeNew($stage,$path,$newHash,$newId)
                        Check ((Hash $path) -ceq $newHash) 'Resume did not commit expected contents'
                    }
                    "$kind $cut PASS"
                }
                $count++
            } finally { [IO.File]::Delete($path); [IO.File]::Delete($stage) }
        }
    }
    "PUBLICATION_CASES=$count original_sha=$oldHash candidate_sha=$newHash"

    $sourceDir=Join-Path $base 'receipt-source'
    [void][IO.Directory]::CreateDirectory($sourceDir)
    $source=Join-Path $sourceDir 'phase.txt'
    $destination=Join-Path $base 'receipt-archive'
    try {
        foreach ($cut in @('BEFORE_MOVE','TARGET_PARTIAL','BOTH_PRESENT','TARGET_WRONG_ID',
                           'AFTER_MOVE','AFTER_VERIFY','AFTER_ROOT_DELETE')) {
            [IO.File]::WriteAllBytes($source,$old)
            $id=Id $source
            switch ($cut) {
                'BEFORE_MOVE' {
                    Check ((Hash $source) -ceq $oldHash -and !(Test-Path -LiteralPath $destination)) 'Source lost'
                }
                { $_ -in @('TARGET_PARTIAL','BOTH_PRESENT','TARGET_WRONG_ID') } {
                    $bytes=if ($_ -eq 'TARGET_PARTIAL') {[byte[]]@(1)} else {$old}
                    [IO.File]::WriteAllBytes($destination,$bytes)
                    $foreignId=Id $destination
                    Must-Fail { [LabNative]::ArchiveMove($source,$destination) }
                    $h=[LabNative]::Open($destination,0x80,$false)
                    try {
                        $both=$_ -ne 'TARGET_WRONG_ID'
                        $errorCode=if ($both) {'RECEIPT_SOURCE_AND_DESTINATION_PRESENT'} else {'RECEIPT_IDENTITY_CHANGED'}
                        Must-Fail { [LabNative]::VerifyReceipt($h,$id,$both) } $errorCode
                    } finally { $h.Dispose() }
                    Check ((Hash $source) -ceq $oldHash -and (Id $destination) -ceq $foreignId -and
                        (Hash $destination) -ceq [LabNative]::Hash($bytes)) 'Unknown destination or source was changed'
                }
                default {
                    [LabNative]::ArchiveMove($source,$destination)
                    if ($cut -eq 'AFTER_ROOT_DELETE') { [IO.Directory]::Delete($sourceDir) }
                    foreach ($retry in 1,2) {
                        $h=[LabNative]::Open($destination,0x80,$false)
                        try { [LabNative]::VerifyReceipt($h,$id,(Test-Path -LiteralPath $source)) }
                        finally { $h.Dispose() }
                        Check ((Hash $destination) -ceq $oldHash -and (Id $destination) -ceq $id) 'Receipt changed on re-entry'
                    }
                    if ($cut -eq 'AFTER_ROOT_DELETE') { [void][IO.Directory]::CreateDirectory($sourceDir) }
                }
            }
            "RECEIPT $cut PASS original_id=$id"
            [IO.File]::Delete($source)
            [IO.File]::Delete($destination)
        }
    } finally {
        [IO.File]::Delete($source)
        [IO.File]::Delete($destination)
        if ([IO.Directory]::Exists($sourceDir)) { [IO.Directory]::Delete($sourceDir) }
    }
} finally { [IO.Directory]::Delete($base) }
$serviceSource=Join-Path $PSScriptRoot 'Invoke-ElevatedLab.ps1'
$tokens=$null
$errors=$null
$ast=[Management.Automation.Language.Parser]::ParseFile($serviceSource,[ref]$tokens,[ref]$errors)
Check ($errors.Count -eq 0) 'Elevated script parse failed'
foreach ($functionName in @('Complete-ArchivedCleanup','Remove-LabFile','Get-LabId','Read-LabState','Assert-JournalData','Read-LabJson')) {
    $node=$ast.Find({param($n) $n -is [Management.Automation.Language.FunctionDefinitionAst] -and $n.Name -eq $functionName},$false)
    . ([scriptblock]::Create($node.Extent.Text))
}
# No SCM is contacted. ACL decisions are mocked, while directory enumeration,
# parsing, identity checks, and final deletion are production functions.
function Get-LabServiceHandle { return $null }
function Assert-Acl {}
$name='publication-test'
$LabStages=@('SERVICE_READY')
$caseRoot=Join-Path ([IO.Path]::GetTempPath()) ('ws01-archive-reentry-'+[Guid]::NewGuid().ToString('N'))
[void][IO.Directory]::CreateDirectory($caseRoot)
$root=Join-Path $caseRoot 'source'
$journal=Join-Path $root 'phase.txt'
$cleanupReceipt=Join-Path $caseRoot 'receipt'
$script:rootHandle=$null
try {
    foreach ($boundary in @('AfterMove','AfterValidation','AfterRootDeletion','BothPaths','UnknownContents','UnknownIdentity')) {
        [void][IO.Directory]::CreateDirectory($root)
        [IO.File]::WriteAllText($journal,'')
        $journalId=Id $journal
        $rootId=Get-LabId $root $true
        $record=@{ Schema=2; Run=$name; Root=$rootId; JournalId=$journalId; CleanupPrepared=$true
            Stage='SERVICE_READY'; Artifacts=@{ fixture='id' } }
        [IO.File]::WriteAllText($journal,($record | ConvertTo-Json -Compress))
        $hashBefore=Hash $journal
        Check ((Read-LabState).JournalId -ceq $journalId) 'Published journal could not be reopened'
        [LabNative]::ArchiveMove($journal,$cleanupReceipt)
        switch ($boundary) {
            'AfterValidation' {
                $heldReceipt=[LabNative]::Open($cleanupReceipt,0x80,$false)
                try { [LabNative]::VerifyReceipt($heldReceipt,$journalId,$false) } finally { $heldReceipt.Dispose() }
            }
            'AfterRootDeletion' { [IO.Directory]::Delete($root) }
            'BothPaths' { [IO.File]::WriteAllText($journal,'unexpected source') }
            'UnknownContents' { [IO.File]::WriteAllText($cleanupReceipt,'invalid JSON') }
            'UnknownIdentity' {
                $other=Join-Path $caseRoot 'different-object'
                [IO.File]::Copy($cleanupReceipt,$other)
                [IO.File]::Delete($cleanupReceipt)
                [IO.File]::Move($other,$cleanupReceipt)
            }
        }
        if ($boundary -in @('BothPaths','UnknownContents','UnknownIdentity')) {
            $before=Hash $cleanupReceipt
            Must-Fail { Complete-ArchivedCleanup }
            Check ((Hash $cleanupReceipt) -ceq $before -and [IO.Directory]::Exists($root)) 'Unknown receipt was consumed'
            if ([IO.File]::Exists($journal)) { [IO.File]::Delete($journal) }
            [IO.File]::Delete($cleanupReceipt)
            [IO.Directory]::Delete($root)
        } else {
            Check ((Hash $cleanupReceipt) -ceq $hashBefore -and (Id $cleanupReceipt) -ceq $journalId) 'Archive changed bytes or ID'
            Check (Complete-ArchivedCleanup) 'Recovery did not complete'
            Check (!(Complete-ArchivedCleanup)) 'Repeated cleanup was not a no-op'
            Check (!(Test-Path -LiteralPath $root) -and !(Test-Path -LiteralPath $cleanupReceipt)) 'Cleanup incomplete'
        }
        "PRODUCTION_REENTRY $boundary PASS receipt_sha=$hashBefore id=$journalId"
    }
} finally {
    if ([IO.File]::Exists($journal)) { [IO.File]::Delete($journal) }
    [IO.File]::Delete($cleanupReceipt)
    if ([IO.Directory]::Exists($root)) { [IO.Directory]::Delete($root) }
    [IO.Directory]::Delete($caseRoot)
}

$dp=Join-Path ([IO.Path]::GetTempPath()) ('ws01-evidence-reentry-'+[Guid]::NewGuid().ToString('N'))
[void][IO.Directory]::CreateDirectory($dp)
$record=Join-Path $dp 'evidence.bin'
$stage=$record+'.pending'
try {
    $testKey=$asm.GetType('IdentityLab',$true).GetMethod('TestKey',[Reflection.BindingFlags]'Static,NonPublic').CreateDelegate([Func[string,bool,string]])
    [IO.File]::WriteAllBytes($stage,[byte[]]@(1,2))
    $partialHash=Hash $stage
    Must-Fail { $testKey.Invoke($record,$true) } 'INVALID_PENDING_EVIDENCE'
    Check ((Hash $stage) -ceq $partialHash -and !(Test-Path -LiteralPath $record)) 'Invalid DPAPI stage was changed'
    [IO.File]::Delete($stage)
    Check ($testKey.Invoke($record,$true) -ceq 'KEY_CREATED_VERIFIED') 'DPAPI generation failed'
    $original=Hash $record
    $fileIdentity=Id $record
    [IO.File]::Move($record,$stage)
    Check ($testKey.Invoke($record,$true) -ceq 'ORIGINAL_KEY_RESTORED') 'Pending recovery failed'
    Check ($testKey.Invoke($record,$true) -ceq 'ORIGINAL_KEY_RESTORED') 'Repeated initial call changed key'
    Check ((Hash $record) -ceq $original -and (Id $record) -ceq $fileIdentity) 'DPAPI recovery changed bytes or ID'
    "DPAPI_PENDING PASS recovered_sha=$original id=$fileIdentity"
} finally {
    [IO.File]::Delete($record)
    [IO.File]::Delete($stage)
    [IO.Directory]::Delete($dp)
}
# Check the actual candidate EXE through the same no-overwrite publication path.
$exeDir=Join-Path ([IO.Path]::GetTempPath()) ('ws01-exe-publication-'+[Guid]::NewGuid().ToString('N'))
[void][IO.Directory]::CreateDirectory($exeDir)
$exe=Join-Path $exeDir 'IdentityLab.exe'
$stage=$exe+'.pending'
try {
    $payload=[IO.File]::ReadAllBytes($Assembly)
    $sha=Hash $Assembly
    Must-Fail { Write-Stage $stage $payload 'PARTIAL' } 'injected-PARTIAL'
    Check ((Hash $stage) -cne $sha -and !(Test-Path -LiteralPath $exe)) 'Partial EXE was accepted'
    [IO.File]::Delete($stage)
    Write-Stage $stage $payload ''
    $fileIdentity=Id $stage
    [LabNative]::ResumeNew($stage,$exe,$sha,$fileIdentity)
    [LabNative]::ResumeNew($stage,$exe,$sha,$fileIdentity)
    Check ((Hash $exe) -ceq $sha -and (Id $exe) -ceq $fileIdentity) 'Incorrect EXE target'
    "REAL_EXE PASS sha=$sha id=$fileIdentity"
} finally {
    [IO.File]::Delete($exe)
    [IO.File]::Delete($stage)
    [IO.Directory]::Delete($exeDir)
}
