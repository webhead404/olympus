# Optional (slow): install pending updates through the Windows Update Agent COM API.
# Runs only when Packer passes -var windows_update=true; follow with a windows-restart.
$ErrorActionPreference = 'Stop'
if ($env:OLYMPUS_WINDOWS_UPDATE -ne 'true') { Write-Output 'windows_update=false, skipping'; return }
$session = New-Object -ComObject Microsoft.Update.Session
$result = $session.CreateUpdateSearcher().Search("IsInstalled=0 and Type='Software' and IsHidden=0")
if ($result.Updates.Count -eq 0) { Write-Output 'No updates pending'; return }
$updates = New-Object -ComObject Microsoft.Update.UpdateColl
foreach ($u in $result.Updates) { if (-not $u.EulaAccepted) { $u.AcceptEula() }; [void]$updates.Add($u) }
Write-Output "Installing $($updates.Count) update(s)"
$downloader = $session.CreateUpdateDownloader(); $downloader.Updates = $updates; [void]$downloader.Download()
$installer = $session.CreateUpdateInstaller(); $installer.Updates = $updates
$r = $installer.Install()
Write-Output "Result code $($r.ResultCode); reboot required: $($r.RebootRequired)"
