#!/usr/bin/env bash
# Build a VirtualBox box from WSL2, using the VirtualBox installed on Windows.
#
#   packer/wsl/build.sh rocky9|elastomic|windows11 [extra 'packer build' arguments]
#
# Boxes are written to packer/_output. Needs Packer and python3 in WSL, Python on the Windows PATH,
# and the repository on a Windows drive. See packer/README.md "Building from WSL".
set -euo pipefail

here=$(dirname "$(readlink -f "$0")")
die() { echo "error: $*" >&2; exit 1; }

box=${1:-}
[[ $# -eq 0 ]] || shift
extra=()
case $box in
  rocky9) dir=rocky9 ;;
  elastomic) dir=rocky9 extra=(-var flavor=elastomic) ;;
  windows11) dir=windows11 ;;
  *) die "usage: build.sh rocky9|elastomic|windows11 [extra packer build arguments]" ;;
esac

# VirtualBox is a Windows program: it has to be able to open the answer files, ISOs and export folder.
[[ $here == /mnt/[a-z]/* ]] || die "clone the repository on a Windows drive (/mnt/c/...), not inside WSL"
command -v packer >/dev/null || die "Packer is not installed in WSL"
command -v python3 >/dev/null || die "python3 is not installed in WSL"
python.exe -c pass >/dev/null 2>&1 || die "python.exe doesn't run from WSL: install Python on Windows and add it to PATH"
[[ $box != windows11 ]] || command -v xorriso >/dev/null || die "windows11 needs xorriso: sudo apt install xorriso"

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

cd "$here/../$dir"
packer init .
packer build -only='virtualbox-iso.*' -var-file=../common/olympus.pkrvars.hcl "${extra[@]}" "$@" .
