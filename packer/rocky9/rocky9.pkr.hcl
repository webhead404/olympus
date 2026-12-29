# Rocky Linux 9 boxes: rocky9 (victim, replaces the EOL CentOS 7 one) and elastomic (+ Docker and the Elastic images).
#
#   packer init .
#   packer build -var-file=../common/olympus.pkrvars.hcl -only='vmware-iso.rocky9' .      # or vmware-iso.elastomic

packer {
  required_version = ">= 1.10.0"
  required_plugins {
    vmware     = { source = "github.com/hashicorp/vmware", version = ">= 1.1.0" }
    virtualbox = { source = "github.com/hashicorp/virtualbox", version = ">= 1.1.1" }
    qemu       = { source = "github.com/hashicorp/qemu", version = ">= 1.1.0" }
    ansible    = { source = "github.com/hashicorp/ansible", version = ">= 1.1.6" }
    vagrant    = { source = "github.com/hashicorp/vagrant", version = ">= 1.1.7" }
  }
}

locals {
  arm      = var.arch == "aarch64"
  iso_base = "https://download.rockylinux.org/pub/rocky/${var.rocky_major}/isos/${var.arch}"
  iso_url  = "${local.iso_base}/Rocky-${var.rocky_major}-latest-${var.arch}-boot.iso"
  checksum = "file:${local.iso_base}/CHECKSUM"
  # elastomic bakes Docker too (same roles deploy uses) and needs room for the Elastic images/data.
  bake_roles = { rocky9 = "common", elastomic = "common,docker" }
  repo_root  = "${path.root}/../.."
  disk_mb    = { rocky9 = 40960, elastomic = 102400 }
  ssh        = { username = "vagrant", password = "vagrant", timeout = "60m" }

  http_content = {
    "/ks.cfg" = templatefile("${path.root}/http/ks.pkrtpl", { major = var.rocky_major, arch = var.arch })
  }
  # EFI GRUB: select "Install", edit, append the kickstart, boot.
  boot_command = [
    "<up>e<wait>",
    "<down><down><end> inst.text inst.ks=http://{{ .HTTPIP }}:{{ .HTTPPort }}/ks.cfg",
    "<leftCtrlOn>x<leftCtrlOff>"
  ]
  # BIOS (isolinux), used for x86_64 QEMU: the default entry is "Test this media & install" (rd.live.check, a slow
  # media check), so move up to "Install" first; Tab then edits that entry's kernel command line.
  boot_command_bios = [
    "<up><wait><tab> inst.text inst.ks=http://{{ .HTTPIP }}:{{ .HTTPPort }}/ks.cfg<enter>"
  ]
  sudo = "echo vagrant | {{ .Vars }} sudo -S -E bash '{{ .Path }}'"
}

source "vmware-iso" "rocky9" {
  guest_os_type        = local.arm ? "arm-rhel9-64" : "rhel9-64"
  version              = 20
  firmware             = "efi"
  iso_url              = local.iso_url
  iso_checksum         = local.checksum
  cpus                 = var.cpus
  memory               = var.memory
  disk_adapter_type    = "nvme"
  network_adapter_type = "vmxnet3"
  usb                  = true
  vmx_data             = local.arm ? { "usb_xhci.present" = "TRUE" } : {}
  headless             = var.headless
  http_content         = local.http_content
  boot_wait            = "15s" # keys typed before the GRUB menu draws are lost; the menu waits 60s
  boot_command         = local.boot_command
  ssh_username         = local.ssh.username
  ssh_password         = local.ssh.password
  ssh_timeout          = local.ssh.timeout
  shutdown_command     = "echo vagrant | sudo -S shutdown -P now"
}

source "virtualbox-iso" "rocky9" {
  guest_os_type        = local.arm ? "RedHat9_arm64" : "RedHat9_64"
  firmware             = "efi"
  iso_url              = local.iso_url
  iso_checksum         = local.checksum
  cpus                 = var.cpus
  memory               = var.memory
  hard_drive_interface = "sata"
  guest_additions_mode = "upload"
  guest_additions_path = "/home/vagrant/VBoxGuestAdditions.iso"
  headless             = var.headless
  http_content         = local.http_content
  boot_wait            = "15s" # keys typed before the GRUB menu draws are lost; the menu waits 60s
  boot_command         = local.boot_command
  ssh_username         = local.ssh.username
  ssh_password         = local.ssh.password
  ssh_timeout          = local.ssh.timeout
  shutdown_command     = "echo vagrant | sudo -S shutdown -P now"
}

