# Ubuntu LTS boxes: the plain `ubuntu` victim/redops base and the lean `elastomic` detection base
# (same OS, + Docker + pre-pulled Elastic images; the stack itself is brought up at deploy).
#
#   packer init .
#   packer build -var-file=../common/olympus.pkrvars.hcl -only='vmware-iso.ubuntu' .
#   packer build -var-file=../common/olympus.pkrvars.hcl -var flavor=elastomic -only='vmware-iso.ubuntu' .

packer {
  required_version = ">= 1.10.0"
  required_plugins {
    vmware     = { source = "github.com/hashicorp/vmware", version = ">= 1.1.0" }
    virtualbox = { source = "github.com/hashicorp/virtualbox", version = ">= 1.1.1" }
    qemu       = { source = "github.com/hashicorp/qemu", version = ">= 1.1.0" }
    ansible    = { source = "github.com/hashicorp/ansible", version = ">= 1.1.6" }
    vagrant    = { source = "github.com/hashicorp/vagrant", version = ">= 1.1.4" }
  }
}

locals {
  arm        = var.arch == "aarch64"
  deb_arch   = local.arm ? "arm64" : "amd64"
  iso_base   = local.arm ? "https://cdimage.ubuntu.com/releases/${split(".", var.ubuntu_version)[0]}.${split(".", var.ubuntu_version)[1]}/release" : "https://releases.ubuntu.com/${split(".", var.ubuntu_version)[0]}.${split(".", var.ubuntu_version)[1]}"
  iso_url    = "${local.iso_base}/ubuntu-${var.ubuntu_version}-live-server-${local.deb_arch}.iso"
  checksum   = "file:${local.iso_base}/SHA256SUMS"
  disk_mb    = var.flavor == "elastomic" ? 102400 : 40960
  box_name   = "olympus-${var.flavor}-${var.arch}"
  repo_root  = "${path.root}/../.."
  ssh_common = { username = "vagrant", password = "vagrant", timeout = "60m" }

  http_content = {
    "/user-data" = templatefile("${path.root}/http/user-data.pkrtpl", { hostname = var.flavor })
    "/meta-data" = ""
  }
  boot_command = [
    "c<wait>",
    "linux /casper/vmlinuz --- autoinstall ds='nocloud;s=http://{{ .HTTPIP }}:{{ .HTTPPort }}/'<enter><wait>",
    "initrd /casper/initrd<enter><wait>",
    "boot<enter>"
  ]
  bake_roles = var.flavor == "elastomic" ? "common,docker" : "common"
}

source "vmware-iso" "ubuntu" {
  vm_name              = local.box_name
  guest_os_type        = local.arm ? "arm-ubuntu-64" : "ubuntu-64"
  version              = 20
  firmware             = "efi"
  iso_url              = local.iso_url
  iso_checksum         = local.checksum
  cpus                 = var.cpus
  memory               = var.memory
  disk_size            = local.disk_mb
  disk_adapter_type    = "nvme"
  network_adapter_type = "vmxnet3"
  usb                  = true
  vmx_data             = local.arm ? { "usb_xhci.present" = "TRUE" } : {}
  headless             = var.headless
  http_content         = local.http_content
  boot_wait            = "5s"
  boot_command         = local.boot_command
  ssh_username         = local.ssh_common.username
  ssh_password         = local.ssh_common.password
  ssh_timeout          = local.ssh_common.timeout
  shutdown_command     = "echo vagrant | sudo -S shutdown -P now"
}

source "virtualbox-iso" "ubuntu" {
  vm_name              = local.box_name
  guest_os_type        = local.arm ? "Ubuntu24_LTS_arm64" : "Ubuntu24_LTS_64"
  firmware             = "efi"
  iso_url              = local.iso_url
  iso_checksum         = local.checksum
  cpus                 = var.cpus
  memory               = var.memory
  disk_size            = local.disk_mb
  hard_drive_interface = "sata"
  guest_additions_mode = "disable"
  headless             = var.headless
  http_content         = local.http_content
  boot_wait            = "5s"
  boot_command         = local.boot_command
  ssh_username         = local.ssh_common.username
  ssh_password         = local.ssh_common.password
  ssh_timeout          = local.ssh_common.timeout
  shutdown_command     = "echo vagrant | sudo -S shutdown -P now"
  vboxmanage           = [["modifyvm", "{{ .Name }}", "--nat-localhostreachable1", "on"]]
}

source "qemu" "ubuntu" {
  vm_name           = "${local.box_name}.qcow2"
  qemu_binary       = local.arm ? "qemu-system-aarch64" : "qemu-system-x86_64"
  machine_type      = local.arm ? "virt" : "q35"
  cpu_model         = var.qemu_accelerator == "tcg" ? "max" : "host"
  accelerator       = var.qemu_accelerator
  efi_boot          = true
  efi_firmware_code = local.arm ? var.qemu_efi_aarch64 : null
  iso_url           = local.iso_url
  iso_checksum      = local.checksum
  cpus              = var.cpus
  memory            = var.memory
  disk_size         = "${local.disk_mb}M"
  format            = "qcow2"
  disk_interface    = "virtio"
  net_device        = "virtio-net"
  headless          = var.headless
  http_content      = local.http_content
  boot_wait         = "5s"
  boot_command      = local.boot_command
  ssh_username      = local.ssh_common.username
  ssh_password      = local.ssh_common.password
  ssh_timeout       = local.ssh_common.timeout
  shutdown_command  = "echo vagrant | sudo -S shutdown -P now"
}

build {
  sources = ["source.vmware-iso.ubuntu", "source.virtualbox-iso.ubuntu", "source.qemu.ubuntu"]

  provisioner "shell" {
    execute_command = "echo vagrant | {{ .Vars }} sudo -S -E bash '{{ .Path }}'"
    scripts = [
      "${local.repo_root}/packer/common/scripts/linux/vagrant.sh",
      "${local.repo_root}/packer/common/scripts/linux/guest-tools.sh",
    ]
  }

  # Bake the in-guest Ansible runtime so deploy-time `ansible_local` starts instantly.
  provisioner "file" {
    source      = "${local.repo_root}/ansible/requirements.yml"
    destination = "/tmp/olympus-requirements.yml"
  }
  provisioner "shell" {
    execute_command  = "echo vagrant | {{ .Vars }} sudo -S -E bash '{{ .Path }}'"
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
    extra_arguments         = ["--extra-vars", "olympus_bake_roles=${local.bake_roles}"]
    clean_staging_directory = true
  }

  # elastomic only: pre-pull the pinned Elastic images (the heaviest, slowest part of first boot).
  provisioner "shell" {
    execute_command = "echo vagrant | {{ .Vars }} sudo -S -E bash '{{ .Path }}'"
    inline = [
      "[ '${var.flavor}' = elastomic ] || exit 0",
      "for i in elasticsearch/elasticsearch kibana/kibana elastic-agent/elastic-agent; do docker pull docker.elastic.co/$i:${var.elastic_version}; done",
    ]
  }

  provisioner "shell" {
    execute_command = "echo vagrant | {{ .Vars }} sudo -S -E bash '{{ .Path }}'"
    script          = "${local.repo_root}/packer/common/scripts/linux/cleanup.sh"
  }

  post-processor "vagrant" {
    output            = "${var.output_dir}/{{ .Provider }}-${local.box_name}-${var.box_version}.box"
    compression_level = 6
  }
}
