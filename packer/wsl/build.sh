#!/usr/bin/env bash
# Build a box from WSL2 for the VirtualBox or VMware Workstation installed on Windows.
#
#   packer/wsl/build.sh rocky9|elastomic|windows11 [--provider virtualbox|vmware] [packer build arguments]
#
# virtualbox (default): Packer runs in WSL and drives Windows VirtualBox through bin/VBoxManage.
# vmware: runs the Windows packer.exe, so paths in extra arguments must be Windows paths.
# Boxes are written to packer/_output. See packer/README.md "Building from WSL".
set -euo pipefail

here=$(dirname "$(readlink -f "$0")")
die() { echo "error: $*" >&2; exit 1; }
usage="usage: build.sh rocky9|elastomic|windows11 [--provider virtualbox|vmware] [packer build arguments]"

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
[[ $provider == virtualbox || $provider == vmware ]] || die "$usage"

# The hypervisors are Windows programs: they have to be able to open the answer files, ISOs and output.
[[ $here == /mnt/[a-z]/* ]] || die "clone the repository on a Windows drive (/mnt/c/...), not inside WSL"

build() { # build <packer command...>
  cd "$here/../$dir"
  "$@" init .
  "$@" build "-only=$provider-iso.*" -var-file=../common/olympus.pkrvars.hcl "${extra[@]}" "${passthru[@]}" .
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
