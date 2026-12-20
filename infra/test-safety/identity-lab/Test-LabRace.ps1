param(
    [Parameter(Mandatory)][string]$Assembly,
    [ValidateSet('Move','Open')][string]$Worker,
    [string]$Path,
    [string]$Signal
)
$ErrorActionPreference='Stop'
[void][Reflection.Assembly]::Load([IO.File]::ReadAllBytes($Assembly))
if ($Worker -eq 'Move') {
    try {
        if ([IO.Directory]::Exists($Path)) { [IO.Directory]::Move($Path,$Path+'.moved') }
        else { [IO.File]::Move($Path,$Path+'.moved') }
        exit 2
    }
    catch {
        $code=$_.Exception.GetBaseException().HResult -band 0xffff
        if ($code -notin 5,32) { throw }
        exit 0
    }
}
if ($Worker -eq 'Open') {
    $handle=[LabNative]::Open($Path,0x80000000L,$false)
    try {
        [IO.File]::WriteAllText($Signal,'held')
        $deadline=[DateTime]::UtcNow.AddSeconds(10)
        while (![IO.File]::Exists($Signal+'.release')) {
            if ([DateTime]::UtcNow -gt $deadline) { throw 'Worker timeout' }
            Start-Sleep -Milliseconds 20
        }
    } finally { $handle.Dispose() }
    exit 0
}

