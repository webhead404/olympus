#!/usr/bin/env bash
# Turn a fresh Ubuntu 24.04 machine into the Olympus box builder (a self-hosted GitHub Actions runner).
# Safe to re-run: each step skips what is already done. Run as the user that will own the builds; it
# uses sudo where needed. See packer/README.md "CI: building boxes".
#
#   ./bootstrap-runner.sh --win11-iso ~/Win11.iso --vmware-bundle ~/VMware-Workstation-*.bundle
#
# Options:
#   --repo URL            repository to register with (default: https://github.com/webhead404/olympus)
#   --win11-iso PATH      Windows 11 Enterprise Evaluation ISO; copied to ~/olympus-iso
#   --vmware-bundle PATH  VMware Workstation installer (Broadcom needs a login, so download it yourself)
#   --no-runner           install the tools only, don't register a runner
#   --dry-run             print what would run, change nothing
#
# The runner registration token is asked for interactively (or read from RUNNER_TOKEN). Get it from
# the repository: Settings > Actions > Runners > New self-hosted runner.
set -euo pipefail

REPO_URL="https://github.com/webhead404/olympus"
LABEL="olympus-builder"
PACKER_VERSION="1.16.3" # keep in step with .github/workflows/build-boxes.yml
VBOX_PACKAGE="virtualbox-7.2"
VBOX_KEY_FPR="B9F8D658297AF3EFC18D5CDFA2F683C52980AECF"
RUNNER_DIR="$HOME/actions-runner"
ISO_DIR="$HOME/olympus-iso"
win11_iso="" vmware_bundle="" register=1 dry_run=0 reboot_needed=0 relogin_needed=0

log()  { printf '\n==> %s\n' "$*"; }
warn() { printf 'WARNING: %s\n' "$*" >&2; }
die()  { printf 'ERROR: %s\n' "$*" >&2; exit 1; }
run()  { if ((dry_run)); then printf '  [dry-run] %s\n' "$*"; else "$@"; fi; }

while (($#)); do
  case $1 in
    --repo)          REPO_URL=${2:?--repo needs a URL}; shift 2 ;;
    --win11-iso)     win11_iso=${2:?--win11-iso needs a path}; shift 2 ;;
    --vmware-bundle) vmware_bundle=${2:?--vmware-bundle needs a path}; shift 2 ;;
    --no-runner)     register=0; shift ;;
    --dry-run)       dry_run=1; shift ;;
    -h|--help)       awk 'NR>1 && /^#/ {sub(/^# ?/, ""); print; next} NR>1 {exit}' "$0"; exit 0 ;;
    *)               die "unknown option: $1 (see --help)" ;;
  esac
done

# --- checks ---------------------------------------------------------------------------------------
log "Checking this machine"
((EUID != 0)) || die "run as your normal user, not root (the runner and VMs belong to that user)"
[[ $(uname -m) == x86_64 ]] || die "x86_64 only"
# shellcheck source=/dev/null
. /etc/os-release
[[ ${ID:-} == ubuntu ]] || die "written for Ubuntu 24.04; this is ${PRETTY_NAME:-unknown}"
[[ ${VERSION_ID:-} == 24.04 ]] || warn "tested layout is 24.04; this is ${VERSION_ID:-unknown}"
grep -Eqw 'vmx|svm' /proc/cpuinfo || die "no hardware virtualization (enable VT-x/AMD-V, or nested virtualization)"
free_gb=$(df -BG --output=avail "$HOME" | tail -1 | tr -dc '0-9')
((free_gb >= 150)) || warn "only ${free_gb} GB free in $HOME; the builds want about 150 GB"
[[ -z $win11_iso     || -f $win11_iso     ]] || die "no such ISO: $win11_iso"
[[ -z $vmware_bundle || -f $vmware_bundle ]] || die "no such installer: $vmware_bundle"

