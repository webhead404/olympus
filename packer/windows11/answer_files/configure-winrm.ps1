# First-logon: open WinRM (HTTP, basic) so Packer can connect. Build-time only; the box keeps
# WinRM for Vagrant, which is expected on a Vagrant Windows box on a host-only lab network.
$ErrorActionPreference = 'Stop'
Get-NetConnectionProfile | Set-NetConnectionProfile -NetworkCategory Private
Enable-PSRemoting -Force -SkipNetworkProfileCheck
winrm set winrm/config/service '@{AllowUnencrypted="true"}'
winrm set winrm/config/service/auth '@{Basic="true"}'
winrm set winrm/config '@{MaxTimeoutms="1800000"}'
winrm set winrm/config/winrs '@{MaxMemoryPerShellMB="2048"}'
New-NetFirewallRule -Name 'WinRM-HTTP-In-Packer' -DisplayName 'WinRM HTTP (build)' -Protocol TCP -LocalPort 5985 -Action Allow -Profile Any | Out-Null
Set-Service -Name WinRM -StartupType Automatic
Restart-Service WinRM
