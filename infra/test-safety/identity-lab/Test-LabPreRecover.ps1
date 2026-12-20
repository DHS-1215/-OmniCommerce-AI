param(
    [Parameter(Mandatory)][string]$Assembly,
    [Parameter(Mandatory)][string]$LegacyAssembly
)
$ErrorActionPreference = 'Stop'
$launcher = Join-Path $PSScriptRoot 'Invoke-ElevatedLab.ps1'
$tokens = $null
$errors = $null
$ast = [Management.Automation.Language.Parser]::ParseFile($launcher,[ref]$tokens,[ref]$errors)
if ($errors) { throw ($errors | Out-String) }
foreach ($key in 'legacyServiceName','legacyRegistration','legacyImage','legacyVolumeId','legacyFileId',
    'legacyRootFileId','legacyPrivateFileId','LEGACY_INSTALLED_ARTIFACT_HASH','RECOVERY_EXECUTOR_HASH',
    'caller','serviceSddl','probeBytes') {
    $assignment = $ast.Find({
        param($node)
        $node -is [Management.Automation.Language.AssignmentStatementAst] -and $node.Left.Extent.Text -ceq ('$'+$key)
    },$false)
    . ([scriptblock]::Create($assignment.Extent.Text))
}
if ($legacyVolumeId -cne '145D0CFB' -or $legacyFileId -cne '001A0000000C6D6A' -or
    $legacyRootFileId -cne '002D0000000C6262' -or $legacyPrivateFileId -cne '00460000000C65A7') {
    throw 'FIX-008 binding differs from acquired evidence'
}
'FIX008_IDENTITY_BINDING PASS'
foreach ($fn in 'Get-BytesHash','Assert-PlainPath','Get-ExecutorPayload','Import-PreRecoverSource') {
    $node = $ast.Find({
        param($item)
        $item -is [Management.Automation.Language.FunctionDefinitionAst] -and $item.Name -ceq $fn
    },$false)
    . ([scriptblock]::Create($node.Extent.Text))
}
$core = Join-Path $PSScriptRoot 'Lab-Lifecycle.ps1'
. (Import-PreRecoverSource)
$source = $Assembly
Import-LegacyReadOnlyHelpers

$name = $legacyServiceName
$system = [Security.Principal.SecurityIdentifier]::new('S-1-5-18')
$stopped = $true
$descriptorDrift = $false
$reportedRegistration = $legacyRegistration
$script:queryCount = 0
$script:writeCount = 0
function Invoke-SC([string[]]$Parts) {
    if ($Parts.Count -ne 2 -or $Parts[1] -cne $legacyServiceName -or $Parts[0] -cnotin @('qc','queryex','qsidtype')) {
        $script:writeCount++
        throw 'Unexpected SCM call'
    }
    $script:queryCount++
    switch ($Parts[0]) {
        'qc' {
            "SERVICE_NAME : $legacyServiceName"
            "DISPLAY_NAME : $legacyServiceName"+"_$reportedRegistration"
            "BINARY_PATH_NAME : $legacyImage"
            "SERVICE_START_NAME : NT SERVICE\$legacyServiceName"
            'TYPE : 10  WIN32_OWN_PROCESS'
            'START_TYPE : 3   DEMAND_START'
        }
        'queryex' {
            if ($stopped) { 'STATE : 1  STOPPED'; 'PID : 0' }
            else { 'STATE : 4  RUNNING'; 'PID : 123' }
        }
        'qsidtype' { 'SERVICE_SID_TYPE: UNRESTRICTED' }
    }
}
function Get-LegacyServiceSid { [Security.Principal.SecurityIdentifier]::new('S-1-5-18') }
function Read-LegacyServiceDescriptor {
    $actualSddl = ('O:SY'+$serviceSddl).Replace(';;GA;;;',';;0x000F01FF;;;')
    if ($descriptorDrift) { $actualSddl = $actualSddl.Replace(';;CCLC;;;',';;CCDCLC;;;') }
    [Security.AccessControl.RawSecurityDescriptor]::new($actualSddl)
}
foreach ($forbidden in 'Invoke-LabRecovery','Invoke-LabCleanup','Recover-LabPublications','Resume-JournalPublication',
    'Save-LabState','Remove-LabFile','Start-Lab','Set-Acl','Remove-Item','Move-Item','Set-Content') {
    Set-Item -Path "Function:$forbidden" -Value { $script:writeCount++; throw 'Unexpected write or lifecycle call' }
}
function Snapshot-Files {
    foreach ($item in Get-ChildItem -LiteralPath $root -Recurse -Force | Sort-Object FullName) {
        $h = [Ws01ReadOnlyNtfs]::new($item.FullName,$item.PSIsContainer)
        try {
            $checksum = if (!$item.PSIsContainer) { $h.Hash() }
            '{0}|{1}|{2}|{3}' -f $item.FullName,$h.Identity,$checksum,$h.Descriptor().GetSddlForm('Owner,Access')
        } finally { $h.Dispose() }
    }
}
function Expect-Status($Status,$Reason) {
    $result = Invoke-PreRecover
    if ($result.Status -cne $Status -or ($Reason -and $result.Reason -notlike "*$Reason*")) {
        throw "Unexpected result: $($result | ConvertTo-Json -Compress)"
    }
}

