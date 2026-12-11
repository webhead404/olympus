#!/usr/bin/env bash
# Shrink the box: package caches, logs, machine identity, free space zeroed.
set -euo pipefail
if command -v apt-get >/dev/null; then apt-get -y autoremove --purge; apt-get clean; rm -rf /var/lib/apt/lists/*; fi
if command -v dnf >/dev/null; then dnf clean all; fi
rm -rf /tmp/* /var/tmp/* /root/.ansible /home/vagrant/.ansible
find /var/log -type f -exec truncate -s 0 {} +
truncate -s 0 /etc/machine-id
rm -f /var/lib/dbus/machine-id
cloud-init clean --logs 2>/dev/null || true
dd if=/dev/zero of=/EMPTY bs=1M 2>/dev/null || true
rm -f /EMPTY
sync
