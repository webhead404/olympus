# Stable, slow-to-change OS settings baked into the box. Lab posture (Defender, audit, Sysmon,
# agents) is applied at deploy time by windows/modules/*.ps1 so it stays configurable.
$ErrorActionPreference = 'Stop'
Write-Output 'Power: never sleep, no hibernation'
powercfg /hibernate off
powercfg /change standby-timeout-ac 0
powercfg /change monitor-timeout-ac 0
Write-Output 'Lab account password never expires'
Set-LocalUser -Name vagrant -PasswordNeverExpires $true
Write-Output 'Turn off first-run noise'
New-Item 'HKLM:\SOFTWARE\Policies\Microsoft\Windows\CloudContent' -Force | Out-Null
Set-ItemProperty 'HKLM:\SOFTWARE\Policies\Microsoft\Windows\CloudContent' -Name DisableWindowsConsumerFeatures -Value 1 -Type DWord
New-Item 'HKLM:\SOFTWARE\Policies\Microsoft\Windows\OOBE' -Force | Out-Null
Set-ItemProperty 'HKLM:\SOFTWARE\Policies\Microsoft\Windows\OOBE' -Name DisablePrivacyExperience -Value 1 -Type DWord
Write-Output 'Show file extensions (useful when staging payloads)'
Set-ItemProperty 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Explorer\Advanced' -Name HideFileExt -Value 0
Write-Output 'Disable autologon now that setup is done'
Set-ItemProperty 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion\Winlogon' -Name AutoAdminLogon -Value 0
