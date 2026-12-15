#!/usr/bin/env bash
# Build a box from WSL2: for the VirtualBox or VMware Workstation installed on Windows, or with QEMU/KVM in WSL.
#
#   packer/wsl/build.sh rocky9|elastomic|windows11 [--provider virtualbox|vmware|qemu] [packer build arguments]
#
# virtualbox (default): Packer runs in WSL and drives Windows VirtualBox through bin/VBoxManage.
# vmware: runs the Windows packer.exe, so paths in extra arguments must be Windows paths.
# qemu: Packer and QEMU both run in WSL (rocky9 and elastomic only), and the box is for libvirt.
# Boxes are written to packer/_output. See packer/README.md "Building from WSL".
set -euo pipefail

here=$(dirname "$(readlink -f "$0")")
die() { echo "error: $*" >&2; exit 1; }
usage="usage: build.sh rocky9|elastomic|windows11 [--provider virtualbox|vmware|qemu] [packer build arguments]"

box="" provider=virtualbox passthru=()
while [[ $# -gt 0 ]]; do
  case $1 in
    --provider) [[ $# -ge 2 ]] || die "$usage"; provider=$2; shift ;;
    --provider=*) provider=${1#*=} ;;
    *) if [[ -z $box ]]; then box=$1; else passthru+=("$1"); fi ;;
  esac
  shift
done

extra=()
case $box in
  rocky9) dir=rocky9 ;;
  elastomic) dir=rocky9 extra=(-var flavor=elastomic) ;;
  windows11) dir=windows11 ;;
  *) die "$usage" ;;
esac
only="$provider-iso.*"
case $provider in
  virtualbox | vmware) ;;
  qemu) only="qemu.*"; [[ $box != windows11 ]] || die "there is no QEMU build of windows11" ;;
  *) die "$usage" ;;
esac

# VirtualBox and VMware are Windows programs: they have to be able to open the answer files, ISOs and output.
[[ $provider == qemu || $here == /mnt/[a-z]/* ]] || die "clone the repository on a Windows drive (/mnt/c/...), not inside WSL"

build() { # build <packer command...>
  cd "$here/../$dir"
  "$@" init .
  "$@" build "-only=$only" -var-file=../common/olympus.pkrvars.hcl "${extra[@]}" "${passthru[@]}" .
}

# Packer builds the Windows answer-file CD with xorriso, from whichever side it runs on.
[[ $box != windows11 ]] || command -v xorriso >/dev/null || die "windows11 needs xorriso: sudo apt install xorriso"

if [[ $provider == vmware ]]; then
  packer_exe=${PACKER_EXE:-$(command -v packer.exe || true)}
  [[ -n $packer_exe ]] || die "VMware builds use the Windows Packer: put packer.exe on PATH or set PACKER_EXE"
  # win/run-packer.cmd puts win/xorriso.cmd (which calls WSL's xorriso) on the Windows PATH.
  export OLYMPUS_PACKER=$packer_exe OLYMPUS_WSL_DISTRO=${WSL_DISTRO_NAME:-}
  export WSLENV="${WSLENV:+$WSLENV:}OLYMPUS_PACKER/p:OLYMPUS_WSL_DISTRO"
  build cmd.exe /c "$(wslpath -w "$here/win/run-packer.cmd")"
  exit
fi

command -v packer >/dev/null || die "Packer is not installed in WSL"
if [[ $provider == qemu ]]; then
  command -v qemu-system-x86_64 >/dev/null || die "QEMU is not installed: sudo apt install qemu-system-x86 qemu-utils ovmf"
  [[ -r /dev/kvm && -w /dev/kvm ]] || die "KVM isn't usable. After each WSL restart, run from PowerShell: wsl -d $WSL_DISTRO_NAME -u root -- sh -c 'modprobe kvm_intel && chmod 666 /dev/kvm'"
  # Ubuntu 24.04's ovmf names its firmware files *_4M.fd, which Packer doesn't look for.
  if [[ ! -e /usr/share/OVMF/OVMF_VARS.fd && -e /usr/share/OVMF/OVMF_VARS_4M.fd ]]; then
    extra+=(-var qemu_efi_x86_code=/usr/share/OVMF/OVMF_CODE_4M.fd -var qemu_efi_x86_vars=/usr/share/OVMF/OVMF_VARS_4M.fd)
  fi
  build packer
  exit
fi
command -v python3 >/dev/null || die "python3 is not installed in WSL"
python.exe -c pass >/dev/null 2>&1 || die "python.exe doesn't run from WSL: install Python on Windows and add it to PATH"
export PATH="$here/bin:$PATH" # our VBoxManage, ahead of any other
# Packer's plugins talk over unix sockets in the temp folder, which Windows drives can't hold.
unset TMPDIR PACKER_TMP_DIR VBOX_INSTALL_PATH

OLYMPUS_WSL_STATE=$(mktemp -d /tmp/olympus-wsl.XXXXXX)
export OLYMPUS_WSL_STATE
stop_relays() {
  [[ ! -s $OLYMPUS_WSL_STATE/relay.pids ]] || xargs kill <"$OLYMPUS_WSL_STATE/relay.pids" 2>/dev/null || true
  echo "Relay log: $OLYMPUS_WSL_STATE/relay.log"
}
trap stop_relays EXIT

build packer