# --- packages -------------------------------------------------------------------------------------
log "Installing packages"
run sudo apt-get update -qq
run sudo apt-get install -y -qq git curl gpg unzip tar xorriso python3 build-essential qemu-system-x86 qemu-utils "linux-headers-$(uname -r)"

# --- VirtualBox (Oracle's repository: the distro package lags behind new kernels) ------------------
if dpkg -s "$VBOX_PACKAGE" >/dev/null 2>&1; then
  log "VirtualBox already installed"
else
  log "Installing $VBOX_PACKAGE from Oracle's repository"
  keyring=/usr/share/keyrings/oracle-virtualbox.gpg
  if ((dry_run)); then
    echo "  [dry-run] fetch Oracle's key, require fingerprint $VBOX_KEY_FPR, add the apt repository"
  else
    key=$(mktemp)
    curl -fsSL https://www.virtualbox.org/download/oracle_vbox_2016.asc -o "$key"
    gpg --show-keys --with-colons "$key" | grep -q "^fpr:.*:${VBOX_KEY_FPR}:" ||
      die "Oracle's signing key does not have the expected fingerprint; not installing"
    gpg --dearmor <"$key" | sudo tee "$keyring" >/dev/null
    rm -f "$key"
    echo "deb [arch=amd64 signed-by=$keyring] https://download.virtualbox.org/virtualbox/debian ${VERSION_CODENAME} contrib" |
      sudo tee /etc/apt/sources.list.d/virtualbox.list >/dev/null
  fi
  run sudo apt-get update -qq
  run sudo apt-get install -y -qq "$VBOX_PACKAGE"
fi
if ! id -nG | grep -qw vboxusers; then run sudo usermod -aG vboxusers "$USER"; fi

# --- Packer (the workflow brings its own; this is for building by hand) ----------------------------
if [[ $(packer version 2>/dev/null | head -1) == "Packer v$PACKER_VERSION" ]]; then
  log "Packer $PACKER_VERSION already installed"
else
  log "Installing Packer $PACKER_VERSION"
  base="https://releases.hashicorp.com/packer/$PACKER_VERSION"
  zip="packer_${PACKER_VERSION}_linux_amd64.zip"
  if ((dry_run)); then
    echo "  [dry-run] download $base/$zip, check its SHA256, install to /usr/local/bin"
  else
    tmp=$(mktemp -d)
    curl -fsSL "$base/$zip" -o "$tmp/$zip"
    curl -fsSL "$base/packer_${PACKER_VERSION}_SHA256SUMS" | grep " $zip\$" >"$tmp/sums"
    (cd "$tmp" && sha256sum -c sums >/dev/null) || die "Packer download failed its checksum"
    unzip -oq "$tmp/$zip" packer -d "$tmp"
    sudo install -m 0755 "$tmp/packer" /usr/local/bin/packer
    rm -rf "$tmp"
  fi
fi

# --- VMware Workstation ----------------------------------------------------------------------------
if command -v vmrun >/dev/null 2>&1; then
  log "VMware Workstation already installed"
elif [[ -n $vmware_bundle ]]; then
  log "Installing VMware Workstation (the installer will ask you to accept VMware's licence)"
  run sudo sh "$vmware_bundle" --console
  run sudo vmware-modconfig --console --install-all
else
  warn "VMware Workstation is not installed: the vmware-iso builds will fail. Re-run with --vmware-bundle."
fi

# --- KVM must not hold VT-x/AMD-V, or VirtualBox and VMware VMs don't start ------------------------
if modinfo -p kvm 2>/dev/null | grep -q '^enable_virt_at_load'; then
  conf=/etc/modprobe.d/olympus-kvm.conf
  if [[ ! -f $conf ]]; then
    log "Telling KVM to claim the CPU only while a KVM guest runs"
    if ((dry_run)); then echo "  [dry-run] write $conf"
    else echo 'options kvm enable_virt_at_load=0' | sudo tee "$conf" >/dev/null; fi
  fi
  [[ $(cat /sys/module/kvm/parameters/enable_virt_at_load 2>/dev/null) != Y ]] || reboot_needed=1