function Check($Condition,[string]$Message) { if (!$Condition) { throw $Message } }
function Expect-Failure([scriptblock]$Action,[string]$Code) {
    try { & $Action } catch {
        if ($_.Exception.GetBaseException().Message -notlike "*$Code*" -and $_.Exception.Message -notlike "*$Code*") { throw }
        return $_
    }
    throw "Expected failure $Code"
}
function Start-Worker([string]$Mode,[string]$Target,[string]$Flag) {
    $args="-NoProfile -File `"$PSCommandPath`" -Assembly `"$Assembly`" -Worker $Mode -Path `"$Target`""
    if ($Flag) { $args+=" -Signal `"$Flag`"" }
    Start-Process -FilePath (Join-Path $PSHOME 'powershell.exe') -ArgumentList $args -WindowStyle Hidden -PassThru
}
function Complete-Worker($Process) {
    try {
        Check ($Process.WaitForExit(12000)) 'Child timeout'
        Check ($Process.ExitCode -eq 0) "Child exited $($Process.ExitCode)"
    } finally { $Process.Dispose() }
}
function Get-Id([string]$Target,[bool]$Directory=$false) {
    $handle=[LabNative]::Open($Target,0x80,$Directory)
    try { [LabNative]::Identity($handle,$Directory) } finally { $handle.Dispose() }
}

$fake=@{ Expected='registration-a'; Instance='registration-a'; State=[uint32]4; Stop=0; Delete=0; Wait=0 }
Add-Type -TypeDefinition @'
using System;
using System.ComponentModel;
using System.Threading;
using System.Threading.Tasks;
public sealed class LabScmRaceFixture {
    public int Verified, EffectiveStops;
    public uint State=4;
    public static Action AlreadyStopped() { return delegate { throw new Win32Exception(1062); }; }
    public static Action DeletePending() { return delegate { throw new Win32Exception(1072); }; }
    public void Run(Action<Action,Func<uint>,Action,Action<uint>> stop) {
        using(var barrier=new Barrier(2)) {
            Action call=delegate {
                stop(delegate {
                    if(Interlocked.Increment(ref Verified)<=2 && !barrier.SignalAndWait(5000))
                        throw new TimeoutException("Fake verifier barrier");
                },delegate { return Volatile.Read(ref State); },delegate {
                    if(Interlocked.CompareExchange(ref EffectiveStops,1,0)!=0) {
                        if(!SpinWait.SpinUntil(delegate { return Volatile.Read(ref State)==1; },5000))
                            throw new TimeoutException("Fake stop acknowledgement");
                        throw new Win32Exception(1062);
                    }
                    Volatile.Write(ref State,1);
                },delegate(uint expected) {
                    if(Volatile.Read(ref State)!=expected) throw new InvalidOperationException("wrong state");
                });
            };
            Task.WaitAll(Task.Factory.StartNew(call),Task.Factory.StartNew(call));
        }
    }
}
'@
$verifyScript={
    if ($fake.Expected -cne $fake.Instance) { throw 'MANUAL_RECOVERY_REQUIRED: SERVICE_INSTANCE_CHANGED' }
}
$verify=[Action]$verifyScript
$state=[Func[uint32]]{ $fake.State }
$wait=[Action[uint32]]{ param($expected) $fake.Wait++; $fake.State=$expected }
$stop=[Action]{ $fake.Stop++; $fake.State=[uint32]3 }
$mark=[Action]{ $fake.Delete++ }

# Two native test threads enter the real policy and meet inside verification.
$signature=[Action[Action,Func[uint32],Action,Action[uint32]]]
$policy=[Delegate]::CreateDelegate($signature,[LabNative].GetMethod('StopVerified'))
$fixture=[LabScmRaceFixture]::new()
$fixture.Run($policy)
Check ($fixture.Verified -ge 2 -and $fixture.EffectiveStops -eq 1 -and $fixture.State -eq 1) 'Concurrent fake verification failed'
'FAKE_SCM TWO_VERIFIERS_CONCURRENT PASS'

& $verifyScript
& $verifyScript
[LabNative]::StopVerified($verify,$state,$stop,$wait)
[LabNative]::StopVerified($verify,$state,$stop,$wait)
Check ($fake.Stop -eq 1 -and $fake.State -eq 1 -and $fake.Wait -eq 1) 'Duplicate Stop'
'FAKE_SCM TWO_VERIFIERS_INTERLEAVED PASS'

$observations=[Collections.Generic.Queue[uint32]]::new()
$observations.Enqueue(4)
$observations.Enqueue(1)
[LabNative]::StopVerified($verify,[Func[uint32]]{ $observations.Dequeue() },[LabScmRaceFixture]::AlreadyStopped(),$wait)
Check ($fake.State -eq 1 -and $fake.Wait -eq 1) 'No stop acknowledgement'
'FAKE_SCM ALREADY_STOPPED_DURING_CONTROL PASS'

$fake.State=[uint32]3
[void](Expect-Failure { [LabNative]::DeleteVerified($verify,$state,$mark) } 'DELETE_STATE=3')
Check ($fake.Delete -eq 0) 'Pending stop accepted for delete'
[LabNative]::StopVerified($verify,$state,$stop,$wait)
Check ($fake.Stop -eq 1 -and $fake.Wait -eq 2) 'Stop pending was not observed'
'FAKE_SCM STOP_PENDING SAFE_REFUSAL_THEN_SUCCESS'

$pendingDelete=[LabScmRaceFixture]::DeletePending()
$errorRecord=Expect-Failure { [LabNative]::DeleteVerified($verify,$state,$pendingDelete) } 'DELETE_ERROR=1072'
Check ($errorRecord.Exception.GetBaseException().Data['ObservedState'] -eq 1) 'Missing SCM observed state'
Check ($fake.Delete -eq 0) 'Pending delete accepted'
'FAKE_SCM DELETE_QUERY_INTERLEAVED FAILED_UNKNOWN'

$fake.Instance='registration-b'
foreach ($operation in 'StartCleanup','RetryCompensation') {
    [void](Expect-Failure { [LabNative]::StopVerified($verify,$state,$stop,$wait) } 'SERVICE_INSTANCE_CHANGED')
    [void](Expect-Failure { [LabNative]::DeleteVerified($verify,$state,$mark) } 'SERVICE_INSTANCE_CHANGED')
    Check ($fake.Stop -eq 1 -and $fake.Delete -eq 0) 'Replacement acted on'
    "FAKE_SCM SAME_NAME_$operation MANUAL_RECOVERY_REQUIRED"
}
$fake.Instance='registration-a'
[LabNative]::DeleteVerified($verify,$state,$mark)
Check ($fake.Delete -eq 1) 'Original did not recover'
'FAKE_SCM RECOVERY_ORIGINAL PASS'

$base=Join-Path $env:LOCALAPPDATA ('Temp\WS01Race_'+[guid]::NewGuid().ToString('N'))
Check (([IO.DriveInfo]::new([IO.Path]::GetPathRoot($base))).DriveFormat -eq 'NTFS') 'NTFS required'
[void][IO.Directory]::CreateDirectory($base)
$dir=Join-Path $base 'parent'
[void][IO.Directory]::CreateDirectory($dir)
$target=Join-Path $dir 'fixture.bin'
$stage=$target+'.pending'
$old=$target+'.old'
$savedTarget=$target+'.saved'
$link=Join-Path $dir 'hardlink'
$junction=Join-Path $base 'junction'
$signal=Join-Path $base 'worker.signal'
try {
    [IO.File]::WriteAllText($target,'first')
    $originalId=Get-Id $target
    [IO.File]::Move($target,$old)
    [IO.File]::WriteAllText($target,'second')
    $newId=Get-Id $target
    [void](Expect-Failure { [LabNative]::DeletePath($target,$false,$originalId) } 'FILE_IDENTITY_CHANGED')
    Check ((Get-Id $target) -eq $newId) 'Replacement was deleted'
    "NTFS REPLACED_FILE SAFE_REFUSAL old=$originalId new=$newId"

    $workerProcess=Start-Worker Open $target $signal
    try {
        $deadline=[DateTime]::UtcNow.AddSeconds(10)
        while (![IO.File]::Exists($signal)) {
            if ($workerProcess.HasExited -or [DateTime]::UtcNow -gt $deadline) { throw 'Missing worker handshake' }
            Start-Sleep -Milliseconds 20
        }
        $errorRecord=Expect-Failure { [LabNative]::DeletePath($target,$false,$newId) } ''
        Check ($errorRecord.Exception.GetBaseException().NativeErrorCode -eq 32) 'Expected real sharing violation'
        Check ((Get-Id $target) -eq $newId) 'Held file changed'
    } finally {
        [IO.File]::WriteAllText($signal+'.release','release')
        Complete-Worker $workerProcess
    }
    'NTFS CONCURRENT_OPEN SAFE_REFUSAL win32=32'

    [void](New-Item -ItemType HardLink -Path $link -Target $target)
    [void](Expect-Failure { [LabNative]::DeletePath($target,$false,$newId) } 'UNSAFE_FILE_IDENTITY')
    Check ([IO.File]::Exists($link) -and [IO.File]::Exists($target)) 'Hard link operation removed an object'
    [IO.File]::Delete($link)
    'NTFS HARD_LINK SAFE_REFUSAL'

    [void](New-Item -ItemType Junction -Path $junction -Target $dir)
    [void](Expect-Failure { [LabNative]::DeletePath((Join-Path $junction 'fixture.bin'),$false,$newId) } 'UNSAFE_FILE_IDENTITY')
    Check ((Get-Id $target) -eq $newId) 'Operation followed a junction'
    'NTFS JUNCTION_PARENT SAFE_REFUSAL'

    [IO.File]::WriteAllText($stage,'verified-source')
    $stageId=Get-Id $stage
    $digest=(Get-FileHash -LiteralPath $stage).Hash
    $hook=[Action[string]]{
        param($point)
        if ($point -ceq 'VERIFIED') {
            Complete-Worker (Start-Worker Move $stage)
            Complete-Worker (Start-Worker Move $dir)
        }
    }
    $published=$target+'.published'
    [LabNative]::CommitStage($stage,$published,$false,$digest,$stageId,$hook)
    Check ((Get-Id $published) -eq $stageId -and (Get-FileHash -LiteralPath $published).Hash -ceq $digest) 'Published wrong object'
    "NTFS PINNED_SOURCE_AND_PARENT PASS id=$stageId sha256=$digest"

    [LabNative]::DeletePath($target,$false,$newId)
    Check (![IO.File]::Exists($target)) 'Retry did not delete verified object'
    'NTFS RETRY_AFTER_SHARING_FAILURE PASS'

    [IO.File]::WriteAllText($target,'registered-target')
    [IO.File]::WriteAllText($stage,'replacement-candidate')
    $previousId=Get-Id $target
    $previousHash=(Get-FileHash -LiteralPath $target).Hash
    $stageId=Get-Id $stage
    $digest=(Get-FileHash -LiteralPath $stage).Hash
    $swap=[Action[string]]{
        param($point)
        if ($point -ceq 'VERIFIED') {
            [IO.File]::Move($target,$savedTarget)
            [IO.File]::WriteAllText($target,'unknown-target')
        }
    }
    [void](Expect-Failure { [LabNative]::ResumeReplace($stage,$target,$previousId,$previousHash,$stageId,$digest,4096,$swap) } 'PUBLICATION_ID_OR_LENGTH_CHANGED')
    Check ((Get-Id $stage) -eq $stageId -and (Get-Id $savedTarget) -eq $previousId -and
        [IO.File]::ReadAllText($target) -ceq 'unknown-target') 'Target swap did not preserve all objects'
    'NTFS TARGET_REPLACED_BEFORE_FINAL_CHECK SAFE_REFUSAL'
} finally {
    foreach ($file in @($target,$stage,$old,$savedTarget,($target+'.published'),($stage+'.moved'),$link,$signal,($signal+'.release'))) {
        if ([IO.File]::Exists($file)) { [IO.File]::Delete($file) }
    }
    if ([IO.Directory]::Exists($junction)) { [IO.Directory]::Delete($junction) }
    foreach ($directory in @($dir,$base)) {
        if ([IO.Directory]::Exists($directory)) { [IO.Directory]::Delete($directory) }
    }
}
