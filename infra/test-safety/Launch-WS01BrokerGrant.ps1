param([switch]$ValidateOnly)

$ErrorActionPreference = 'Stop'
$windowsPowerShell = 'C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe'
$deployment = 'D:\omni-commerce-ai\infra\test-safety\Deploy-WS01BrokerGrant.ps1'
$expected = '1A14D80B180D5F796FB104CF7B7DBC6AAD4C5364CCBBFD2267AD28801272864B'
$bytes = [IO.File]::ReadAllBytes($deployment)
$algorithm = [Security.Cryptography.SHA256]::Create()
try { $hash = [BitConverter]::ToString($algorithm.ComputeHash($bytes)).Replace('-', '') }
finally { $algorithm.Dispose() }
if ($hash -cne $expected) { throw 'DEPLOYMENT_SCRIPT_HASH_MISMATCH' }

$buffer = [IO.MemoryStream]::new()
try {
    $gzip = [IO.Compression.GZipStream]::new($buffer, [IO.Compression.CompressionMode]::Compress, $true)
    try { $gzip.Write($bytes, 0, $bytes.Length) }
    finally { $gzip.Dispose() }
    $payload = [Convert]::ToBase64String($buffer.ToArray())
} finally { $buffer.Dispose() }

$bootstrap = @'
$ErrorActionPreference = 'Stop'
$env:PATH = 'C:\Windows\System32;C:\Windows;C:\Windows\System32\WindowsPowerShell\v1.0'
$env:PSModulePath = 'C:\Windows\System32\WindowsPowerShell\v1.0\Modules'
$PSModuleAutoLoadingPreference = 'None'
try {
    $envelope = [IO.MemoryStream]::new([Convert]::FromBase64String('__PAYLOAD__'))
    $data = [IO.MemoryStream]::new()
    try {
        $gzip = [IO.Compression.GZipStream]::new($envelope, [IO.Compression.CompressionMode]::Decompress)
        try { $gzip.CopyTo($data) }
        finally { $gzip.Dispose() }
        $bytes = $data.ToArray()
    } finally { $data.Dispose(); $envelope.Dispose() }
    $algorithm = [Security.Cryptography.SHA256]::Create()
    try { $hash = [BitConverter]::ToString($algorithm.ComputeHash($bytes)).Replace('-', '') }
    finally { $algorithm.Dispose() }
    if ($hash -cne '__SHA256__') { throw 'DEPLOYMENT_PAYLOAD_HASH_MISMATCH' }
    $script = [scriptblock]::Create([Text.UTF8Encoding]::new($false, $true).GetString($bytes))
    & $script __ARGUMENT__
    exit 0
} catch {
    [Console]::Error.WriteLine($_.Exception.Message)
    exit 1
}
'@

$argument = if ($ValidateOnly) { '-ValidateOnly' } else { '' }
$command = $bootstrap.Replace('__PAYLOAD__', $payload).Replace('__SHA256__', $expected).Replace('__ARGUMENT__', $argument)
$encoded = [Convert]::ToBase64String([Text.Encoding]::Unicode.GetBytes($command))
$arguments = @('-NoLogo', '-NoProfile', '-NonInteractive', '-EncodedCommand', $encoded)
if ($ValidateOnly) {
    & $windowsPowerShell @arguments
    if ($LASTEXITCODE -ne 0) { throw "VALIDATION_EXIT_$LASTEXITCODE" }
    return
}

$process = Start-Process -FilePath $windowsPowerShell -ArgumentList $arguments -Verb RunAs `
    -WorkingDirectory 'C:\Windows\System32' -Wait -PassThru
if ($process.ExitCode -ne 0) { throw "DEPLOYMENT_EXIT_$($process.ExitCode)" }
