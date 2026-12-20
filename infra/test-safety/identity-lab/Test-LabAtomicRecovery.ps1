param([Parameter(Mandatory)][string]$Assembly,[string]$Fixture,[string]$Operation,[string]$Cut)
$ErrorActionPreference='Stop'
$asm=[Reflection.Assembly]::Load([IO.File]::ReadAllBytes($Assembly))
$tokens=$null
$errors=$null
$ast=[Management.Automation.Language.Parser]::ParseFile(
    (Join-Path $PSScriptRoot 'Invoke-ElevatedLab.ps1'),[ref]$tokens,[ref]$errors)
if ($errors.Count) { throw 'Elevated script does not parse.' }
foreach ($functionName in @('Get-BytesHash','Get-LabId','Read-LabJson','Assert-JournalData',
    'New-PublicationReceipt','Write-PublicationStage','Assert-PublicationReceipt','Resume-JournalPublication',
    'Save-LabState','Read-LabState','Reset-IncompleteRestoration','Resume-EvidencePublication','Write-BoundEvidence','Recover-LabPublications',
    'Restore-LabEvidence','Set-CorruptionStage')) {
    $node=$ast.Find({param($n) $n -is [Management.Automation.Language.FunctionDefinitionAst] -and
        $n.Name -eq $functionName},$false)
    if (!$node) { throw "Missing function $functionName" }
    . ([scriptblock]::Create($node.Extent.Text))
}
$originalStage=(Get-Command Write-PublicationStage).ScriptBlock
$originalResume=(Get-Command Resume-EvidencePublication).ScriptBlock

function Assert-Acl {}
function Assert-EvidenceAcl {}
function Assert-LabService { [void](Get-LabServiceHandle) }
function Assert-CompleteInstallation { $script:state=Read-LabState }
function Get-LabServiceHandle {
    $fake=[pscustomobject]@{}
    $fake | Add-Member ScriptMethod Stop {}
    $script:serviceHandle=$fake
    $fake
}
function Start-Lab([string[]]$Arguments) {
    if ($Arguments.Count -ne 3 -or $Arguments[0] -cne 'restore' -or $Arguments[1] -cne $script:state.Nonce) { throw 'Wrong fake restoration startup mode.' }
    if ((Get-FileHash -LiteralPath $record).Hash -cne $script:state.OriginalHash) {
        throw 'Fake Start did not receive the original evidence.'
    }
    if ($Cut -eq 'Start') { throw 'INJECTED_Start' }
    $verify=[Reflection.Assembly]::Load([IO.File]::ReadAllBytes($Assembly)).GetType('IdentityLab',$true).
        GetMethod('VerifyRestoration',[Reflection.BindingFlags]'Static,NonPublic').CreateDelegate([Action[string,string]])
    $verify.Invoke($record,$Arguments[2])
}
function Remove-LabFile($Path,$Id,$Directory) {
    if ($Cut -eq 'AfterJournalPublish' -and $Path.EndsWith('.publication')) { throw 'INJECTED_AfterJournalPublish' }
    $h=[LabNative]::Open($Path,0x10080,$Directory)
    try { [LabNative]::Delete($h,$Directory,$Id) } finally { $h.Dispose() }
}
function Write-NewBytes($Path,[byte[]]$Bytes,$Rights) {
    if ($Cut -eq 'Create' -and $Path.EndsWith('.replacement')) { throw 'INJECTED_Create' }
    $file=[IO.File]::Open($Path,'CreateNew','Write','None')
    try { [LabNative]::WriteStaged($file,$Bytes,$null) } finally { $file.Dispose() }
}
function Write-PublicationStage($Receipt,[byte[]]$Bytes) {
    $isJournal=$Receipt.Purpose -eq 'Journal'
    if (($isJournal -and $Operation -eq 'Journal') -or (!$isJournal -and $Operation -in @('Damage','Restore'))) {
        switch ($Cut) {
            'Empty' { throw 'INJECTED_Empty' }
            'Partial' {
                $file=[IO.File]::Open($Receipt.Stage,'Open','Write','None')
                try { $file.Write($Bytes,0,[Math]::Floor($Bytes.Length/2)); $file.Flush($true) } finally { $file.Dispose() }
                throw 'INJECTED_Partial'
            }
            'BadDigest' {
                $copy=[byte[]]$Bytes.Clone()
                $copy[0]=$copy[0] -bxor 1
                & $originalStage $Receipt $copy
                return
            }
            'AfterFlush' {
                & $originalStage $Receipt $Bytes
                [Environment]::Exit(2)
            }
            'AfterVerify' {
                & $originalStage $Receipt $Bytes
                if ([LabNative]::FileHash($Receipt.Stage,$Receipt.NextId,65536) -cne $Receipt.NextHash) { throw 'Fixture hash mismatch.' }
                throw 'INJECTED_AfterVerify'
            }
            'AfterReplace' {
                & $originalStage $Receipt $Bytes
                [LabNative]::ResumeReplace($Receipt.Stage,$Receipt.Target,$Receipt.PreviousId,$Receipt.PreviousHash,
                    $Receipt.NextId,$Receipt.NextHash,65536,$null)
                [Environment]::Exit(2)
            }
        }
    }
    & $originalStage $Receipt $Bytes
}
function Check($Condition,[string]$Message) { if (!$Condition) { throw $Message } }
function Hash($Path) { (Get-FileHash -LiteralPath $Path).Hash }

