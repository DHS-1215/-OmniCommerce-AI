param(
    [Parameter(Mandatory)][string]$Assembly,
    [Parameter(Mandatory)][string]$LegacyAssembly,
    [string]$Fixture,
    [string]$Cut
)
$ErrorActionPreference = 'Stop'
[void][Reflection.Assembly]::Load([IO.File]::ReadAllBytes($Assembly))
$native = 'C:\Users\2534\AppData\Local\Temp\WS01-LegacyNtfs-Forensic-Fix008\Ws01ReadOnlyNtfs.dll'
if ((Get-FileHash -LiteralPath $native).Hash -cne '6447268443F7DE731E08E6332625CE951F7CE9274505D34E686ADF7DC75D5D85') {
    throw 'Test NTFS helper mismatch.'
}
[void][Reflection.Assembly]::Load([IO.File]::ReadAllBytes($native))
$tokens=$null; $errors=$null
$ast=[Management.Automation.Language.Parser]::ParseFile((Join-Path $PSScriptRoot 'Invoke-ElevatedLab.ps1'),[ref]$tokens,[ref]$errors)
if ($errors) { throw ($errors | Out-String) }
foreach ($fn in 'Get-BytesHash','Get-LabId','Read-LabJson','Get-ExecutorPayload','Invoke-LabRecovery','Assert-LegacyArtifactBinding') {
    $node=$ast.Find({param($x) $x -is [Management.Automation.Language.FunctionDefinitionAst] -and $x.Name -ceq $fn},$false)
    . ([scriptblock]::Create($node.Extent.Text))
}
$name='WS01IdentityLab_9db427a1'; $legacyServiceName=$name
$legacyRegistration='0dd5bc676f314d46a806ae040ec7aa2a'
$LEGACY_INSTALLED_ARTIFACT_HASH='63B613E3FBB505F7FB1FC401A5D436F042763E674F2501956E405B131AD53787'
$RECOVERY_EXECUTOR_HASH='75FA3F2168F546E44D972E51B6D16739CCF66D35EEEE7EF00B75C2428163F4ED'
$probeBytes=[Text.Encoding]::ASCII.GetBytes('identity-lab-acl-probe-v1')
$Action='Recover'
function Set-FixturePaths($Case) {
    $script:root=Join-Path $Case 'lab'
    $script:private=Join-Path $root 'private'
    $script:binary=Join-Path $root 'IdentityLab.exe'
    $script:legacyImage=$binary
    $script:probe=Join-Path $root 'acl-probe.txt'
    $script:journal=Join-Path $root 'phase.txt'
    $script:cleanupReceipt=$root+'.cleanup-receipt'
    $script:legacyCompletion=$root+'.cleanup-completed'
    $script:scm=Join-Path $Case 'scm.json'
}
function Get-MockScm { Get-Content -LiteralPath $scm -Raw | ConvertFrom-Json }
function Set-MockScm($State,$Registration=$legacyRegistration,[int]$Deletes=0) {
    [IO.File]::WriteAllText($scm,(@{State=$State; Registration=$Registration; Deletes=$Deletes} | ConvertTo-Json -Compress))
}
function Stop-TestProcess {
    [Diagnostics.Process]::GetCurrentProcess().Kill()
    throw 'Abrupt termination did not occur.'
}

