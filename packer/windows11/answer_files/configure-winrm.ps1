# First-logon: open WinRM (HTTP, basic) so Packer can connect. Build-time only; the box keeps
# WinRM for Vagrant, which is expected on a Vagrant Windows box on a host-only lab network.
# Retries because the NIC and the WinRM service can still be coming up at first logon.
$ErrorActionPreference = 'Continue'
Start-Transcript -Path C:\Windows\Temp\configure-winrm.log -Force | Out-Null
for ($i = 1; $i -le 10; $i++) {
  try {
    Get-NetConnectionProfile | Set-NetConnectionProfile -NetworkCategory Private -ErrorAction SilentlyContinue
    Enable-PSRemoting -Force -SkipNetworkProfileCheck -ErrorAction Stop
    winrm set winrm/config/service '@{AllowUnencrypted="true"}'
    winrm set winrm/config/service/auth '@{Basic="true"}'
    winrm set winrm/config '@{MaxTimeoutms="1800000"}'
    winrm set winrm/config/winrs '@{MaxMemoryPerShellMB="2048"}'
    if (-not (Get-NetFirewallRule -Name 'WinRM-HTTP-In-Packer' -ErrorAction SilentlyContinue)) {
      New-NetFirewallRule -Name 'WinRM-HTTP-In-Packer' -DisplayName 'WinRM HTTP (build)' -Protocol TCP -LocalPort 5985 -Action Allow -Profile Any | Out-Null
    }
    Set-Service -Name WinRM -StartupType Automatic
    Restart-Service WinRM
    break
  } catch {
    Write-Output "attempt $i failed: $_"
    Start-Sleep -Seconds 15
  }
}
Stop-Transcript | Out-Null
