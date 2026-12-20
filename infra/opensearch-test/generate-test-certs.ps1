#Requires -Version 7.0
<#
Creates a new test CA, node, admin and health certificate set, or checks an
existing complete set. Run only after explicit approval. Never overwrites a set.
The resulting directory is ignored by Git; its ACL is protected before keys
are created. Docker Desktop bind-mount access and ACL enforcement require
separate verification before use.
#>
param([Parameter(Mandatory)][ValidatePattern('^ws01os[0-9a-f]{12}$')][string] $RunId, [switch] $Check)
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

$repo = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '../..')).Path
$root = Join-Path $repo '.ws01-secrets'
$target = Join-Path $root $RunId
$openssl = (Get-Command openssl -CommandType Application -ErrorAction Stop).Source

function Invoke-OpenSsl([string[]] $OpenSslArgs) {
    $result = & $openssl @OpenSslArgs 2>&1
    if ($LASTEXITCODE -ne 0) { throw 'OpenSSL failed; no key material is included in this error.' }
    return $result
}

function Assert-Certificate([string] $Name, [string] $ExpectedSubject, [string] $CaFile) {
    $cert = Join-Path $target "$Name/$Name.pem"
    $key = Join-Path $target "$Name/$Name-key.pem"
    if (!(Test-Path -LiteralPath $cert -PathType Leaf) -or !(Test-Path -LiteralPath $key -PathType Leaf)) {
        throw "Missing $Name certificate or key; refusing to replace existing material."
    }
    $subject = (Invoke-OpenSsl @('x509','-in',$cert,'-noout','-subject','-nameopt','RFC2253')) -join ''
    if ($subject -ne "subject=$ExpectedSubject") { throw "Unexpected $Name certificate subject." }
    $null = Invoke-OpenSsl @('x509','-in',$cert,'-noout','-checkend','86400')
    $null = Invoke-OpenSsl @('verify','-CAfile',$CaFile,$cert)
    $certPub = (Invoke-OpenSsl @('x509','-in',$cert,'-noout','-pubkey')) -join "`n"
    $keyPub = (Invoke-OpenSsl @('pkey','-in',$key,'-pubout')) -join "`n"
    if ($certPub -ne $keyPub) { throw "$Name certificate and key do not match." }
}

function Assert-Set {
    $allowed = @([System.Security.Principal.WindowsIdentity]::GetCurrent().User.Value, 'S-1-5-18')
    $rootAcl = Get-Acl -LiteralPath $root
    if (!$rootAcl.AreAccessRulesProtected) { throw 'Secret root ACL inherits permissions.' }
    $entries = @(Get-Item -LiteralPath $root) + @(Get-ChildItem -LiteralPath $root -Force -Recurse)
    foreach ($entry in $entries) {
        if ($entry.Attributes -band [System.IO.FileAttributes]::ReparsePoint) { throw 'Reparse points are not permitted in the secret directory.' }
        $rules = (Get-Acl -LiteralPath $entry.FullName).GetAccessRules($true, $true, [System.Security.Principal.SecurityIdentifier])
        foreach ($rule in $rules) {
            if ($rule.AccessControlType -eq 'Allow' -and $rule.IdentityReference.Value -notin $allowed) {
                throw 'Secret directory contains an unexpected allowed identity.'
            }
        }
    }
    $ca = Join-Path $target 'public/ca.pem'
    if (!(Test-Path -LiteralPath $ca -PathType Leaf)) { throw 'Missing test CA certificate.' }
    $caSubject = (Invoke-OpenSsl @('x509','-in',$ca,'-noout','-subject','-nameopt','RFC2253')) -join ''
    if ($caSubject -ne 'subject=CN=ws01-test-ca,O=OmniCommerce-Test') { throw 'Unexpected test CA subject.' }
    $null = Invoke-OpenSsl @('x509','-in',$ca,'-noout','-checkend','86400')
    $null = Invoke-OpenSsl @('verify','-CAfile',$ca,$ca)
    $caPub = (Invoke-OpenSsl @('x509','-in',$ca,'-noout','-pubkey')) -join "`n"
    $caKeyPub = (Invoke-OpenSsl @('pkey','-in',(Join-Path $target 'ca/ca-key.pem'),'-pubout')) -join "`n"
    if ($caPub -ne $caKeyPub) { throw 'Test CA certificate and key do not match.' }
    Assert-Certificate 'node' 'CN=opensearch,O=OmniCommerce-Test' $ca
    Assert-Certificate 'admin' 'CN=ws01-admin,O=OmniCommerce-Test' $ca
    Assert-Certificate 'health' 'CN=ws01-health,O=OmniCommerce-Test' $ca
    $null = Invoke-OpenSsl @('verify','-CAfile',$ca,'-verify_hostname','opensearch',(Join-Path $target 'node/node.pem'))
    $null = Invoke-OpenSsl @('verify','-CAfile',$ca,'-verify_hostname','localhost',(Join-Path $target 'node/node.pem'))
    $null = Invoke-OpenSsl @('verify','-CAfile',$ca,'-purpose','sslserver',(Join-Path $target 'node/node.pem'))
    $null = Invoke-OpenSsl @('verify','-CAfile',$ca,'-purpose','sslclient',(Join-Path $target 'admin/admin.pem'))
    $null = Invoke-OpenSsl @('verify','-CAfile',$ca,'-purpose','sslclient',(Join-Path $target 'health/health.pem'))
    Write-Output 'Certificate subjects, signatures, validity, keys and node DNS names checked.'
}

