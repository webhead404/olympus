<#
.SYNOPSIS
  Lab posture for the Windows victim (idempotent). Despite the name this sets the *lab* baseline:
  RDP on, lab network trusted, Defender in the mode the scenario asks for.
.NOTES
  Env: OLYMPUS_DEFENDER_MODE = enabled | exclusions | disabled
       OLYMPUS_LAB_CIDR      = lab network, allowed through the host firewall
#>
[CmdletBinding()]
param()
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
function Write-Step([string]$Message) { Write-Output "[olympus:windows_hardening] $Message" }

$mode = if ($env:OLYMPUS_DEFENDER_MODE) { $env:OLYMPUS_DEFENDER_MODE } else { 'exclusions' }
$cidr = $env:OLYMPUS_LAB_CIDR

Write-Step 'Enabling RDP (NLA on)'
Set-ItemProperty 'HKLM:\System\CurrentControlSet\Control\Terminal Server' -Name fDenyTSConnections -Value 0
Set-ItemProperty 'HKLM:\System\CurrentControlSet\Control\Terminal Server\WinStations\RDP-Tcp' -Name UserAuthentication -Value 1
Enable-NetFirewallRule -DisplayGroup 'Remote Desktop' -ErrorAction SilentlyContinue

if ($cidr) {
  Write-Step "Trusting lab network $cidr on the host firewall"
  if (-not (Get-NetFirewallRule -Name 'Olympus-Lab-In' -ErrorAction SilentlyContinue)) {
    New-NetFirewallRule -Name 'Olympus-Lab-In' -DisplayName 'Olympus lab network' -Direction Inbound `
      -RemoteAddress $cidr -Action Allow -Profile Any | Out-Null
  }
}

Write-Step 'Lab network profile -> Private'
Get-NetConnectionProfile | Where-Object NetworkCategory -eq 'Public' |
  Set-NetConnectionProfile -NetworkCategory Private -ErrorAction SilentlyContinue

Write-Step 'Never expire the lab account password'
Get-LocalUser -Name vagrant -ErrorAction SilentlyContinue | Set-LocalUser -PasswordNeverExpires $true

$exclusions = @('C:\AtomicRedTeam', 'C:\ProgramData\Olympus', 'C:\Users\Public\sandcat.exe')
switch ($mode) {
  'enabled' {
    Write-Step 'Defender: fully enabled (detection-vs-prevention scenarios)'
    Set-MpPreference -DisableRealtimeMonitoring $false
    $exclusions | ForEach-Object { Remove-MpPreference -ExclusionPath $_ -ErrorAction SilentlyContinue }
  }
  'exclusions' {
    Write-Step 'Defender: enabled, with exclusions for emulation tooling'
    Set-MpPreference -DisableRealtimeMonitoring $false
    Add-MpPreference -ExclusionPath $exclusions
  }
  'disabled' {
    Write-Step 'Defender: real-time protection off (Tamper Protection must be off for this to stick)'
    Add-MpPreference -ExclusionPath $exclusions
    Set-MpPreference -DisableRealtimeMonitoring $true -MAPSReporting 0 -SubmitSamplesConsent 2
    # Once Defender is off it protects its own policy key, so a re-run can't recreate or rewrite it.
    # Real-time protection is already off at this point; the policy value is belt and braces.
    $pol = 'HKLM:\SOFTWARE\Policies\Microsoft\Windows Defender'
    try {
      if (-not (Test-Path $pol)) { New-Item $pol -Force | Out-Null }
      Set-ItemProperty $pol -Name DisableAntiSpyware -Value 1
    } catch {
      Write-Step "Defender policy key not writable ($($_.Exception.Message.Trim())); real-time protection is off regardless"
    }
  }
  default { throw "OLYMPUS_DEFENDER_MODE must be enabled, exclusions or disabled (got '$mode')" }
}
New-Item -ItemType Directory -Force 'C:\ProgramData\Olympus' | Out-Null
Write-Step 'done'
