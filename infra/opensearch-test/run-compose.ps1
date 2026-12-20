#Requires -Version 7.0
# One-shot isolated OpenSearch acceptance; never accepts an existing run ID.
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $false
$repo = (Resolve-Path (Join-Path $PSScriptRoot '../..')).Path
Set-Location $repo
$run = 'ws01os' + [guid]::NewGuid().ToString('N').Substring(0, 12)
$env:COMPOSE_DISABLE_ENV_FILE = '1'
$env:WS01_OPENSEARCH_RUN_ID = $run
# Required interpolation for unrelated services; these services are never started.
$env:WS01_TEST_POSTGRES_USER = 'unused'
$env:WS01_TEST_POSTGRES_PASSWORD = 'unused'
$env:WS01_TEST_REDIS_PASSWORD = 'unused'
$env:WS01_TEST_QDRANT_API_KEY = 'unused'
$env:WS01_TEST_MINIO_ROOT_USER = 'unused'
$env:WS01_TEST_MINIO_ROOT_PASSWORD = 'unused'
$compose = @('compose', '--env-file', 'docker-compose.test.env.example', '-f', 'docker-compose.test.yml', '-p', $run)
$nodeId = $null
$nodeStarted = $false
Write-Output "RUN_ID=$run"
try {
    foreach ($image in @('opensearchproject/opensearch:2.11.1', 'python:3.11-slim')) {
        $null = & docker image inspect --format '{{.Id}}' $image 2>$null
        if ($LASTEXITCODE -ne 0) { throw "Required local image missing: $image; pull is not authorized." }
    }
    $names = @(& docker ps -a --format '{{.Names}}')
    if ($LASTEXITCODE -ne 0) { throw 'Cannot list containers.' }
    $networks = @(& docker network ls --format '{{.Name}}')
    if ($LASTEXITCODE -ne 0) { throw 'Cannot list networks.' }
    $volumes = @(& docker volume ls --format '{{.Name}}')
    if ($LASTEXITCODE -ne 0) { throw 'Cannot list volumes.' }
    if (($names | Where-Object { $_ -like "$run-*" -or $_ -like "${run}_*" }) -or
        "$($run)_test_data" -in $networks -or "$($run)_test_opensearch_data" -in $volumes -or
        (Test-Path -LiteralPath (Join-Path $repo ".ws01-secrets/$run"))) {
        throw 'Run resource already exists; refusing to adopt it.'
    }
    $env:OPENSSL_CONF = 'D:/anac/Library/ssl/openssl.cnf'
    & (Join-Path $PSScriptRoot 'generate-test-certs.ps1') -RunId $run
    $runDir = Join-Path $repo ".ws01-secrets/$run"
    $null = New-Item -ItemType Directory -Path (Join-Path $runDir 'state')
    $wrong = Join-Path $runDir 'wrong'
    $null = New-Item -ItemType Directory -Path $wrong
    $null = & openssl req -new -x509 -newkey rsa:2048 -nodes -days 1 -subj '/O=OmniCommerce-Test/CN=wrong-health' -keyout (Join-Path $wrong 'wrong-key.pem') -out (Join-Path $wrong 'wrong.pem') 2>&1
    if ($LASTEXITCODE -ne 0) { throw 'Could not create unrelated negative-test certificate.' }
    & docker @compose --profile bootstrap --profile health config --quiet
    if ($LASTEXITCODE -ne 0) { throw 'Compose static validation failed.' }
    Write-Output 'A_COMPOSE_CONFIG_OK'
    & docker @compose up -d --no-deps --pull never opensearch
    if ($LASTEXITCODE -ne 0) { throw 'Compose node startup failed.' }
    $nodeStarted = $true
    $nodeId = (& docker @compose ps -q opensearch | Select-Object -First 1)
    if ($LASTEXITCODE -ne 0 -or !$nodeId) { throw 'Node ID unavailable.' }
    & python -I -B (Join-Path $PSScriptRoot 'preflight.py') check-run $run
    if ($LASTEXITCODE -ne 0) { throw 'Target ownership preflight failed.' }
    & python -I -B (Join-Path $PSScriptRoot 'preflight.py') negative-check $run
    if ($LASTEXITCODE -ne 0) { throw 'Negative ownership preflight failed.' }
    Write-Output 'B_AND_J_RESOURCE_CHECKS_OK'
    $started = $false
    for ($i = 0; $i -lt 90; $i++) {
        $logs = (& docker logs $nodeId 2>&1) -join "`n"
        if ($logs -match '\] started\b') { $started = $true; break }
        $running = & docker inspect --format '{{.State.Running}}' $nodeId
        if ($LASTEXITCODE -ne 0 -or $running -ne 'true') { throw 'OpenSearch node exited before startup.' }
        Start-Sleep -Seconds 2
    }
    if (!$started) { throw 'Node startup timed out; initialization was not attempted.' }
    Write-Output 'C_NODE_STARTED'
    & docker @compose --profile bootstrap run --no-deps --pull never --name "${run}_bootstrap" opensearch-bootstrap
    if ($LASTEXITCODE -ne 0) { throw 'First initialization failed or is unknown; do not retry on this volume.' }
    Write-Output 'D_INITIALIZATION_OK'
    & docker @compose --profile health run --no-deps --pull never --name "${run}_health" opensearch-health
    if ($LASTEXITCODE -ne 0) { throw 'TLS/health identity verification failed.' }
    Write-Output 'E_F_TLS_HEALTH_OK'
    & docker @compose --profile health run --no-deps --pull never --name "${run}_deny" opensearch-health python -B /run/ws01/negative-check.py permission
    if ($LASTEXITCODE -ne 0) { throw 'Health authorization negative check failed.' }
    & docker @compose --profile health run --no-deps --pull never --name "${run}_wrongcert" opensearch-badcert
    if ($LASTEXITCODE -ne 0) { throw 'Untrusted client certificate check failed.' }
    $repeat = (& docker @compose --profile bootstrap run --no-deps --pull never --name "${run}_repeat" opensearch-bootstrap 2>&1) -join "`n"
    if ($LASTEXITCODE -eq 0 -or $repeat -notmatch 'Initialization already attempted; refusing reload') { throw 'Repeated initialization gate failed.' }
    Write-Output 'I_REINITIALIZATION_REFUSED'
    Write-Output 'RUN_ACCEPTANCE_COMPLETE'
} finally {
    if ($nodeStarted -and $nodeId) {
        $owner = & docker inspect --format '{{index .Config.Labels "com.docker.compose.project"}}' $nodeId
        if ($LASTEXITCODE -eq 0 -and $owner -eq $run) {
            & docker stop $nodeId
            if ($LASTEXITCODE -ne 0) { Write-Warning 'Failed to stop this run node.' }
        } else { Write-Warning 'Could not verify node owner; refusing to stop it.' }
    }
    Write-Output "RETAINED_NETWORK=${run}_test_data"
    Write-Output "RETAINED_VOLUME=${run}_test_opensearch_data"
    Write-Output "RETAINED_CERTIFICATES=.ws01-secrets/$run"
}