if ($Fixture) {
    Set-FixturePaths $Fixture
    $config=Get-Content -LiteralPath (Join-Path $Fixture 'binding.json') -Raw | ConvertFrom-Json
    $legacyVolumeId=$config.Volume; $legacyFileId=$config.Exe
    $legacyRootFileId=$config.Root; $legacyPrivateFileId=$config.Private
    $source=$Assembly
    if ($Cut -eq 'wrong-name') { $name='OtherService' }
    if ($Cut -eq 'wrong-image') { $legacyImage=Join-Path $Fixture 'other.exe' }
    if ($Cut -eq 'wrong-volume') { $legacyVolumeId='DEADBEEF' }
    if ($Cut -eq 'wrong-root-id') { $legacyRootFileId='0000000000000001' }
    if ($Cut -eq 'wrong-exe-id') { $legacyFileId='0000000000000001' }
    if ($Cut -eq 'mixed-hash') { $source=$LegacyAssembly }
    function Assert-Acl {}
    function Assert-PlainPath {}
    function Assert-LegacyOrderedAcl {}
    function Import-PreRecoverSource { {} }
    function Import-LegacyCleanupSource { [scriptblock]::Create([IO.File]::ReadAllText((Join-Path $PSScriptRoot 'Lab-LegacyCleanup.ps1'))) }
    function Import-LegacyReadOnlyHelpers {}
    function Test-LegacyRecoveryTarget { return $false }
    function Recover-LabPublications { throw 'GENERIC PUBLICATION REACHED' }
    function Complete-ArchivedCleanup { throw 'GENERIC ARCHIVE REACHED' }
    function Invoke-LabCleanup { throw 'GENERIC CLEANUP REACHED' }
    function Read-LabState { Read-LabJson $journal (Get-LabId $journal $false) }
    function Get-LabServiceHandle {
        $record=Get-MockScm
        if ($record.State -eq 'Absent') { return }
        if ($record.State -eq 'Pending') { throw [ComponentModel.Win32Exception]::new(1072) }
        $fake=[pscustomobject]@{ Registration=$record.Registration }
        $fake | Add-Member ScriptMethod Verify {
            param($image,$account,$complete,$descriptor,$registration)
            if ($this.Registration -cne $registration -or $image -cne $binary) { throw 'SERVICE_INSTANCE_CHANGED' }
        }
        $fake | Add-Member ScriptMethod State { 1 }
        $fake | Add-Member ScriptMethod Delete {
            if ($Cut -eq 'service-error') { throw 'FIXTURE_NATIVE_ERROR_123' }
            $record=Get-MockScm
            $next=if ($Cut -in @('pending','after-SERVICE_DELETE_PENDING')) { 'Pending' } else { 'Absent' }
            Set-MockScm $next $record.Registration ($record.Deletes+1)
            if ($Cut -eq 'after-scm-delete') { Stop-TestProcess }
        }
        $fake | Add-Member ScriptMethod Dispose {}
        $fake
    }
    function Assert-LegacyPreRecover {
        if ($name -cne $legacyServiceName -or $legacyImage -cne $binary) { throw 'FIXED_TARGET_MISMATCH' }
        $svc=Get-LabServiceHandle
        if (!$svc) { throw 'Expected live mock SCM registration for new cleanup' }
        $svc.Verify($legacyImage,('NT SERVICE\'+$name),$true,'fixture',$legacyRegistration)
        $receipt=Read-LabState
        Assert-LegacyArtifactBinding $receipt $binary
        if ((Get-LabId $root $true) -cne ('{0}:{1}' -f $legacyVolumeId,$legacyRootFileId) -or
            (Get-LabId $private $true) -cne ('{0}:{1}' -f $legacyVolumeId,$legacyPrivateFileId)) { throw 'WRONG_DIRECTORY_ID' }
    }
    function Write-NewBytes($Path,[byte[]]$Bytes,$Rights) {
        if ($Path -ceq $legacyCompletion -and $Cut -eq 'terminal-write-error') { throw 'FIXTURE_TERMINAL_WRITE_FAILED' }
        $f=[IO.File]::Open($Path,'CreateNew','Write','None')
        try { [LabNative]::WriteStaged($f,$Bytes,$null) } finally { $f.Dispose() }
        if ($Cut -eq 'after-terminal-write' -and $Path -ceq $legacyCompletion) { Stop-TestProcess }
    }
    . (Import-LegacyCleanupSource)
    function Import-LegacyCleanupSource { {} } # Use the already loaded, instrumented module.
    $appendBody=(Get-Command Add-LegacyCleanupStep).ScriptBlock
    $lineBody=(Get-Command Add-LegacyReceiptLine).ScriptBlock
    $deleteBody=(Get-Command Remove-LegacyCleanupObject).ScriptBlock
    $completeBody=(Get-Command Complete-LegacyCleanup).ScriptBlock
    function Add-LegacyCleanupStep($Progress,[string]$Next) {
        if ($Cut -ceq ('before-'+$Next)) { Stop-TestProcess }
        & $appendBody $Progress $Next
        if ($Cut -ceq ('after-'+$Next)) { Stop-TestProcess }
    }
    function Add-LegacyReceiptLine([string]$Path,[string]$Id,[string]$Prefix,[string]$Next) {
        if ($Next -ceq 'CLEANUP_COMPLETED' -and $Cut -eq 'before-completion-confirmation') { Stop-TestProcess }
        & $lineBody $Path $Id $Prefix $Next
    }
    function Remove-LegacyCleanupObject($Object) {
        & $deleteBody $Object
        if ($Cut -ceq ('after-file-'+[IO.Path]::GetFileName($Object.Path))) { Stop-TestProcess }
    }
    function Complete-LegacyCleanup {
        & $completeBody
        if ($Cut -eq 'after-receipt-delete') { Stop-TestProcess }
    }
    $mutex=[Threading.Mutex]::new($false,('Local\WS01LegacyFixture_'+(Get-BytesHash ([Text.Encoding]::UTF8.GetBytes($Fixture)))))
    $owned=$false
    try {
        try { $owned=$mutex.WaitOne(0) } catch [Threading.AbandonedMutexException] { $owned=$true }
        if (!$owned) { throw 'MUTEX_BUSY' }
        if ($Cut -eq 'hold-lock') {
            [IO.File]::WriteAllText((Join-Path $Fixture 'locked'),'locked')
            $until=[DateTime]::UtcNow.AddSeconds(15)
            while (![IO.File]::Exists((Join-Path $Fixture 'release'))) {
                if ([DateTime]::UtcNow -ge $until) { throw 'Mutex fixture timeout' }
                Start-Sleep -Milliseconds 25
            }
        }
        $null=Get-ExecutorPayload
        Invoke-LabRecovery
    } catch { [Console]::Error.WriteLine($_.Exception.GetBaseException().Message); exit 42 }
    finally { if ($owned) { $mutex.ReleaseMutex() }; $mutex.Dispose() }
    return
}

function New-TestFixture([string]$Label) {
    $path=Join-Path $base $Label
    Set-FixturePaths $path
    [void][IO.Directory]::CreateDirectory($private)
    [IO.File]::Copy($LegacyAssembly,$binary)
    [IO.File]::WriteAllBytes($probe,$probeBytes)
    [IO.File]::WriteAllText($journal,'{}')
    $exeIdentity=Get-LabId $binary $false
    $vol,$exe=$exeIdentity.Split(':')
    $rootId=Get-LabId $root $true
    $privateId=Get-LabId $private $true
    $receipt=[ordered]@{Schema=2;Run=$name;ServiceInstance=$legacyRegistration;Stage='Configure';
        Root=$rootId;Private=$privateId;JournalId=(Get-LabId $journal $false);
        Artifacts=@{'IdentityLab.exe'=$exeIdentity;'acl-probe.txt'=(Get-LabId $probe $false)}}
    [IO.File]::WriteAllText($journal,($receipt | ConvertTo-Json -Compress))
    $config=@{Volume=$vol;Exe=$exe;Root=$rootId.Split(':')[1];Private=$privateId.Split(':')[1]}
    [IO.File]::WriteAllText((Join-Path $path 'binding.json'),($config | ConvertTo-Json -Compress))
    [IO.File]::WriteAllText((Join-Path $path 'unrelated.txt'),'protected')
    Set-MockScm Present
    $path
}

function Start-TestWorker($Path,$Fault) {
    $psi=[Diagnostics.ProcessStartInfo]::new('C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe')
    $psi.Arguments='-NoProfile -NonInteractive -File "{0}" -Assembly "{1}" -LegacyAssembly "{2}" -Fixture "{3}" -Cut "{4}"' -f
        $PSCommandPath,$Assembly,$LegacyAssembly,$Path,$Fault
    $psi.UseShellExecute=$false; $psi.CreateNoWindow=$true
    $psi.RedirectStandardOutput=$true; $psi.RedirectStandardError=$true
    $child=[Diagnostics.Process]::Start($psi)
    @{ Process=$child; Output=$child.StandardOutput.ReadToEndAsync(); Error=$child.StandardError.ReadToEndAsync() }
}
function Wait-TestWorker($Worker) {
    try {
        if (!$Worker.Process.WaitForExit(20000)) { $Worker.Process.Kill(); throw 'Worker timeout' }
        [pscustomobject]@{ Exit=$Worker.Process.ExitCode; Out=$Worker.Output.GetAwaiter().GetResult(); Error=$Worker.Error.GetAwaiter().GetResult() }
    } finally { $Worker.Process.Dispose() }
}
function Run-TestWorker($Path,$Fault='none') { Wait-TestWorker (Start-TestWorker $Path $Fault) }
function Check-Done($Result) {
    if ($Result.Exit -ne 0 -or $Result.Out -notmatch 'CLEANUP_COMPLETED' -or
        [IO.Directory]::Exists($root) -or [IO.File]::Exists($cleanupReceipt) -or
        ![IO.File]::Exists($legacyCompletion) -or (Get-MockScm).Deletes -ne 1 -or
        [IO.File]::ReadAllText((Join-Path ([IO.Path]::GetDirectoryName($root)) 'unrelated.txt')) -cne 'protected') {
        throw "Cleanup or unrelated-object check failed: $($Result.Error) $($Result.Out)"
    }
}
function Check-Refused($Result,[string]$Expected) {
    if ($Result.Exit -ne 42 -or $Result.Error -notlike "*$Expected*" -or (Get-MockScm).State -cne 'Present' -or
        (Get-MockScm).Deletes -ne 0 -or [IO.File]::Exists($cleanupReceipt) -or ![IO.File]::Exists($binary)) {
        throw "Expected refusal before cleanup: $Expected. $($Result.Error)"
    }
}

$base=Join-Path $env:TEMP ('WS01Cleanup_'+[guid]::NewGuid().ToString('N'))
[void][IO.Directory]::CreateDirectory($base)
try {
    foreach ($fault in 'before-SERVICE_DELETE_INTENT','after-SERVICE_DELETE_INTENT','after-scm-delete',
        'after-SERVICE_ABSENT_CONFIRMED','after-file-IdentityLab.exe','after-file-acl-probe.txt','after-file-private','after-CLEANUP_PREPARED',
        'after-RECEIPT_ARCHIVED','after-file-phase.txt','after-file-lab','after-terminal-write',
        'before-completion-confirmation','after-receipt-delete') {
        $case=New-TestFixture $fault
        $run=Run-TestWorker $case $fault
        if ($run.Exit -in @(0,42)) { throw "Fault did not abruptly terminate worker: $fault $($run.Error)" }
        Check-Done (Run-TestWorker $case)
        Check-Done (Run-TestWorker $case)
        "$fault PROCESS_REENTRY_PASS"
    }
    $case=New-TestFixture 'pending'
    $run=Run-TestWorker $case 'after-SERVICE_DELETE_PENDING'
    if ($run.Exit -in @(0,42) -or (Get-MockScm).State -cne 'Pending' -or ![IO.File]::Exists($binary)) {
        throw "Pending deletion was not retained: $($run.Error)"
    }
    $run=Run-TestWorker $case
    if ($run.Exit -ne 42 -or $run.Error -notlike '*waiting for SCM error 1060*') { throw 'Pending retry was not refused' }
    Set-MockScm Absent $legacyRegistration 1
    Check-Done (Run-TestWorker $case)
    'SCM_1072_THEN_1060 REENTRY_PASS'

    foreach ($fault in 'wrong-name','wrong-image','wrong-root-id','wrong-exe-id','wrong-volume','mixed-hash') {
        $case=New-TestFixture $fault
        $result=Run-TestWorker $case $fault
        Check-Refused $result $(switch($fault){
            'mixed-hash' { 'Binary provenance check failed' }
            'wrong-root-id' { 'WRONG_DIRECTORY_ID' }
            default { 'MISMATCH' }
        })
        "$fault SAFE_REFUSAL"
    }
    foreach ($field in 'Run','Stage','ServiceInstance') {
        $case=New-TestFixture ('foreign-'+$field)
        $j=Get-Content -LiteralPath $journal -Raw | ConvertFrom-Json
        $j.$field='different'
        [IO.File]::WriteAllText($journal,($j | ConvertTo-Json -Compress))
        Check-Refused (Run-TestWorker $case) 'LEGACY_ARTIFACT_TARGET_MISMATCH'
        "wrong-$field SAFE_REFUSAL"
    }
    $case=New-TestFixture 'wrong-registration'
    Set-MockScm Present ('a'*32)
    Check-Refused (Run-TestWorker $case) 'SERVICE_INSTANCE_CHANGED'
    'wrong-live-registration SAFE_REFUSAL'

    $case=New-TestFixture 'original-error'
    $run=Run-TestWorker $case 'service-error'
    if ($run.Exit -ne 42 -or $run.Error -notmatch 'FIXTURE_NATIVE_ERROR_123' -or ![IO.File]::Exists($binary) -or
        (Get-MockScm).Deletes -ne 0) { throw 'Original SCM error or inventory was lost' }
    Check-Done (Run-TestWorker $case)
    'ORIGINAL_SCM_ERROR_AND_RETRY PASS'

    $case=New-TestFixture 'terminal-write-error'
    $run=Run-TestWorker $case 'terminal-write-error'
    if ($run.Exit -ne 42 -or $run.Error -notmatch 'FIXTURE_TERMINAL_WRITE_FAILED' -or
        [IO.Directory]::Exists($root) -or ![IO.File]::Exists($cleanupReceipt) -or [IO.File]::Exists($legacyCompletion)) {
        throw 'Terminal write failure did not retain the receipt and original error.'
    }
    Check-Done (Run-TestWorker $case)
    'TERMINAL_WRITE_FAILURE_AND_RETRY PASS'

    foreach ($caseType in 'replacement-service','unknown-file','changed-id','missing-before-intent','torn-receipt') {
        $case=New-TestFixture $caseType
        $run=Run-TestWorker $case 'after-SERVICE_ABSENT_CONFIRMED'
        if ($run.Exit -in @(0,42)) { throw 'Setup checkpoint failed' }
        $expected=switch($caseType){
            'replacement-service' { Set-MockScm Present ('b'*32) 1; 'SERVICE_INSTANCE_CHANGED' }
            'unknown-file' { [IO.File]::WriteAllText((Join-Path $root 'unknown.txt'),'unknown'); 'unknown cleanup inventory' }
            'changed-id' { [IO.File]::Move($binary,(Join-Path $case 'moved.exe')); [IO.File]::Copy($LegacyAssembly,$binary); 'identity or hash mismatch' }
            'missing-before-intent' { [IO.File]::Delete($binary); 'absent before deletion intent' }
            'torn-receipt' { [IO.File]::AppendAllText($cleanupReceipt,'EXE_DELE'); 'interrupted or invalid cleanup record' }
        }
        $before=(Get-FileHash -LiteralPath $cleanupReceipt).Hash
        $run=Run-TestWorker $case
        if ($run.Exit -ne 42 -or $run.Error -notlike "*$expected*" -or (Get-MockScm).Deletes -ne 1 -or
            (Get-FileHash -LiteralPath $cleanupReceipt).Hash -ne $before -or ![IO.File]::Exists($probe)) {
            throw ("Unsafe recovery of {0}: {1}" -f $caseType,$run.Error)
        }
        "$caseType SAFE_REFUSAL"
    }
    $case=New-TestFixture 'concurrent'
    $first=Start-TestWorker $case 'hold-lock'
    $until=[DateTime]::UtcNow.AddSeconds(10)
    while (![IO.File]::Exists((Join-Path $case 'locked'))) {
        if ($first.Process.HasExited -or [DateTime]::UtcNow -ge $until) { throw 'Concurrent worker did not acquire lock' }
        Start-Sleep -Milliseconds 25
    }
    try { Check-Refused (Run-TestWorker $case) 'MUTEX_BUSY' }
    finally { [IO.File]::WriteAllText((Join-Path $case 'release'),'release') }
    Check-Done (Wait-TestWorker $first)
    'CONCURRENT_RECOVER_ONE_OWNER PASS'
} finally {
    $tempRoot=[IO.Path]::GetFullPath($env:TEMP).TrimEnd('\')+'\'
    $resolved=(Resolve-Path -LiteralPath $base -ErrorAction Stop).ProviderPath
    if (!$resolved.StartsWith($tempRoot+'WS01Cleanup_',[StringComparison]::OrdinalIgnoreCase)) { throw 'Fixture cleanup path mismatch' }
    Remove-Item -LiteralPath $resolved -Recurse
}
