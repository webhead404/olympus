<#
.SYNOPSIS
  Advanced audit policy + PowerShell/command-line logging so Windows emits the telemetry detections
  rely on (idempotent: re-applies the same settings).
#>
[CmdletBinding()]
param()
$ErrorActionPreference = 'Stop'
function Write-Step([string]$Message) { Write-Output "[olympus:windows_audit_policy] $Message" }

# Subcategory GUIDs, not names: names are localized and break on non-English images.
$policy = [ordered]@{
  '{0CCE9215-69AE-11D9-BED3-505054503030}' = 'Logon'
  '{0CCE9216-69AE-11D9-BED3-505054503030}' = 'Logoff'
  '{0CCE9217-69AE-11D9-BED3-505054503030}' = 'Account Lockout'
  '{0CCE921B-69AE-11D9-BED3-505054503030}' = 'Special Logon'
  '{0CCE922B-69AE-11D9-BED3-505054503030}' = 'Process Creation'
  '{0CCE922C-69AE-11D9-BED3-505054503030}' = 'Process Termination'
  '{0CCE9227-69AE-11D9-BED3-505054503030}' = 'Other Object Access Events'
  '{0CCE9228-69AE-11D9-BED3-505054503030}' = 'Sensitive Privilege Use'
  '{0CCE9235-69AE-11D9-BED3-505054503030}' = 'User Account Management'
  '{0CCE9237-69AE-11D9-BED3-505054503030}' = 'Security Group Management'
  '{0CCE922F-69AE-11D9-BED3-505054503030}' = 'Audit Policy Change'
  '{0CCE9242-69AE-11D9-BED3-505054503030}' = 'Kerberos Authentication Service'
  '{0CCE9240-69AE-11D9-BED3-505054503030}' = 'Kerberos Service Ticket Operations'
  '{0CCE923F-69AE-11D9-BED3-505054503030}' = 'Credential Validation'
  '{0CCE9226-69AE-11D9-BED3-505054503030}' = 'Filtering Platform Connection'
  '{0CCE9245-69AE-11D9-BED3-505054503030}' = 'Removable Storage'
  '{0CCE9212-69AE-11D9-BED3-505054503030}' = 'System Integrity'
  '{0CCE9211-69AE-11D9-BED3-505054503030}' = 'Security System Extension'
  '{0CCE9223-69AE-11D9-BED3-505054503030}' = 'Handle Manipulation'
  '{0CCE921D-69AE-11D9-BED3-505054503030}' = 'File System'
  '{0CCE921E-69AE-11D9-BED3-505054503030}' = 'Registry'
  '{0CCE9244-69AE-11D9-BED3-505054503030}' = 'Detailed File Share'
}
foreach ($guid in $policy.Keys) {
  Write-Step "audit $($policy[$guid])"
  & auditpol.exe /set /subcategory:$guid /success:enable /failure:enable | Out-Null
  if ($LASTEXITCODE -ne 0) { throw "auditpol failed for $($policy[$guid])" }
}

function Set-RegDword([string]$Path, [string]$Name, [int]$Value) {
  New-Item -Path $Path -Force | Out-Null
  Set-ItemProperty -Path $Path -Name $Name -Value $Value -Type DWord
}
Write-Step 'Command line in process creation events (4688)'
Set-RegDword 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Policies\System\Audit' 'ProcessCreationIncludeCmdLine_Enabled' 1
Write-Step 'Force advanced audit policy over legacy categories'
Set-ItemProperty 'HKLM:\SYSTEM\CurrentControlSet\Control\Lsa' -Name 'SCENoApplyLegacyAuditPolicy' -Value 1 -Type DWord
Write-Step 'PowerShell script block + module logging'
Set-RegDword 'HKLM:\SOFTWARE\Policies\Microsoft\Windows\PowerShell\ScriptBlockLogging' 'EnableScriptBlockLogging' 1
Set-RegDword 'HKLM:\SOFTWARE\Policies\Microsoft\Windows\PowerShell\ModuleLogging' 'EnableModuleLogging' 1
New-Item 'HKLM:\SOFTWARE\Policies\Microsoft\Windows\PowerShell\ModuleLogging\ModuleNames' -Force | Out-Null
Set-ItemProperty 'HKLM:\SOFTWARE\Policies\Microsoft\Windows\PowerShell\ModuleLogging\ModuleNames' -Name '*' -Value '*'
Write-Step 'Bigger Security / PowerShell logs (1 GB / 256 MB)'
& wevtutil.exe sl Security /ms:1073741824
& wevtutil.exe sl 'Microsoft-Windows-PowerShell/Operational' /ms:268435456
Write-Step 'done'