if ($Operation) {
    # Child accepts only a disposable folder directly under this user's temp.
    $root=[IO.Path]::GetFullPath($Fixture)
    if ([IO.Path]::GetDirectoryName($root) -ine [IO.Path]::GetFullPath([IO.Path]::GetTempPath()).TrimEnd('\') -or
        [IO.Path]::GetFileName($root) -cnotmatch '^ws01-fix004-[0-9a-f]{32}$') { throw 'Unexpected fixture scope.' }
    $name='fix004-fixture'
    $journal=Join-Path $root 'phase.txt'
    $private=$root
    $record=Join-Path $root 'evidence.bin'
    $backup=Join-Path $root 'evidence.original'
    $LabStages=@('Root','SERVICE_READY')
    try {
        switch ($Operation) {
            'Initialize' {
                $testKey=[Reflection.Assembly]::Load([IO.File]::ReadAllBytes($Assembly)).GetType('IdentityLab',$true).
                    GetMethod('TestKey',[Reflection.BindingFlags]'Static,NonPublic').CreateDelegate([Func[string,bool,string]])
                Check ($testKey.Invoke($record,$true) -ceq 'KEY_CREATED_VERIFIED') 'DPAPI initial fixture failed'
                [IO.File]::Copy($record,$backup)
                $damaged=[IO.File]::ReadAllBytes($backup)
                $damaged[$damaged.Length-1]=$damaged[$damaged.Length-1] -bxor 1
                $script:state=[pscustomobject]@{
                    Schema=2; Run=$name; Root=(Get-LabId $root $true); Private=(Get-LabId $root $true)
                    Stage='SERVICE_READY'; Corruption='BACKUP_COMMITTED'; Nonce=('1'*32); EvidenceId=(Get-LabId $record $false)
                    OriginalHash=(Hash $backup); DamageHash=(Get-BytesHash $damaged)
                    Artifacts=[pscustomobject]@{'evidence.original'=(Get-LabId $backup $false)}
                }
                Save-LabState
            }
            'Journal' {
                $script:state=Read-LabState
                $script:state.Corruption='CORRUPTION_INTENT'
                Save-LabState
            }
            'NoReceipt' {
                [IO.File]::WriteAllBytes(($journal+'.pending'),[byte[]]@(1,2))
            }
            'AlterReceipt' {
                $ticket=$journal+'.publication'
                $data=Get-Content -LiteralPath $ticket -Raw | ConvertFrom-Json
                switch ($Cut) {
                    'WrongId' { $data.NextId='00000000:0000000000000001' }
                    'WrongHash' { $data.NextHash='A'*64 }
                    'WrongTarget' { $data.Target=$record }
                    default { $data.Run='other-run' }
                }
                [IO.File]::WriteAllText($ticket,($data | ConvertTo-Json -Compress))
            }
            'Damage' {
                $script:state=Read-LabState
                Set-CorruptionStage 'CORRUPTION_INTENT'
                $bytes=[IO.File]::ReadAllBytes($backup)
                $bytes[$bytes.Length-1]=$bytes[$bytes.Length-1] -bxor 1
                Write-BoundEvidence $bytes @($script:state.OriginalHash)
            }
            'RecoverJournal' { Resume-JournalPublication }
            'RecoverEvidence' { Recover-LabPublications }
            'Restore' {
                Recover-LabPublications
                Restore-LabEvidence
            }
            'VerifyOriginal' {
                $type=$asm.GetType('IdentityLab',$true)
                $method=$type.GetMethod('TestKey',[Reflection.BindingFlags]'Static,NonPublic')
                $testKey=$method.CreateDelegate([Func[string,bool,string]])
                Check ($testKey.Invoke($record,$false) -ceq 'ORIGINAL_KEY_RESTORED') 'DPAPI restored fixture did not decrypt'
            }
            default { throw 'Unknown worker operation.' }
        }
        'RESULT=PASS'
        exit 0
    } catch {
        $message=$_.Exception.GetBaseException().Message
        if ($message -match '\bINJECTED_[A-Za-z]+\b') { "RESULT=$message"; exit 2 }
        "RESULT=REFUSED $message $($_.ScriptStackTrace)"
        exit 3
    }
}

$hostExe='C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe'
function Run-Worker($Action,$Failure='',$Expected=0) {
    $argList=@('-NoProfile','-File',$PSCommandPath,'-Assembly',$Assembly,'-Fixture',$testRoot,'-Operation',$Action)
    if ($Failure) { $argList+=@('-Cut',$Failure) }
    $output=& $hostExe @argList
    if ($LASTEXITCODE -ne $Expected) { throw "Unexpected worker outcome $Action $Failure ($LASTEXITCODE): $output" }
    $output
}
function New-Fixture {
    $script:testRoot=Join-Path ([IO.Path]::GetTempPath()) ('ws01-fix004-'+[Guid]::NewGuid().ToString('N'))
    [void][IO.Directory]::CreateDirectory($testRoot)
    $script:record=Join-Path $testRoot 'evidence.bin'
    $script:backup=Join-Path $testRoot 'evidence.original'
    $script:journal=Join-Path $testRoot 'phase.txt'
    [void](Run-Worker Initialize)
}
function Remove-Fixture {
    foreach($entry in Get-ChildItem -LiteralPath $testRoot -Force) {
        if ($entry.PSIsContainer -or ($entry.Attributes -band [IO.FileAttributes]::ReparsePoint)) { throw 'Unexpected test remnant.' }
        [IO.File]::Delete($entry.FullName)
    }
    [IO.Directory]::Delete($testRoot)
}
foreach($point in @('Empty','Partial','AfterFlush','AfterVerify','AfterReplace','AfterJournalPublish','NoReceipt','WrongRun','WrongId','WrongHash','WrongTarget')) {
    New-Fixture
    try {
        $old=Hash $journal
        $oldId=Get-LabId $journal $false
        if ($point -eq 'NoReceipt') { [void](Run-Worker NoReceipt) }
        elseif ($point -in @('WrongRun','WrongId','WrongHash','WrongTarget')) {
            [void](Run-Worker Journal AfterFlush 2)
            [void](Run-Worker AlterReceipt $point)
        } else { [void](Run-Worker Journal $point 2) }
        $expected=if($point -in @('Empty','Partial','NoReceipt','WrongRun','WrongId','WrongHash','WrongTarget')) {3} else {0}
        if ($expected -eq 3) {
            [void](Run-Worker RecoverJournal '' 3)
            [void](Run-Worker RecoverJournal '' 3)
            Check ((Hash $journal) -ceq $old -and (Get-LabId $journal $false) -ceq $oldId) 'Rejected stage changed old journal.'
        } else {
            if ($point -in @('AfterFlush','AfterVerify')) { Check ((Hash $journal) -ceq $old) 'Journal changed before commit.' }
            # A second recovery process may itself be interrupted after replacement.
            [void](Run-Worker RecoverJournal AfterJournalPublish 2)
            [void](Run-Worker RecoverJournal)
            $hash=Hash $journal
            $id=Get-LabId $journal $false
            [void](Run-Worker RecoverJournal)
            Check ((Hash $journal) -ceq $hash -and (Get-LabId $journal $false) -ceq $id) 'Repeated recovery changed the journal.'
        }
        "A $point PASS old_sha=$old current_sha=$(Hash $journal) id=$(Get-LabId $journal $false)"
    } finally { Remove-Fixture }
}
foreach($point in @('Create','Partial','BadDigest','AfterFlush','AfterVerify','AfterReplace','BeforeObservation','RestorePartial',
                    'RestoreAfterFlush','RestoreAfterReplace','RestoreBeforeVerify','BackupMissing','BackupWrongHash')) {
    New-Fixture
    try {
        $original=Hash $record
        $oldId=Get-LabId $record $false
        if ($point -in @('Create','Partial','BadDigest','AfterFlush','AfterVerify','AfterReplace')) {
            $exit=if ($point -eq 'BadDigest') {3} else {2}
            [void](Run-Worker Damage $point $exit)
            if ($point -in @('Create','Partial','BadDigest')) {
                $expected=if ($point -eq 'Create') {0} else {3}
                [void](Run-Worker RecoverEvidence '' $expected)
                Check ((Hash $record) -ceq $original -and (Get-LabId $record $false) -ceq $oldId) 'Failure changed original evidence.'
            } else {
                [void](Run-Worker RecoverEvidence)
                [void](Run-Worker Restore)
                [void](Run-Worker VerifyOriginal)
                Check ((Hash $record) -ceq $original -and (Get-LabId $record $false) -cne $oldId) 'Restore did not publish original bytes with a new ID.'
            }
        } else {
            [void](Run-Worker Damage)
            $damaged=Hash $record
            $damagedId=Get-LabId $record $false
            switch ($point) {
                'BackupMissing' { [IO.File]::Delete($backup) }
                'BackupWrongHash' { [IO.File]::WriteAllText($backup,'bad') }
                'RestorePartial' { [void](Run-Worker Restore Partial 2) }
                'RestoreAfterFlush' { [void](Run-Worker Restore AfterFlush 2) }
                'RestoreAfterReplace' { [void](Run-Worker Restore AfterReplace 2) }
                'RestoreBeforeVerify' { [void](Run-Worker Restore Start 2) }
            }
            if ($point -in @('BackupMissing','BackupWrongHash')) {
                [void](Run-Worker Restore '' 3)
                Check ((Hash $record) -ceq $damaged -and (Get-LabId $record $false) -ceq $damagedId) 'Rejected restore altered evidence.'
            } else {
                [void](Run-Worker Restore)
                [void](Run-Worker VerifyOriginal)
                $recoveredId=Get-LabId $record $false
                [void](Run-Worker Restore)
                Check ((Hash $record) -ceq $original -and $recoveredId -cne $damagedId -and
                    (Get-LabId $record $false) -ceq $recoveredId) 'Restore failed or repeated publication.'
            }
        }
        "C $point PASS original_sha=$original final_sha=$(Hash $record) original_id=$oldId final_id=$(Get-LabId $record $false)"
    } finally { Remove-Fixture }
}
'ATOMIC_RECOVERY_CASES=24'
