#!/usr/bin/env bash
# vagrant-qemu cannot configure private networks, so providers/qemu.rb attaches a shared multicast
# NIC with a fixed MAC and this script gives it the VM's lab IP (persistently). Idempotent.
set -euo pipefail
: "${LAB_MAC:?}" "${LAB_IP:?}" "${LAB_PREFIX:?}"

dev="$(ip -o link | awk -v mac="${LAB_MAC,,}" 'tolower($0) ~ mac {sub(":", "", $2); print $2; exit}')"
[ -n "$dev" ] || { echo "no interface with MAC ${LAB_MAC}" >&2; exit 1; }

if command -v nmcli >/dev/null 2>&1 && systemctl is-active --quiet NetworkManager; then
  nmcli -t -f NAME con show | grep -qx olympus-lab || nmcli con add type ethernet ifname "$dev" con-name olympus-lab
  nmcli con mod olympus-lab ipv4.method manual ipv4.addresses "${LAB_IP}/${LAB_PREFIX}" ipv6.method disabled
  nmcli con up olympus-lab >/dev/null
elif [ -d /etc/netplan ]; then
  cat > /etc/netplan/60-olympus-lab.yaml <<YAML
network:
  version: 2
  ethernets:
    olympus-lab:
      match: {macaddress: "${LAB_MAC,,}"}
      set-name: ${dev}
      addresses: ["${LAB_IP}/${LAB_PREFIX}"]
YAML
  chmod 600 /etc/netplan/60-olympus-lab.yaml
  netplan apply
else
  ip addr replace "${LAB_IP}/${LAB_PREFIX}" dev "$dev" && ip link set "$dev" up
fi
echo "lab NIC ${dev} -> ${LAB_IP}/${LAB_PREFIX}"
