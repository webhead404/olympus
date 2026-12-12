<#
.SYNOPSIS
  Install Sysmon (or refresh its config) from Sysinternals + a community config (idempotent).
.NOTES
  Env: OLYMPUS_SYSMON_URL, OLYMPUS_SYSMON_CONFIG_URL
#>
[CmdletBinding()]
param()
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
function Write-Step([string]$Message) { Write-Output "[olympus:sysmon] $Message" }

$root = 'C:\ProgramData\Olympus\sysmon'
New-Item -ItemType Directory -Force $root | Out-Null
$zipUrl = if ($env:OLYMPUS_SYSMON_URL) { $env:OLYMPUS_SYSMON_URL } else { 'https://download.sysinternals.com/files/Sysmon.zip' }
$cfgUrl = if ($env:OLYMPUS_SYSMON_CONFIG_URL) { $env:OLYMPUS_SYSMON_CONFIG_URL } else { 'https://raw.githubusercontent.com/SwiftOnSecurity/sysmon-config/master/sysmonconfig-export.xml' }

# Sysmon64a.exe is the native ARM64 build; Sysmon64.exe for x64.
$exeName = if ($env:PROCESSOR_ARCHITECTURE -eq 'ARM64') { 'Sysmon64a.exe' } else { 'Sysmon64.exe' }
$exe = Join-Path $root $exeName
$cfg = Join-Path $root 'sysmonconfig.xml'

Write-Step "Fetching config from $cfgUrl"
Invoke-WebRequest -UseBasicParsing -Uri $cfgUrl -OutFile $cfg

$svc = Get-Service -Name 'Sysmon64', 'Sysmon64a', 'Sysmon' -ErrorAction SilentlyContinue | Select-Object -First 1
if ($svc) {
  Write-Step "Sysmon present ($($svc.Name)); applying config"
  if (-not (Test-Path $exe)) { $exe = Join-Path $env:SystemRoot "$($svc.Name).exe" }
  & $exe -c $cfg | Out-Null
} else {
  Write-Step "Downloading Sysmon from $zipUrl"
  $zip = Join-Path $root 'Sysmon.zip'
  Invoke-WebRequest -UseBasicParsing -Uri $zipUrl -OutFile $zip
  Expand-Archive -Path $zip -DestinationPath $root -Force
  Write-Step "Installing $exeName"
  & $exe -accepteula -i $cfg | Out-Null
}
if ($LASTEXITCODE -ne 0) { throw "Sysmon exited with $LASTEXITCODE" }
Write-Step 'done'
