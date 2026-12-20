param([Parameter(Mandatory)][string]$Assembly)
$ErrorActionPreference = 'Stop'
[void][Reflection.Assembly]::Load([IO.File]::ReadAllBytes($Assembly))
$fixture = Get-Content -LiteralPath (Join-Path $PSScriptRoot 'ServiceDescriptor-Forensic-002.json') -Raw | ConvertFrom-Json

function New-Descriptor([string]$MaskField) {
    $dacl = [Security.AccessControl.RawAcl]::new(2,$fixture.aces.Count)
    $i = 0
    foreach ($row in $fixture.aces) {
        if ($row.index -ne $i -or $row.type -ne 'AccessAllowed') { throw 'Unexpected forensic ACE' }
        $sid = [Security.Principal.SecurityIdentifier]::new($row.sid)
        $mask = [Convert]::ToInt32($row.$MaskField.Substring(2),16)
        $dacl.InsertAce($i,[Security.AccessControl.CommonAce]::new($row.flags,'AccessAllowed',$mask,$sid,$false,$null))
        $i++
    }
    if (!$fixture.daclPresent -or !$fixture.daclProtected -or $fixture.nullDacl) { throw 'Unexpected forensic DACL' }
    [Security.AccessControl.RawSecurityDescriptor]::new('DiscretionaryAclPresent,DiscretionaryAclProtected',
        [Security.Principal.SecurityIdentifier]::new($fixture.owner),$null,$null,$dacl)
}
$expected = New-Descriptor 'expectedMask'
$actual = New-Descriptor 'actualMask'
if ($expected.GetSddlForm('Owner,Access') -ceq $actual.GetSddlForm('Owner,Access')) { throw 'Fixture lost the original mismatch' }
# The production expectation comes from persisted SDDL, while observed data is parsed from binary.
$expected = [Security.AccessControl.RawSecurityDescriptor]::new($expected.GetSddlForm('Owner,Access'))
$bytes = [byte[]]::new($actual.BinaryLength)
$actual.GetBinaryForm($bytes,0)
$actual = [Security.AccessControl.RawSecurityDescriptor]::new($bytes,0)
1..3 | ForEach-Object {
    if (![LabNative]::ServiceDescriptorsMatch($expected,$actual)) { throw "Forensic match failed on iteration $_" }
}
if ($expected.DiscretionaryAcl[2].AccessMask -ne 5 -or $actual.DiscretionaryAcl[2].AccessMask -ne 5) { throw 'User ACE changed' }
'FORENSIC_MAPPING_AND_REPEAT PASS'

$cases = [ordered]@{
    Owner = { $d.Owner = [Security.Principal.SecurityIdentifier]::new('S-1-5-32-544') }
    Protected = { $d.SetFlags('DiscretionaryAclPresent') }
    AutoInherited = { $d.SetFlags('DiscretionaryAclPresent,DiscretionaryAclProtected,DiscretionaryAclAutoInherited') }
    MissingDacl = { $d.DiscretionaryAcl = $null; $d.SetFlags('None') }
    NullDacl = { $d.DiscretionaryAcl = $null; $d.SetFlags('DiscretionaryAclPresent,DiscretionaryAclProtected') }
    ExtraAce = { $a.InsertAce(3,$a[2]) }
    MissingAce = { $a.RemoveAce(2) }
    AceOrder = { $first=$a[0]; $a.RemoveAce(0); $a.InsertAce(1,$first) }
    AceSID = { $a[2].SecurityIdentifier = [Security.Principal.SecurityIdentifier]::new('S-1-5-11') }
    AceType = { $ace=$a[2]; $a[2]=[Security.AccessControl.CommonAce]::new(0,'AccessDenied',5,$ace.SecurityIdentifier,$false,$null) }
    AceFlags = { $a[2].AceFlags = 'Inherited' }
    UserGrant = { $a[2].AccessMask = 7 }
    SystemGrant = { $a[0].AccessMask = 0x001F01FF }
    AdministratorsGrant = { $a[1].AccessMask = 0x001F01FF }
    UnknownAce = {
        $type = [Enum]::ToObject([Security.AccessControl.AceType],[byte]42)
        $a[2]=[Security.AccessControl.CustomAce]::new($type,0,$null)
    }
}
$d = New-Descriptor 'actualMask'
$a = $d.DiscretionaryAcl
& $cases.UnknownAce
if ([LabNative]::ServiceDescriptorsMatch($d,$d)) { throw 'Identical unknown ACE accepted' }
'IDENTICAL_UNKNOWN_ACE SAFE_REFUSAL'
foreach ($mapping in @(
    @{ Generic='80000000'; Concrete=0x0002008D }
    @{ Generic='40000000'; Concrete=0x00020002 }
    @{ Generic='20000000'; Concrete=0x00020170 }
)) {
    $left = New-Descriptor 'expectedMask'
    $right = New-Descriptor 'actualMask'
    $left.DiscretionaryAcl[2].AccessMask = [Convert]::ToInt32($mapping.Generic,16) -bor 5
    $right.DiscretionaryAcl[2].AccessMask = $mapping.Concrete -bor 5
    if (![LabNative]::ServiceDescriptorsMatch($left,$right)) { throw "Service generic mapping failed: $($mapping.Generic)" }
    "SERVICE_GENERIC_$($mapping.Generic) PASS"
}
foreach ($case in $cases.GetEnumerator()) {
    $d = [Security.AccessControl.RawSecurityDescriptor]::new($bytes,0)
    $a = $d.DiscretionaryAcl
    & $case.Value
    if ([LabNative]::ServiceDescriptorsMatch($expected,$d)) { throw "Unexpected allow: $($case.Key)" }
    "$($case.Key) SAFE_REFUSAL"
}
$objectExpected = New-Descriptor 'expectedMask'
$objectActual = New-Descriptor 'actualMask'
$guid = [guid]'8d585c22-813b-4450-84d8-a9dcb997ea99'
foreach ($descriptor in @($objectExpected,$objectActual)) {
    $next = [Security.AccessControl.RawAcl]::new(4,3)
    $old = $descriptor.DiscretionaryAcl
    $next.InsertAce(0,[Security.AccessControl.ObjectAce]::new(0,'AccessAllowed',$old[0].AccessMask,
        $old[0].SecurityIdentifier,'ObjectAceTypePresent',$guid,[guid]::Empty,$false,$null))
    $next.InsertAce(1,$old[1])
    $next.InsertAce(2,$old[2])
    $descriptor.DiscretionaryAcl = $next
}
if (![LabNative]::ServiceDescriptorsMatch($objectExpected,$objectActual)) { throw 'Matching object ACE rejected' }
$objectActual.DiscretionaryAcl[0].ObjectAceType = [guid]::Empty
if ([LabNative]::ServiceDescriptorsMatch($objectExpected,$objectActual)) { throw 'Different object ACE GUID accepted' }
'OBJECT_ACE_GUID PASS'
"DESCRIPTOR_CHECKS=$($cases.Count + 11)"
