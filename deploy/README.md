# Deploy — Vagrant, provider-abstracted

```sh
cd deploy
vagrant up                                    # every VM with enabled: true in config.yml
OLYMPUS_SCENARIO=linux-only vagrant up        # layer scenarios/linux-only.yml over the config
OLYMPUS_TAGS=sysmon vagrant provision windows11
vagrant up --provider virtualbox              # override provider auto-selection
```

## Files

| File | Purpose |
|------|---------|
| `config.yml` | The variable surface: network, VMs and their roles/modules, versions, sources, detection settings. |
| `config.local.yml` | Your overrides, gitignored. Start from `config.local.yml.example`. |
| `Vagrantfile` | Kept thin: it defines VMs from the config and wires up provisioning. |
| `lib/olympus_config.rb` | The single resolver. It merges config, local config and scenario, validates the result, generates secrets, and picks the provider. |
| `providers/*.rb` | One file per hypervisor. Every provider is configured on every VM, and Vagrant applies the one in use. |
| `scripts/bootstrap-ansible.sh` | Pinned `ansible-core` in a venv inside each Linux guest. Boxes built by Olympus already have it baked in. |
| `.state/` | Generated and gitignored: `secrets.json` (mode 0600) and `resolved.json`, which the CLI reads. |

## Provider selection (`provider.default: auto`)

1. `VAGRANT_DEFAULT_PROVIDER` or `--provider` always win.
2. VMware (`vagrant-vmware-desktop`), when installed. This is the recommended choice on every host OS.
3. Parallels on Apple Silicon, when `vagrant-parallels` is installed.
4. libvirt on Linux, when `vagrant-libvirt` is installed.
5. QEMU on Apple Silicon, when `vagrant-qemu` is installed.
6. VirtualBox, the x86 fallback that needs no plugin.

Boxes are consumed with `box_architecture: auto`, so Apple Silicon hosts pull arm64 boxes natively.
A guest that has no arm64 box falls back to x86 emulation, which is much slower. Plan your
scenarios around which guests run natively.

## Bring-up order

Vagrant starts elastomic first, then redops, then the victims. Victims wait up to 15 minutes for
elastomic's enrollment share at `http://<elastomic>:8088/`, which serves only `ca.crt` and
`enrollment.json`. When `caldera_agent` is on, they also wait for the Caldera server on redops.

## Provider notes

* **VMware:** needs `vagrant plugin install vagrant-vmware-desktop` and the
  [Vagrant VMware Utility](https://developer.hashicorp.com/vagrant/install/vmware).
  If VirtualBox is also installed, its host-only adapter holds 192.168.56.0/24 and VMware refuses to
  create a network on the same subnet ("would collide with another device"). Disable that adapter, or
  move the lab: set `lab.network_cidr` and every VM's `ip` to another /24 in `config.local.yml`.
  A VM is bound to one provider, so to run the same lab under both, give Vagrant a separate state
  directory with `VAGRANT_DOTFILE_PATH`.
* **VirtualBox / libvirt / QEMU:** the repo is synced into the guest with rsync (Vagrant ships it on
  Windows). Run `vagrant rsync` after you edit roles.
  `vagrant-qemu` doesn't configure private networks, so `providers/qemu.rb` attaches a shared
  multicast NIC with a fixed MAC to each VM, and `scripts/qemu-lab-nic.sh` assigns it the VM's
  `ip`. This applies to Linux guests only, since Windows guests have no SSH.
* **libvirt under WSL2:** possible for testing Linux boxes, with Ubuntu 24.04 in WSL2 and nested KVM.
  Install `vagrant`, `libvirt-daemon`, `libvirt-clients`, `dnsmasq-base`, `libvirt-dev`, `build-essential`,
  `ruby-dev` and `pkg-config`, then `vagrant plugin install vagrant-libvirt`. WSL has no systemd, so
  after each WSL restart: load KVM and open the device
  (`wsl -d Ubuntu-24.04 -u root -- sh -c 'modprobe kvm_intel && chmod 666 /dev/kvm'`), and start the
  daemons by hand as root (`libvirtd -d` and `virtlogd -d`). The first time you also need the `libvirt`
  group (add your user to it), the system users `libvirt-qemu` (in group `kvm`) and `libvirt-dnsmasq`,
  `/var/log/libvirt`, `/run/libvirt`, and `/etc/libvirt/libvirtd.conf` with
  `unix_sock_group = "libvirt"`, `unix_sock_rw_perms = "0770"` and `auth_unix_rw = "none"`.
  All three VMs were provisioned this way, with their agents enrolled (see `docs/platforms.md`). Vagrant leaves
  imported images in `/var/lib/libvirt/images`; delete them after `vagrant destroy`. The libvirt
  boxes the repo builds are BIOS boxes, except windows11, which is UEFI (see `packer/README.md`).
* **Hyper-V** isn't supported, because it has no host-only networking for Vagrant. On Windows hosts
  where Hyper-V is enabled, VMware and VirtualBox run on the Windows Hypervisor Platform.
