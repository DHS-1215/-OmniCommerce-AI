# Stages are authorized by durable intent written before their external effect.
$LabStages = @('Root','Private','Binary','Probe','SERVICE_CREATE_INTENT','Configure','Start')
function Invoke-LabInstall {
    foreach ($stage in $LabStages) {
        Set-LabStage $stage
        Invoke-LabStage $stage
    }
    Set-LabStage 'SERVICE_READY'
}
function Invoke-LabCleanup {
    # Validate the entire observed resource set before the first deletion.
    Assert-CleanupAllowed
    foreach ($resource in @('Service','Evidence','Backup','Marker','Probe','Binary','Private','Journal','Root')) {
        Remove-LabResource $resource
    }
}

function Invoke-LabInstallWithCompensation {
    try { Invoke-LabInstall }
    catch {
        $originalError = $_
        try { Invoke-LabCleanup } catch { Write-Warning "Compensation refused or failed: $_" }
        throw $originalError
    }
}

function Test-LabDpapiRejection([string]$Marker,[string]$Nonce,[string]$Digest) {
    $Nonce -cmatch '^[0-9a-f]{32}$' -and $Digest -cmatch '^[0-9A-F]{64}$' -and
        $Marker -ceq "DPAPI_UNPROTECT_FAILED $Nonce $Digest"
}
