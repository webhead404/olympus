# Install the integration tools matching the hypervisor Packer is building for.
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
switch ($env:PACKER_BUILDER_TYPE) {
  'vmware-iso' {
    $iso = 'C:\Windows\Temp\vmware-tools.iso'
    if (-not (Test-Path $iso)) { Write-Output 'No VMware Tools ISO uploaded (ARM64: install Tools from the Fusion menu)'; return }
    $mount = Mount-DiskImage -ImagePath $iso -PassThru
    $drive = ($mount | Get-Volume).DriveLetter
    $setup = if (Test-Path "$($drive):\setup64.exe") { "$($drive):\setup64.exe" } else { "$($drive):\setup.exe" }
    Start-Process -Wait -FilePath $setup -ArgumentList '/S /v "/qn REBOOT=R ADDLOCAL=ALL"'
    Dismount-DiskImage -ImagePath $iso | Out-Null
    Remove-Item $iso -Force
  }
  'virtualbox-iso' {
    $iso = 'C:\Windows\Temp\VBoxGuestAdditions.iso'
    $mount = Mount-DiskImage -ImagePath $iso -PassThru
    $drive = ($mount | Get-Volume).DriveLetter
    # certutil rather than Import-Certificate: the latter is denied over WinRM even when elevated.
    Get-ChildItem "$($drive):\cert\vbox*.cer" | ForEach-Object {
      certutil.exe -f -addstore TrustedPublisher $_.FullName | Out-Null
      if ($LASTEXITCODE -ne 0) { throw "certutil failed for $($_.Name): $LASTEXITCODE" }
    }
    $exe = if ($env:PROCESSOR_ARCHITECTURE -eq 'ARM64') { 'VBoxWindowsAdditions-arm64.exe' } else { 'VBoxWindowsAdditions-amd64.exe' }
    Start-Process -Wait -FilePath "$($drive):\$exe" -ArgumentList '/S'
    Dismount-DiskImage -ImagePath $iso | Out-Null
    Remove-Item $iso -Force
  }
  default { Write-Output "No guest tools for builder '$($env:PACKER_BUILDER_TYPE)'" }
}