$root = Join-Path $env:TEMP ('WS01PreRecover_'+[guid]::NewGuid().ToString('N'))
$private = Join-Path $root 'private'
$binary = Join-Path $root 'IdentityLab.exe'
$legacyImage = $binary
$journal = Join-Path $root 'phase.txt'
$probe = Join-Path $root 'acl-probe.txt'
$cleanupReceipt = $root+'.cleanup-receipt'
$pending = $journal+'.publication'
$unknown = Join-Path $private 'evidence.bin'
[void][IO.Directory]::CreateDirectory($private)
try {
    [IO.File]::Copy($LegacyAssembly,$binary)
    [IO.File]::WriteAllBytes($probe,$probeBytes)
    [IO.File]::WriteAllText($journal,'{}')
    $id = @{}
    foreach ($path in $root,$private,$binary,$probe,$journal) {
        $h = [Ws01ReadOnlyNtfs]::new($path,[IO.Directory]::Exists($path))
        try { $id[$path] = $h.Identity } finally { $h.Dispose() }
    }
    # Fixture IDs only: never assigned back to production.
    $legacyVolumeId,$legacyFileId = $id[$binary].Split(':')
    $legacyRootFileId = $id[$root].Split(':')[1]
    $legacyPrivateFileId = $id[$private].Split(':')[1]
    $receipt = [ordered]@{
        Schema=2; Run=$name; ServiceInstance=$legacyRegistration; Stage='Configure'
        Root=$id[$root]; Private=$id[$private]; JournalId=$id[$journal]
        ServiceOriginal='O:SYD:(A;;GA;;;SY)'; ServiceExpected=('O:SY'+$serviceSddl)
        Artifacts=[ordered]@{'IdentityLab.exe'=$id[$binary]; 'acl-probe.txt'=$id[$probe]}
    }
    [IO.File]::WriteAllText($journal,($receipt | ConvertTo-Json -Compress))
    $policies = @{
        'True|ReadAndExecute'=(Get-Acl -LiteralPath $root)
        'True|Modify'=(Get-Acl -LiteralPath $private)
        'False|ReadAndExecute'=(Get-Acl -LiteralPath $binary)
        'False|'=(Get-Acl -LiteralPath $journal)
    }
    function Get-Descriptor([bool]$Directory,[string]$Rights) { $policies["$Directory|$Rights"] }
    $before = @(Snapshot-Files) -join [Environment]::NewLine
    $queriesBefore = $script:queryCount
    Expect-Status 'RECOVER_READY' ''
    $after = @(Snapshot-Files) -join [Environment]::NewLine
    if ($before -cne $after -or $script:queryCount -ne ($queriesBefore+6) -or !$stopped -or $script:writeCount) {
        throw 'PreRecover changed state or missed service brackets'
    }
    'MAPPED_DESCRIPTOR_SCHEMA2_AND_REAL_NTFS_READY PASS'
    'FILE_HASH_FILE_ID_ACL_AND_MOCK_SCM_UNCHANGED PASS'

    $old = $legacyVolumeId
    $legacyVolumeId = '00000000'
    Expect-Status 'RECOVER_BLOCKED' 'directory identity'
    $legacyVolumeId = $old
    $old = $legacyFileId
    $legacyFileId = '0000000000000001'
    Expect-Status 'RECOVER_BLOCKED' 'EXE identity'
    $legacyFileId = $old
    'WRONG_VOLUME_AND_FILE_ID SAFE_REFUSAL'

    $source = $LegacyAssembly
    Expect-Status 'RECOVER_BLOCKED' 'Binary provenance'
    $source = $Assembly
    $old = $LEGACY_INSTALLED_ARTIFACT_HASH
    $LEGACY_INSTALLED_ARTIFACT_HASH = $RECOVERY_EXECUTOR_HASH
    Expect-Status 'RECOVER_BLOCKED' 'EXE identity, size or hash'
    $LEGACY_INSTALLED_ARTIFACT_HASH = $old
    'FIX005_FIX006_HASH_CONFUSION SAFE_REFUSAL'

    $old = $policies['False|ReadAndExecute']
    $different = Get-Acl -LiteralPath $binary
    $different.SetAccessRuleProtection($true,$false)
    $policies['False|ReadAndExecute'] = $different
    Expect-Status 'RECOVER_BLOCKED' 'ACL mismatch: EXE'
    $policies['False|ReadAndExecute'] = $old
    'ACL_MISMATCH SAFE_REFUSAL'

    $reportedRegistration = 'ffffffffffffffffffffffffffffffff'
    Expect-Status 'RECOVER_BLOCKED' 'Service identity mismatch'
    $reportedRegistration = $legacyRegistration
    $stopped = $false
    Expect-Status 'RECOVER_BLOCKED' 'not stopped'
    $stopped = $true
    'WRONG_SERVICE_AND_RUNNING_STATE SAFE_REFUSAL'
    $descriptorDrift = $true
    Expect-Status 'RECOVER_BLOCKED' 'service security descriptor mismatch'
    $descriptorDrift = $false
    'SERVICE_DESCRIPTOR_DRIFT SAFE_REFUSAL'

    [IO.File]::WriteAllText($unknown,'sentinel must never be opened')
    $exclusive = [IO.File]::Open($unknown,'Open','Read','None')
    try { Expect-Status 'MANUAL_RECOVERY_REQUIRED' 'unapproved entry' }
    finally { $exclusive.Dispose(); [IO.File]::Delete($unknown) }
    [IO.File]::WriteAllText($pending,'untrusted receipt')
    try { Expect-Status 'MANUAL_RECOVERY_REQUIRED' 'unfinished journal publication' }
    finally { [IO.File]::Delete($pending) }
    if ($script:writeCount -ne 0) { throw 'PreRecover invoked a write, lifecycle or unexpected SCM interface' }
    'UNKNOWN_FILE_AND_UNFINISHED_PUBLICATION SAFE_REFUSAL'
    'WRITE_INTERFACES_CALLED=0'

    # Use the original installation ACL constructor for explicit ordered ACE mutations.
    $aclFactory = $ast.Find({
        param($item)
        $item -is [Management.Automation.Language.FunctionDefinitionAst] -and $item.Name -ceq 'Get-Descriptor'
    },$false)
    . ([scriptblock]::Create($aclFactory.Extent.Text))
    $admin = [Security.Principal.SecurityIdentifier]::new('S-1-5-32-544')
    $serviceSid = [Security.Principal.SecurityIdentifier]::new('S-1-5-80-1-2-3-4-5')
    $bits = (Get-Descriptor $false 'ReadAndExecute').GetSecurityDescriptorBinaryForm()
    foreach ($mutation in 'Owner','Flags','Order','Type','SID','Mask','Extra') {
        $raw = [Security.AccessControl.RawSecurityDescriptor]::new($bits,0)
        $acl = $raw.DiscretionaryAcl
        switch ($mutation) {
            'Owner' { $raw.Owner=$system }
            'Flags' { $raw.SetFlags('DiscretionaryAclPresent') }
            'Order' { $ace=$acl[0]; $acl.RemoveAce(0); $acl.InsertAce(1,$ace) }
            'Type' { $ace=$acl[0]; $acl[0]=[Security.AccessControl.CommonAce]::new(
                $ace.AceFlags,'AccessDenied',$ace.AccessMask,$ace.SecurityIdentifier,$false,$null) }
            'SID' { $acl[0].SecurityIdentifier=$serviceSid }
            'Mask' { $acl[2].AccessMask=$acl[2].AccessMask -bor 2 }
            'Extra' { $acl.InsertAce($acl.Count,$acl[0]) }
        }
        try { Assert-LegacyOrderedAcl $raw $false 'ReadAndExecute' $mutation; throw 'Expected ACL rejection' }
        catch { if ($_.Exception.Message -cne "Legacy ACL mismatch: $mutation") { throw } }
        "ORDERED_ACL_$mutation SAFE_REFUSAL"
    }
} finally {
    foreach ($path in $unknown,$pending,$journal,$probe,$binary) { [IO.File]::Delete($path) }
    [IO.Directory]::Delete($private)
    [IO.Directory]::Delete($root)
}
