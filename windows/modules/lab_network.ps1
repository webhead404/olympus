<#
.SYNOPSIS
  Give the Windows guest its lab (host-only) IP when the provider could not (idempotent).
.NOTES
  VirtualBox configures the second adapter itself. vagrant-vmware-desktop does not support secondary
  adapters on Windows guests, so the adapter comes up with a link-local 169.254.x.x address and the
  guest cannot reach the other lab VMs. This module finds that adapter and sets the static IP.
  Env: OLYMPUS_VM_IP    = this VM's lab address
       OLYMPUS_LAB_CIDR = lab network (its prefix length is used)
#>
[CmdletBinding()]
param()
$ErrorActionPreference = 'Stop'
function Write-Step([string]$Message) { Write-Output "[olympus:lab_network] $Message" }

$ip = $env:OLYMPUS_VM_IP
$prefix = if ($env:OLYMPUS_LAB_CIDR -match '/(\d+)$') { [int]$Matches[1] } else { 24 }
if (-not $ip) { Write-Step 'OLYMPUS_VM_IP not set; nothing to do'; return }

if (Get-NetIPAddress -AddressFamily IPv4 -IPAddress $ip -ErrorAction SilentlyContinue) {
  Write-Step "$ip already assigned"
  return
}

# The lab adapter is the Up adapter that has no default route (the NAT adapter has one).
$natIf = (Get-NetRoute -DestinationPrefix '0.0.0.0/0' -ErrorAction SilentlyContinue).InterfaceIndex
$nic = Get-NetAdapter -Physical | Where-Object { $_.Status -eq 'Up' -and $_.ifIndex -notin $natIf } | Select-Object -First 1
if (-not $nic) { throw 'no lab adapter found (every Up adapter has a default route)' }

Write-Step "Setting $ip/$prefix on $($nic.Name)"
Get-NetIPAddress -InterfaceIndex $nic.ifIndex -AddressFamily IPv4 -ErrorAction SilentlyContinue |
  Remove-NetIPAddress -Confirm:$false -ErrorAction SilentlyContinue
New-NetIPAddress -InterfaceIndex $nic.ifIndex -IPAddress $ip -PrefixLength $prefix | Out-Null
Write-Step 'done'
