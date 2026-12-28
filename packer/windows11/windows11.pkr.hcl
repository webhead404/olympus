# Windows 11 Enterprise (Evaluation) victim box. Replaces the Windows 10 build 10240 (2015 RTM)
# box. VMware gets a real vTPM + Secure Boot; VirtualBox relies on the LabConfig bypass in the
# answer file. On Apple Silicon build with -var arch=aarch64 on VMware Fusion.
#
#   packer init .
#   packer build -var-file=../common/olympus.pkrvars.hcl -only='vmware-iso.windows11' .

packer {
  required_version = ">= 1.10.0"
  required_plugins {
    vmware     = { source = "github.com/hashicorp/vmware", version = ">= 1.1.0" }
    virtualbox = { source = "github.com/hashicorp/virtualbox", version = ">= 1.1.1" }
    qemu       = { source = "github.com/hashicorp/qemu", version = ">= 1.1.0" }
    vagrant    = { source = "github.com/hashicorp/vagrant", version = ">= 1.1.7" }
  }
}

locals {
  arm      = var.arch == "aarch64"
  box_name = "olympus-windows11-${var.arch}"
  cd_files = ["${path.root}/answer_files/configure-winrm.ps1"]
  cd_content = {
    "Autounattend.xml" = templatefile("${path.root}/answer_files/Autounattend.pkrtpl.xml", {
      proc_arch   = local.arm ? "arm64" : "amd64"
      image_index = var.image_index
    })
  }
  # Windows' EFI loader asks for a key press to boot from DVD, and the prompt appears some seconds in (later
  # on a slower host or without acceleration), so keep pressing space for ~40 s rather than three times.
  boot_command  = [join("", [for i in range(20) : "<spacebar><wait2s>"])]
  winrm_timeout = "50m"
}

source "vmware-iso" "windows11" {
  vm_name              = local.box_name
  guest_os_type        = local.arm ? "arm-windows11-64" : "windows11-64"
  version              = 20
  firmware             = "efi-secure"
  iso_url              = var.iso_url
  iso_checksum         = var.iso_checksum
  cpus                 = var.cpus
  memory               = var.memory
  disk_size            = var.disk_size
  disk_adapter_type    = "nvme"
  network_adapter_type = local.arm ? "vmxnet3" : "e1000e"
  usb                  = true
  # Software vTPM without full VM encryption (Workstation 17.5+ / Fusion 13.5+).
  vmx_data = merge(
    { "managedvm.autoAddVTPM" = "software" },
    local.arm ? { "usb_xhci.present" = "TRUE" } : {}
  )
  cd_content          = local.cd_content
  cd_files            = local.cd_files
  cd_label            = "OLYMPUS"
  headless            = var.headless
  boot_wait           = "2s"
  boot_command        = local.boot_command
  tools_mode          = local.arm ? "disable" : "upload"
  tools_upload_flavor = local.arm ? null : "windows"
  tools_upload_path   = "C:/Windows/Temp/vmware-tools.iso"
  communicator        = "winrm"
  winrm_username      = "vagrant"
  winrm_password      = "vagrant"
  winrm_timeout       = local.winrm_timeout
  shutdown_command    = "shutdown /s /t 10 /f /d p:4:1 /c \"Packer shutdown\""
}

source "virtualbox-iso" "windows11" {
  vm_name              = local.box_name
  guest_os_type        = local.arm ? "Windows11_arm64" : "Windows11_64"
  firmware             = "efi"
  iso_url              = var.iso_url
  iso_checksum         = var.iso_checksum
  iso_interface        = "ide"
  cpus                 = var.cpus
  memory               = var.memory
  disk_size            = var.disk_size
  hard_drive_interface = "sata"
  gfx_controller       = "vboxsvga"
  gfx_vram_size        = 128
  cd_content           = local.cd_content
  cd_files             = local.cd_files
  cd_label             = "OLYMPUS"
  guest_additions_mode = "upload"
  guest_additions_path = "C:/Windows/Temp/VBoxGuestAdditions.iso"
  headless             = var.headless
  boot_wait            = "2s"
  boot_command         = local.boot_command
  vboxmanage           = [["modifyvm", "{{ .Name }}", "--tpm-type", "2.0"]]
  communicator         = "winrm"
  winrm_username       = "vagrant"
  winrm_password       = "vagrant"
  winrm_timeout        = local.winrm_timeout
  shutdown_command     = "shutdown /s /t 10 /f /d p:4:1 /c \"Packer shutdown\""
}

# x86_64 only, for libvirt (vagrant-libvirt). SATA and e1000e use drivers Windows already has, so the
# install needs no VirtIO driver disc; the answer file's LabConfig bypass stands in for a TPM. UEFI comes
# from OVMF (Debian/Ubuntu: apt install ovmf), without Secure Boot.
source "qemu" "windows11" {
  vm_name           = "${local.box_name}.qcow2"
  output_directory  = "output-qemu-windows11"
  qemu_binary       = "qemu-system-x86_64"
  machine_type      = "q35"
  cpu_model         = var.qemu_accelerator == "tcg" ? "max" : "host"
  accelerator       = var.qemu_accelerator
  efi_boot          = true
  efi_firmware_code = var.qemu_efi_x86_64_code
  efi_firmware_vars = var.qemu_efi_x86_64_vars
  iso_url           = var.iso_url
  iso_checksum      = var.iso_checksum
  cpus              = var.cpus
  memory            = var.memory
  disk_size         = var.disk_size
  format            = "qcow2"
  disk_interface    = "ide"
  net_device        = "e1000e"
  cd_content        = local.cd_content
  cd_files          = local.cd_files
  cd_label          = "OLYMPUS"
  headless          = var.headless
  boot_wait         = "4s"
  # OVMF takes several seconds to reach the "Press any key to boot from CD"
  # prompt, so keep pressing space for ~40 s rather than three times.
  boot_command     = [join("", [for i in range(20) : "<spacebar><wait2s>"])]
  communicator     = "winrm"
  winrm_username   = "vagrant"
  winrm_password   = "vagrant"
  winrm_timeout    = local.winrm_timeout
  shutdown_command = "shutdown /s /t 10 /f /d p:4:1 /c \"Packer shutdown\""
}

build {
  sources = ["source.vmware-iso.windows11", "source.virtualbox-iso.windows11", "source.qemu.windows11"]

  provisioner "powershell" {
    elevated_user     = "vagrant"
    elevated_password = "vagrant"
    scripts           = ["${path.root}/scripts/guest-tools.ps1"]
  }

  provisioner "windows-restart" {
    restart_timeout = "15m"
  }

  provisioner "powershell" {
    elevated_user     = "vagrant"
    elevated_password = "vagrant"
    environment_vars  = ["OLYMPUS_WINDOWS_UPDATE=${var.windows_update}"]
    scripts           = ["${path.root}/scripts/windows-update.ps1"]
  }

  provisioner "windows-restart" {
    restart_timeout = "30m"
  }

  provisioner "powershell" {
    elevated_user     = "vagrant"
    elevated_password = "vagrant"
    scripts = [
      "${path.root}/scripts/base-settings.ps1",
      "${path.root}/scripts/cleanup.ps1",
    ]
  }

  post-processor "vagrant" {
    output               = "${var.output_dir}/{{ .Provider }}-${local.box_name}-${var.box_version}.box"
    compression_level    = 6
    vagrantfile_template = "${path.root}/Vagrantfile.template"
  }
}
