#!/usr/bin/env bash
# Install the guest integration that matches the hypervisor Packer is building for.
set -euo pipefail
builder="${PACKER_BUILDER_TYPE:-}"
if command -v apt-get >/dev/null; then pm=apt; export DEBIAN_FRONTEND=noninteractive; apt-get update -qq; else pm=dnf; fi
install() { if [ "$pm" = apt ]; then apt-get install -y -qq "$@"; else dnf install -y -q "$@"; fi; }

case "$builder" in
  vmware-iso) install open-vm-tools ;;
  qemu) install qemu-guest-agent; systemctl enable qemu-guest-agent || true ;;
  virtualbox-iso)
    if [ "$pm" = apt ]; then
      install virtualbox-guest-utils
    else
      install gcc make perl bzip2 tar elfutils-libelf-devel "kernel-devel-$(uname -r)" "kernel-headers-$(uname -r)"
      mkdir -p /mnt/vbox
      mount -o loop "/home/vagrant/VBoxGuestAdditions.iso" /mnt/vbox
      rc=0
      /mnt/vbox/VBoxLinuxAdditions.run --nox11 || rc=$? # exit 2 = no X11, expected on servers
      if [ "$rc" -ne 0 ] && [ "$rc" -ne 2 ]; then
        # Not fatal: a new distro kernel can outrun the installed VirtualBox's module sources
        # (e.g. VirtualBox 7.2.4 vs. the EL 9.9 kernel). The deploy tier syncs the repo with rsync
        # on VirtualBox, so shared folders are not required.
        echo "WARNING: VBoxLinuxAdditions.run exited $rc; continuing without guest additions" >&2
        tail -n 40 /var/log/vboxadd-setup.log >&2 || true
      fi
      umount /mnt/vbox && rm -f /home/vagrant/VBoxGuestAdditions.iso
    fi
    ;;
  *) echo "unknown builder '$builder', no guest tools installed" ;;
esac
