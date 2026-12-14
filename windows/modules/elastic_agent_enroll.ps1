<#
.SYNOPSIS
  Enroll the Windows victim into the elastomic Fleet Server (Elastic 9.x). Rewrite of the 7.x
  install-ea.ps1: no Elastic credentials on the victim — the CA and an enrollment token come from
  the elastomic share, and TLS is verified against the lab CA (no --insecure).
.NOTES
  Env: OLYMPUS_ELASTOMIC_IP, OLYMPUS_SHARE_PORT, OLYMPUS_ELASTIC_ARTIFACTS, OLYMPUS_VM
#>
[CmdletBinding()]
param()
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
function Write-Step([string]$Message) { Write-Output "[olympus:elastic_agent_enroll] $Message" }

if (-not $env:OLYMPUS_ELASTOMIC_IP) { Write-Step 'No detection node in this lab; skipping'; return }

$agentExe = 'C:\Program Files\Elastic\Agent\elastic-agent.exe'
if (Test-Path $agentExe) {
  # Installed: never install over it (that errors). Right after boot the agent needs a moment to report
  # healthy, so give it up to two minutes before calling it broken.
  for ($i = 0; $i -lt 24; $i++) {
    # Exit code 0 is fully healthy. A single failed input (the windows/metrics perf-counter reader does
    # this on some builds) makes the agent "degraded" with a non-zero exit even though it is enrolled and
    # shipping, so also accept a Fleet connection.
    $out = (& $agentExe status 2>&1 | Out-String)
    if ($LASTEXITCODE -eq 0 -or $out -match '(?s)fleet.{0,40}status: \(HEALTHY\) Connected') {
      Write-Step 'Already installed and enrolled'; return
    }
    Start-Sleep -Seconds 5
  }
  throw "Elastic Agent is installed but not healthy; run '& `"$agentExe`" uninstall --force' and provision again"
}

$share = "http://$($env:OLYMPUS_ELASTOMIC_IP):$($env:OLYMPUS_SHARE_PORT)"
$artifacts = if ($env:OLYMPUS_ELASTIC_ARTIFACTS) { $env:OLYMPUS_ELASTIC_ARTIFACTS } else { 'https://artifacts.elastic.co/downloads/beats/elastic-agent' }
$work = 'C:\ProgramData\Olympus\elastic-agent'
New-Item -ItemType Directory -Force $work | Out-Null

Write-Step "Waiting for the enrollment share at $share"
$enrollment = $null
for ($i = 0; $i -lt 90 -and -not $enrollment; $i++) {
  try { $enrollment = Invoke-RestMethod -UseBasicParsing -Uri "$share/enrollment.json" -TimeoutSec 10 }
  catch { Start-Sleep -Seconds 10 }
}
if (-not $enrollment) { throw "elastomic share $share never became available" }

$ca = Join-Path $work 'elastic-ca.crt'
Invoke-WebRequest -UseBasicParsing -Uri "$share/ca.crt" -OutFile $ca
# Trust the lab CA machine-wide too, so browsers/tools on the victim accept Kibana.
Import-Certificate -FilePath $ca -CertStoreLocation Cert:\LocalMachine\Root | Out-Null

$version = $enrollment.stack_version
# Elastic publishes x86_64 Windows agents; on ARM64 Windows they run under x64 emulation.
$name = "elastic-agent-$version-windows-x86_64"
$zip = Join-Path $work "$name.zip"
if (-not (Test-Path $zip)) {
  Write-Step "Downloading $name"
  Invoke-WebRequest -UseBasicParsing -Uri "$artifacts/$name.zip" -OutFile $zip
}
Expand-Archive -Path $zip -DestinationPath $work -Force

Write-Step "Installing and enrolling into '$($enrollment.policy)' at $($enrollment.fleet_url)"
& (Join-Path $work "$name\elastic-agent.exe") install --non-interactive `
  "--url=$($enrollment.fleet_url)" "--enrollment-token=$($enrollment.enrollment_token)" `
  "--certificate-authorities=$ca" '--tag=olympus' "--tag=$($env:OLYMPUS_VM)"
if ($LASTEXITCODE -ne 0) { throw "elastic-agent install exited with $LASTEXITCODE" }

Remove-Item -Recurse -Force (Join-Path $work $name)
Write-Step 'done'
