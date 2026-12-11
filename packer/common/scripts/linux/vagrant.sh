#!/usr/bin/env bash
# Standard Vagrant box conventions: passwordless sudo and the well-known insecure key
# (Vagrant swaps it for a per-machine key on first boot).
set -euo pipefail
echo 'vagrant ALL=(ALL) NOPASSWD: ALL' > /etc/sudoers.d/vagrant
chmod 0440 /etc/sudoers.d/vagrant
install -d -m 0700 -o vagrant -g vagrant /home/vagrant/.ssh
curl -fsSL https://raw.githubusercontent.com/hashicorp/vagrant/main/keys/vagrant.pub -o /home/vagrant/.ssh/authorized_keys
chown vagrant:vagrant /home/vagrant/.ssh/authorized_keys
chmod 0600 /home/vagrant/.ssh/authorized_keys
sed -i 's/^#\?UseDNS.*/UseDNS no/' /etc/ssh/sshd_config