if ($Check) {
    if (!(Test-Path -LiteralPath $target -PathType Container)) { throw 'Certificate set does not exist.' }
    Assert-Set
    return
}
if (Test-Path -LiteralPath $target) { throw 'Run certificate directory already exists; refusing to overwrite it.' }

# Create the empty directory, remove inherited access, then generate any keys.
$identity = [System.Security.Principal.WindowsIdentity]::GetCurrent().User
$system = [System.Security.Principal.SecurityIdentifier]::new('S-1-5-18')
if (!(Test-Path -LiteralPath $root)) {
    $null = New-Item -ItemType Directory -Path $root
    $acl = New-Object System.Security.AccessControl.DirectorySecurity
    $acl.SetAccessRuleProtection($true, $false)
    foreach ($sid in @($identity, $system)) {
        $rule = [System.Security.AccessControl.FileSystemAccessRule]::new(
            $sid, 'FullControl', 'ContainerInherit,ObjectInherit', 'None', 'Allow')
        $acl.AddAccessRule($rule)
    }
    Set-Acl -LiteralPath $root -AclObject $acl
}
$rootItem = Get-Item -LiteralPath $root -Force
if ($rootItem.Attributes -band [System.IO.FileAttributes]::ReparsePoint) { throw 'Secret root cannot be a reparse point.' }
$rootAcl = Get-Acl -LiteralPath $root
if (!$rootAcl.AreAccessRulesProtected) { throw 'Secret root ACL inherits permissions.' }
foreach ($rule in $rootAcl.GetAccessRules($true, $true, [System.Security.Principal.SecurityIdentifier])) {
    if ($rule.AccessControlType -eq 'Allow' -and $rule.IdentityReference.Value -notin @($identity.Value, $system.Value)) {
        throw 'Secret root permits an unexpected identity.'
    }
}
foreach ($dir in @('ca','public','node','admin','health')) {
    $null = New-Item -ItemType Directory -Path (Join-Path $target $dir) -Force
}
$caKey = Join-Path $target 'ca/ca-key.pem'
$ca = Join-Path $target 'public/ca.pem'
$reqConfig = Join-Path $target 'ca/openssl-req.cnf'
[System.IO.File]::WriteAllText($reqConfig, "[req]`ndistinguished_name=dn`nprompt=no`n[dn]`nCN=ws01-placeholder`n", [System.Text.UTF8Encoding]::new($false))
$null = Invoke-OpenSsl @('genpkey','-algorithm','RSA','-pkeyopt','rsa_keygen_bits:3072','-out',$caKey)
$null = Invoke-OpenSsl @('req','-new','-x509','-config',$reqConfig,'-sha256','-days','30','-key',$caKey,'-out',$ca,'-subj','/O=OmniCommerce-Test/CN=ws01-test-ca','-addext','basicConstraints=critical,CA:TRUE','-addext','keyUsage=critical,keyCertSign,cRLSign')
foreach ($name in @('node','admin','health')) {
    $cn = switch ($name) { node { 'opensearch' } admin { 'ws01-admin' } health { 'ws01-health' } }
    $key = Join-Path $target "$name/$name-key.pem"
    $csr = Join-Path $target "$name/$name.csr"
    $cert = Join-Path $target "$name/$name.pem"
    $ext = Join-Path $target "$name/extensions.cnf"
    $usage = if ($name -eq 'node') { "extendedKeyUsage=serverAuth,clientAuth`nsubjectAltName=DNS:opensearch,DNS:localhost" } else { 'extendedKeyUsage=clientAuth' }
    [System.IO.File]::WriteAllText($ext, "basicConstraints=critical,CA:FALSE`nkeyUsage=critical,digitalSignature,keyEncipherment`n$usage`n", [System.Text.UTF8Encoding]::new($false))
    $null = Invoke-OpenSsl @('genpkey','-algorithm','RSA','-pkeyopt','rsa_keygen_bits:3072','-out',$key)
    $null = Invoke-OpenSsl @('req','-new','-config',$reqConfig,'-sha256','-key',$key,'-out',$csr,'-subj',"/O=OmniCommerce-Test/CN=$cn")
    $null = Invoke-OpenSsl @('x509','-req','-sha256','-days','14','-in',$csr,'-CA',$ca,'-CAkey',$caKey,'-CAcreateserial','-out',$cert,'-extfile',$ext)
}
Assert-Set
