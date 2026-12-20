param([Parameter(Mandatory)][ValidateSet('Initial','Restart','CrossUser')][string]$Phase)
$ErrorActionPreference='Stop'
$name='WS01IdentityLab_9db427a1'
$root='C:\ProgramData\WS01IdentityLab_9db427a1'
$service=Get-CimInstance Win32_Service -Filter "Name='$name'"
if (!$service -or $service.State -ne 'Running' -or $service.StartName -ine "NT SERVICE\$name" -or
    $service.PathName -ne "$root\IdentityLab.exe") { throw 'Unexpected SCM identity.' }
Add-Type -TypeDefinition @"
using System;
using System.IO.Pipes;
using System.Runtime.InteropServices;
using Microsoft.Win32.SafeHandles;
public static class IdentityLabProbe {
    [DllImport("kernel32.dll", SetLastError=true, CharSet=CharSet.Unicode)]
    public static extern SafePipeHandle CreateFile(string path,uint access,uint sharing,IntPtr attrs,uint disposition,uint flags,IntPtr template);
    [DllImport("kernel32.dll", SetLastError=true)]
    public static extern bool GetNamedPipeServerProcessId(SafePipeHandle pipe,out uint pid);
    [DllImport("advapi32.dll", SetLastError=true, CharSet=CharSet.Unicode)]
    public static extern IntPtr OpenSCManager(string machine,string database,uint access);
    [DllImport("advapi32.dll", SetLastError=true, CharSet=CharSet.Unicode)]
    public static extern IntPtr OpenService(IntPtr scm,string name,uint access);
    [DllImport("advapi32.dll")]
    public static extern bool CloseServiceHandle(IntPtr handle);
}
"@
function Assert-NativeDenied([string]$Path,[uint32]$Access,[uint32]$Share=7) {
    $handle=[IdentityLabProbe]::CreateFile($Path,$Access,$Share,[IntPtr]::Zero,3,0,[IntPtr]::Zero)
    $code=[Runtime.InteropServices.Marshal]::GetLastWin32Error()
    try {
        if (!$handle.IsInvalid) { throw 'Unexpected file access.' }
        if ($code -ne 5) { throw "Access not proven denied. Win32 code: $code" }
        '{0} access=0x{1:X} ERROR_ACCESS_DENIED={2}' -f [IO.Path]::GetFileName($Path),$Access,$code
    } finally { $handle.Dispose() }
}
if ($Phase -eq 'CrossUser') {
    $identity=[Security.Principal.WindowsIdentity]::GetCurrent()
    if ($identity.User.Value -eq 'S-1-5-21-132827112-4062629672-303359464-1001' -or
        [Security.Principal.WindowsPrincipal]::new($identity).IsInRole(
            [Security.Principal.WindowsBuiltInRole]::Administrator)) { throw 'Use a second ordinary identity.' }
    Assert-NativeDenied '\\.\pipe\omnicommerce-ws01-broker-lab-v1' 0x100003 0
    Assert-NativeDenied "$root\private\evidence.bin" 1
    return
}
function Test-Pipe([string]$Message) {
    $handle=[IdentityLabProbe]::CreateFile('\\.\pipe\omnicommerce-ws01-broker-lab-v1',0x100003,0,[IntPtr]::Zero,3,0x40110000,[IntPtr]::Zero)
    if ($handle.IsInvalid) { throw ('Pipe open failed {0}' -f [Runtime.InteropServices.Marshal]::GetLastWin32Error()) }
    try {
        [uint32]$serverPid=0
        if (![IdentityLabProbe]::GetNamedPipeServerProcessId($handle,[ref]$serverPid) -or $serverPid -ne $service.ProcessId) {
            throw 'Pipe server PID does not match independently queried SCM PID.'
        }
        $pipe=[IO.Pipes.NamedPipeClientStream]::new([IO.Pipes.PipeDirection]::InOut,$true,$true,$handle)
        try {
            $bytes=[Text.Encoding]::ASCII.GetBytes($Message + "`n")
            $pipe.Write($bytes,0,$bytes.Length)
            $buf=[byte[]]::new(512)
            $read=$pipe.ReadAsync($buf,0,$buf.Length)
            if (!$read.Wait(3000)) { throw 'Pipe response timeout.' }
            [Text.Encoding]::ASCII.GetString($buf,0,$read.Result).TrimEnd()
        } finally { $pipe.Dispose() }
    } finally { $handle.Dispose() }
}
function Assert-Pipe([string]$Message,[string]$Expected) {
    $value=Test-Pipe $Message
    if (!$value.StartsWith($Expected + ' ') -and $value -ne $Expected) { throw 'Unexpected pipe result.' }
    $value
}
$principal=[Security.Principal.WindowsPrincipal]::new([Security.Principal.WindowsIdentity]::GetCurrent())
if ($principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) { throw 'Run with the ordinary desktop token.' }
$request=[Guid]::NewGuid().ToString('N')
$expected=if ($Phase -eq 'Initial') { 'KEY_CREATED_VERIFIED' } else { 'ORIGINAL_KEY_RESTORED' }
Assert-Pipe "1 $request" $expected
Assert-Pipe "1 $request" 'REPLAY'
Assert-Pipe "2 $request" 'INVALID_VERSION'
Assert-Pipe ('a'*257) 'OVERSIZE'
# Malformed input test. The extra bytes do not participate in token authentication.
Assert-Pipe "1 $request extra-field" 'INVALID'
$scm=[IdentityLabProbe]::OpenSCManager($null,$null,1)
if ($scm -eq [IntPtr]::Zero) { throw 'SCM unavailable.' }
try {
    foreach ($check in @(@('SERVICE_CHANGE_CONFIG',2),@('WRITE_DAC',0x40000),@('WRITE_OWNER',0x80000),@('DELETE',0x10000))) {
        $h=[IdentityLabProbe]::OpenService($scm,$name,$check[1])
        $err=[Runtime.InteropServices.Marshal]::GetLastWin32Error()
        if ($h -ne [IntPtr]::Zero) { [void][IdentityLabProbe]::CloseServiceHandle($h); throw ('Unexpected service right ' + $check[0]) }
        if ($err -ne 5) { throw ('Unknown SCM result ' + $check[0]) }
        '{0} DENIED' -f $check[0]
    }
} finally { [void][IdentityLabProbe]::CloseServiceHandle($scm) }
Assert-NativeDenied "$root\acl-probe.txt" 2
Assert-NativeDenied "$root\private\evidence.bin" 1
Assert-NativeDenied "$root\private\evidence.bin" 2
