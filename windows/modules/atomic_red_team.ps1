<#
.SYNOPSIS
  Install Invoke-AtomicRedTeam + atomics from the official redcanaryco sources (idempotent).
.NOTES
  Env: OLYMPUS_INVOKE_ART_BRANCH, OLYMPUS_ATOMICS_BRANCH
#>
[CmdletBinding()]
param()
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
function Write-Step([string]$Message) { Write-Output "[olympus:atomic_red_team] $Message" }

$root = 'C:\AtomicRedTeam'
$invokeRef = if ($env:OLYMPUS_INVOKE_ART_BRANCH) { $env:OLYMPUS_INVOKE_ART_BRANCH } else { 'master' }
$atomicsRef = if ($env:OLYMPUS_ATOMICS_BRANCH) { $env:OLYMPUS_ATOMICS_BRANCH } else { 'master' }
New-Item -ItemType Directory -Force $root | Out-Null
# Archives are staged under $root (a Defender exclusion in the default mode): the atomics archive holds
# attack samples that Defender can block when it lands in %TEMP%.
$stage = Join-Path $root '_dl'
New-Item -ItemType Directory -Force $stage | Out-Null

if (-not (Get-PackageProvider -ListAvailable -Name NuGet -ErrorAction SilentlyContinue)) {
  Install-PackageProvider -Name NuGet -MinimumVersion 2.8.5.201 -Force | Out-Null
}
if (-not (Get-Module -ListAvailable -Name powershell-yaml)) {
  Write-Step 'Installing powershell-yaml'
  Install-Module -Name powershell-yaml -Scope AllUsers -Force
}

$moduleDir = Join-Path $root 'invoke-atomicredteam'
if (-not (Test-Path (Join-Path $moduleDir 'Invoke-AtomicRedTeam.psd1'))) {
  Write-Step "Fetching Invoke-AtomicRedTeam ($invokeRef)"
  $zip = Join-Path $stage 'invoke-art.zip'
  Invoke-WebRequest -UseBasicParsing -Uri "https://github.com/redcanaryco/invoke-atomicredteam/archive/$invokeRef.zip" -OutFile $zip
  Expand-Archive $zip -DestinationPath $stage -Force
  Move-Item (Join-Path $stage "invoke-atomicredteam-$invokeRef") $moduleDir -Force
  Remove-Item $zip
}

if (-not (Test-Path (Join-Path $root 'atomics\Indexes'))) {
  Write-Step "Fetching atomics ($atomicsRef)"
  $zip = Join-Path $stage 'atomics.zip'
  Invoke-WebRequest -UseBasicParsing -Uri "https://github.com/redcanaryco/atomic-red-team/archive/$atomicsRef.zip" -OutFile $zip
  Add-Type -AssemblyName System.IO.Compression.FileSystem
  $archive = [IO.Compression.ZipFile]::OpenRead($zip)
  try {
    # Only atomics/ is needed; the full repo is several hundred MB.
    $prefix = "atomic-red-team-$atomicsRef/atomics/"
    foreach ($entry in $archive.Entries | Where-Object { $_.FullName.StartsWith($prefix) -and $_.Name }) {
      $dest = Join-Path $root ('atomics\' + $entry.FullName.Substring($prefix.Length).Replace('/', '\'))
      New-Item -ItemType Directory -Force (Split-Path $dest) | Out-Null
      [IO.Compression.ZipFileExtensions]::ExtractToFile($entry, $dest, $true)
    }
  } finally { $archive.Dispose() }
  Remove-Item $zip
}

Write-Step 'Loading Invoke-AtomicRedTeam in every PowerShell session'
$profileLine = "Import-Module '$moduleDir\Invoke-AtomicRedTeam.psd1' -Force; `$PSDefaultParameterValues = @{ 'Invoke-AtomicTest:PathToAtomicsFolder' = '$root\atomics' }"
$allUsersProfile = $PROFILE.AllUsersAllHosts
if (-not (Test-Path $allUsersProfile)) { New-Item -ItemType File -Force -Path $allUsersProfile | Out-Null }
if (-not (Select-String -Path $allUsersProfile -SimpleMatch 'Invoke-AtomicRedTeam.psd1' -Quiet)) {
  Add-Content -Path $allUsersProfile -Value $profileLine
}
Write-Step 'done'