fi

# --- QEMU builds need /dev/kvm; the kvm group grants it --------------------------------------------
if ! id -nG "$USER" | tr ' ' '\n' | grep -qx kvm; then
  log "Adding $USER to the kvm group (for the qemu builds)"
  run sudo usermod -aG kvm "$USER"
  relogin_needed=1
fi

# --- Windows 11 ISO --------------------------------------------------------------------------------
iso_path="" iso_sha=""
if [[ -n $win11_iso ]]; then
  log "Putting the Windows 11 ISO in $ISO_DIR"
  iso_path="$ISO_DIR/windows11-enterprise-eval-x86_64.iso"
  run mkdir -p "$ISO_DIR"
  [[ $win11_iso -ef $iso_path ]] || run cp --reflink=auto "$win11_iso" "$iso_path"
  iso_sha=$(sha256sum "$win11_iso" | cut -d' ' -f1)
fi

# --- GitHub Actions runner -------------------------------------------------------------------------
if ((!register)); then
  log "Skipping runner registration (--no-runner)"
elif [[ -f $RUNNER_DIR/.runner ]]; then
  log "Runner already registered in $RUNNER_DIR"
  if [[ ! -f $RUNNER_DIR/.service ]]; then
    ((dry_run)) || cd "$RUNNER_DIR"
    run sudo ./svc.sh install "$USER"
    run sudo ./svc.sh start
  fi
else
  log "Installing the GitHub Actions runner"
  release=$(curl -fsSL https://api.github.com/repos/actions/runner/releases/latest)
  version=$(python3 -c 'import json,sys; print(json.load(sys.stdin)["tag_name"].lstrip("v"))' <<<"$release")
  sha=$(python3 -c 'import json,re,sys; b=json.load(sys.stdin)["body"]; print(re.search(r"BEGIN SHA linux-x64 -->([0-9a-f]{64})", b).group(1))' <<<"$release")
  tarball="actions-runner-linux-x64-$version.tar.gz"
  if ((dry_run)); then
    echo "  [dry-run] download $tarball (sha256 $sha), register with $REPO_URL as '$LABEL', install the service"
  else
    mkdir -p "$RUNNER_DIR"
    cd "$RUNNER_DIR"
    curl -fsSLO "https://github.com/actions/runner/releases/download/v$version/$tarball"
    echo "$sha  $tarball" | sha256sum -c - >/dev/null || die "runner download failed its checksum"
    tar xzf "$tarball" && rm -f "$tarball"
    sudo ./bin/installdependencies.sh
    token=${RUNNER_TOKEN:-}
    [[ -n $token ]] || read -rsp "Runner registration token (input hidden): " token
    echo
    ./config.sh --unattended --url "$REPO_URL" --token "$token" --labels "$LABEL" --name "$(hostname)-$LABEL"
    sudo ./svc.sh install "$USER"
    sudo ./svc.sh start
  fi
fi

# --- what is left ----------------------------------------------------------------------------------
log "Done. Left to do on GitHub: Settings > Secrets and variables > Actions > Variables"
if [[ -n $iso_sha ]]; then
  printf '  OLYMPUS_WIN11_ISO        = %s\n  OLYMPUS_WIN11_ISO_SHA256 = %s\n' "$iso_path" "$iso_sha"
else
  echo "  OLYMPUS_WIN11_ISO and OLYMPUS_WIN11_ISO_SHA256 (re-run with --win11-iso to get the values)"
fi
if ((relogin_needed)); then log "LOG OUT AND BACK IN (or reboot) so the kvm group applies to the qemu builds"; fi
if ((reboot_needed)); then log "REBOOT before the first build so the KVM setting takes effect"; fi