source "qemu" "rocky9" {
  qemu_binary  = local.arm ? "qemu-system-aarch64" : "qemu-system-x86_64"
  machine_type = local.arm ? "virt" : "q35"
  cpu_model    = var.qemu_accelerator == "tcg" ? "max" : "host"
  accelerator  = var.qemu_accelerator
  # x86_64 boxes are BIOS so libvirt and vagrant-qemu boot them with no firmware settings; ARM needs UEFI.
  efi_boot          = local.arm
  efi_firmware_code = local.arm ? var.qemu_efi_aarch64 : null
  iso_url           = local.iso_url
  iso_checksum      = local.checksum
  cpus              = var.cpus
  memory            = var.memory
  format            = "qcow2"
  disk_interface    = "virtio"
  net_device        = "virtio-net"
  headless          = var.headless
  http_content      = local.http_content
  boot_wait         = local.arm ? "20s" : "25s" # keys sent before the menu draws are lost; the isolinux menu waits 60s, so late is safe
  boot_command      = local.arm ? local.boot_command : local.boot_command_bios
  ssh_username      = local.ssh.username
  ssh_password      = local.ssh.password
  ssh_timeout       = local.ssh.timeout
  shutdown_command  = "echo vagrant | sudo -S shutdown -P now"
}

build {
  # One named build per box, so -only and the log prefix say which box it is (virtualbox-iso.elastomic).
  source "source.vmware-iso.rocky9" {
    name      = "rocky9"
    vm_name   = "olympus-rocky9-${var.arch}"
    disk_size = local.disk_mb.rocky9
  }
  source "source.vmware-iso.rocky9" {
    name      = "elastomic"
    vm_name   = "olympus-elastomic-${var.arch}"
    disk_size = local.disk_mb.elastomic
  }
  source "source.virtualbox-iso.rocky9" {
    name      = "rocky9"
    vm_name   = "olympus-rocky9-${var.arch}"
    disk_size = local.disk_mb.rocky9
  }
  source "source.virtualbox-iso.rocky9" {
    name      = "elastomic"
    vm_name   = "olympus-elastomic-${var.arch}"
    disk_size = local.disk_mb.elastomic
  }
  source "source.qemu.rocky9" {
    name      = "rocky9"
    vm_name   = "olympus-rocky9-${var.arch}.qcow2"
    disk_size = "${local.disk_mb.rocky9}M"
  }
  source "source.qemu.rocky9" {
    name      = "elastomic"
    vm_name   = "olympus-elastomic-${var.arch}.qcow2"
    disk_size = "${local.disk_mb.elastomic}M"
  }

  provisioner "shell" {
    execute_command = local.sudo
    inline          = ["dnf -y -q update", "dnf -y -q install epel-release"]
  }

  # Reboot onto the updated kernel so guest additions build against the kernel the box ships with.
  provisioner "shell" {
    execute_command   = local.sudo
    inline            = ["systemctl reboot"]
    expect_disconnect = true
  }

  provisioner "shell" {
    pause_before    = "30s"
    execute_command = local.sudo
    scripts = [
      "${local.repo_root}/packer/common/scripts/linux/vagrant.sh",
      "${local.repo_root}/packer/common/scripts/linux/guest-tools.sh",
    ]
  }

  provisioner "file" {
    source      = "${local.repo_root}/ansible/requirements.yml"
    destination = "/tmp/olympus-requirements.yml"
  }
  provisioner "shell" {
    execute_command  = local.sudo
    script           = "${local.repo_root}/deploy/scripts/bootstrap-ansible.sh"
    environment_vars = ["OLYMPUS_ANSIBLE_REQUIREMENTS=/tmp/olympus-requirements.yml"]
  }

  # The slow, stable layer, from the same roles deploy uses. ansible-local runs Ansible inside the
  # guest (the venv baked above), so any host OS can build boxes — no Ansible on the build host.
  provisioner "ansible-local" {
    command                 = "/opt/olympus/ansible/bin/ansible-playbook"
    playbook_dir            = "${local.repo_root}/ansible"
    playbook_file           = "${local.repo_root}/ansible/playbooks/bake.yml"
    group_vars              = "${local.repo_root}/ansible/playbooks/group_vars"
    extra_arguments         = ["--extra-vars", "olympus_bake_roles=${local.bake_roles[source.name]}"]
    clean_staging_directory = true
  }

  # elastomic only: pre-pull the pinned Elastic images (the heaviest, slowest part of first boot).
  provisioner "shell" {
    execute_command = local.sudo
    inline = [
      "[ '${source.name}' = elastomic ] || exit 0",
      "for i in elasticsearch/elasticsearch kibana/kibana elastic-agent/elastic-agent; do docker pull docker.elastic.co/$i:${var.elastic_version}; done",
    ]
  }

  provisioner "shell" {
    execute_command = local.sudo
    script          = "${local.repo_root}/packer/common/scripts/linux/cleanup.sh"
  }

  post-processor "vagrant" {
    output            = "${var.output_dir}/{{ .Provider }}-olympus-${source.name}-${var.arch}-${var.box_version}.box"
    compression_level = 6
  }
}
