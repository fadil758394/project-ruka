# Run once on the trusted source PC while signed in as its owner.
$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot
$keys = Join-Path $root 'ruka-cloud-keys'
$marker = Join-Path $keys 'owner.sid'
$me = [Security.Principal.WindowsIdentity]::GetCurrent().User
$system = [Security.Principal.SecurityIdentifier]::new('S-1-5-18')
if ((Test-Path $marker) -and (Get-Content $marker -Raw).Trim() -ne $me.Value) {
    throw 'Already enrolled to another user'
}
$items = @(Get-Item -LiteralPath $keys)
if (Test-Path "$keys.rar") { $items += Get-Item -LiteralPath "$keys.rar" }
$children = @(Get-ChildItem -LiteralPath $keys -Force)
if (($items + $children) | Where-Object { $_.Attributes -band [IO.FileAttributes]::ReparsePoint }) {
    throw 'Unexpected link in key locations'
}
if (!(Test-Path (Join-Path $keys '.env'))) { throw 'Missing owner configuration' }
foreach ($item in $items) {
    $acl = Get-Acl -LiteralPath $item.FullName
    $acl.SetAccessRuleProtection($true, $false)
    foreach ($rule in @($acl.Access)) { $acl.RemoveAccessRuleSpecific($rule) }
    $flags = if ($item.PSIsContainer) { 'ContainerInherit,ObjectInherit' } else { 'None' }
    foreach ($sid in @($me, $system)) {
        $acl.AddAccessRule([Security.AccessControl.FileSystemAccessRule]::new(
            $sid, 'FullControl', $flags, 'None', 'Allow'))
    }
    Set-Acl -LiteralPath $item.FullName -AclObject $acl
}
foreach ($entry in ($items + $children)) {
    $rules = (Get-Acl -LiteralPath $entry.FullName).GetAccessRules($true, $true, [Security.Principal.SecurityIdentifier])
    if ($rules.Count -ne 2 -or ($rules | Where-Object { $_.IdentityReference.Value -notin @($me.Value, $system.Value) })) {
        throw 'Unexpected access rule'
    }
}
Set-Content -LiteralPath $marker -Value $me.Value -Encoding ascii
'Verified permissions for the owner and SYSTEM.'
