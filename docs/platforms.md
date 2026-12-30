# Building and running Olympus on each platform

This is the hand-off guide. It says, per host platform and hypervisor, how to build the three boxes
(`rocky9`, `elastomic`, `windows11`), register them with Vagrant, bring the range up and prove it
works. **Section 1 is the status table. Start there and pick up at the first row that isn't `done`.**
When you test something, update the table and the log at the bottom of this file in the same commit.

Terms used throughout:

* **Box** — a Vagrant box built by Packer from `packer/`. Files land in `packer/_output/` as
  `<label>-olympus-<box>-<arch>-<version>.box`. The label is `virtualbox`, `vmware` or `libvirt`.
* **Vagrant provider** — `virtualbox`, `vmware_desktop` or `libvirt`. Pass it to `olympus up
  --provider`. (`olympus build --provider` uses the short names `virtualbox`, `vmware` and `qemu`.
  QEMU builds produce libvirt boxes.)
* **Range** — the three VMs started by `deploy/Vagrantfile`. Elastomic starts first, then the others
  wait for its enrollment share.

## 1. Status

"Verified" means it ran start to finish and the checks in section 7 passed. Dates are when it was
checked. Everything marked `untested` has never been run, so expect to fix things.

| Host | Hypervisor | Build boxes | Bring up and provision | Notes |
|---|---|---|---|---|
| Windows 11 + WSL2 | VirtualBox 7.2.4 | verified: all three (WSL, 2026-12-24/25) | verified: all three; rocky9 and elastomic agents online; windows11 agent online but **Defend unit degraded** (2026-12-25) | section 3 |
| Windows 11 + WSL2 | VMware Workstation | boxes exist (built 2026-12-13/15) | verified: all three, all agents online (2026-12-25) | needs a lab CIDR other than 192.168.56.0/24 if VirtualBox is installed; section 3.4 |
| Windows 11 + WSL2 | libvirt/QEMU (inside WSL) | verified: all three (2026-12-24/25) | verified: all three, agents online (2026-12-25) | section 3.5 |
| Linux (native) | libvirt/QEMU | untested | untested | section 4 |
| Linux (native) | VirtualBox | untested | untested | section 4 |
| Linux (native) | VMware Workstation | untested (CI workflow `build-boxes.yml` targets this) | untested | section 4 |
| macOS Intel | VMware Fusion / VirtualBox | untested | untested | section 5 |
| macOS Apple Silicon | VMware Fusion / Parallels / QEMU | untested | untested | needs an ARM64 Windows 11 ISO; section 5 |

Not supported: Hyper-V (no host-only networking for Vagrant).

Ludus (a Proxmox-based range platform) is a separate deployment target, not a hypervisor row: see [ludus.md](ludus.md). Untested against a live server.

## 2. Common to every platform

### 2.1 Install

* [Vagrant](https://developer.hashicorp.com/vagrant/install) and one hypervisor. Python 3.9+ for the
  `olympus` CLI. Packer is needed only to build boxes. Packer 1.10+ for Linux boxes, 1.16+ for
  Windows 11 (the CD answer files). Windows 11 also needs an ISO-creation tool for those files on Linux/macOS:
  `xorriso` (apt/dnf), or `mkisofs`/`genisoimage`; Packer fails with "could not find a supported CD ISO
  creation command" without one.
* Run `./olympus prereqs --provider <vmware|virtualbox|qemu|ludus> --box <rocky9|elastomic|windows11>` first
  (`.\olympus.ps1 prereqs ...` on Windows; `--deploy-only` skips the Packer checks). It checks Python, git, Vagrant,
  rsync, the provider and its plugin, and for builds Packer's version, the ISO tool, the Windows 11 ISO and free
  disk, then prints one install command for the missing distro packages. Without `--provider` it lists which
  providers are ready. Ansible is not needed on the host.
* Provider plugins: `vagrant plugin install vagrant-vmware-desktop` (plus the Vagrant VMware Utility),
  `vagrant-libvirt`, `vagrant-parallels` or `vagrant-qemu`. VirtualBox needs no plugin.

### 2.2 Build, register, up

```sh
./olympus build rocky9    --provider virtualbox     # or vmware | qemu
./olympus build elastomic --provider virtualbox
./olympus build windows11 --provider virtualbox     # needs the ISO, see 2.3
./olympus up --provider virtualbox                  # vagrant names: virtualbox | vmware_desktop | libvirt
./olympus creds                                     # Kibana URL and generated passwords
```

`olympus build` runs Packer and then `vagrant box add --force --name olympus/<box> --provider <p>`.
Add `--no-add` to skip registering. By hand, the registering step for a box built elsewhere is:

```sh
vagrant box add --force --name olympus/rocky9 --provider libvirt packer/_output/libvirt-olympus-rocky9-x86_64-2026.12.0.box
```

`./olympus provision [vm]` re-runs provisioning. It also rsyncs the repo first, because providers
other than VMware copy the repo into the guest and don't re-sync on `vagrant provision`.
If the very first sync into a VM failed, Vagrant doesn't remember the folder and `vagrant rsync` skips it
without a message; run `./olympus reboot <vm> --provision` instead.
`./olympus halt` stops the VMs. Leave them halted when you finish.

### 2.3 Windows 11 ISO

Download the Enterprise Evaluation ISO from the Microsoft Evaluation Center into
`packer/_iso/windows11-enterprise-eval-x86_64.iso` (no stable URL exists). The template passes
`iso_checksum=none` by default, so the build warns about the checksum. There is no ARM64 evaluation ISO
(see section 5).

### 2.4 Provider selection and state

* `--provider` on `olympus up` wins. The Vagrantfile also reads `VAGRANT_DEFAULT_PROVIDER`; the CLI
  now sets it from `--provider` (commit 61fc010). **Other `olympus`/`vagrant` commands you run
  yourself need the same variable**, otherwise the Vagrantfile picks VMware whenever its plugin is
  installed. Symptom of getting it wrong: VirtualBox runs fail with "unable to mount VirtualBox
  shared folders" because the VMware shared-folder branch was chosen.
* A VM belongs to one provider. To keep two providers' VMs side by side, point each at its own state
  directory: `VAGRANT_DOTFILE_PATH=<path>` (we used `deploy/.vagrant-vmware`).
* Normally one hypervisor is used at a time, so none of that applies.

### 2.5 Verify a range (the definition of "done")

1. `./olympus up --provider <p>` exits 0 and every Ansible `PLAY RECAP` shows `failed=0`.
2. Elasticsearch answers and the cluster is green or yellow (yellow is normal on one node):
   `curl -sk -u elastic:<password> https://<elastomic-ip>:9200/_cluster/health`. The password is in
   `deploy/.state/secrets.json` under `elastic_password`. **Never print that file.**
3. Fleet shows every agent online:
   `curl -sk -u elastic:<password> -H 'kbn-xsrf: x' 'https://<kibana-host>:5601/api/fleet/agents?perPage=20'`
   and read `status` and `local_metadata.host.hostname`. Expect rocky9, windows11 and the Fleet server.
   Agents left over from VMs you destroyed show offline; that's harmless.
4. The host can't always reach the lab network. If `https://<elastomic-ip>:5601` times out, use the
   NAT port forward: `https://127.0.0.1:5601` (VMware and VirtualBox both forward it).
5. Optional end-to-end check: `./olympus dataset run --technique T1059.001 --host windows11`.

### 2.6 Debugging builds

* `PACKER_LOG=1 PACKER_LOG_PATH=<file>` before the build. Packer deletes its output directory when a
  build fails, so the log is the only evidence.
* Watch a build VM: VirtualBox Manager "Show" (VRDP/RDP won't work unless the Extension Pack version
  matches VirtualBox), VMware's own console, or VNC for QEMU (the URL is in Packer's output).
* Durations seen on one 12-core/36 GB machine: rocky9 17–23 min, elastomic 25 min (VirtualBox) to 60 min
  (QEMU), windows11 83 min (VirtualBox) to 105 min (QEMU).
* `git add -A` fails while a Packer output directory (`packer/windows11/output-*`) is being written. Add
  files by name. Never commit `packer/*/output-*`, `packer/_output` or `packer/_iso`.

## 3. Windows host, building from WSL2

Building runs in WSL2 (Ubuntu 24.04) so one Linux Packer drives everything. Deploying can run on
Windows (VirtualBox, VMware) or inside WSL (libvirt). Details of the helper scripts are in
[`packer/README.md`](../packer/README.md#building-from-wsl).

### 3.1 One-time WSL setup

In Ubuntu: `packer` (1.10+), `qemu-system-x86`, `qemu-utils`, `ovmf`, `swtpm`, `xorriso`, `python3`,
`rsync`. Keep the repo on a Windows drive (`/mnt/c/...`). Then, after **every** WSL restart, from
PowerShell, to make KVM usable:

```powershell
wsl -d Ubuntu-24.04 -u root -- sh -c 'modprobe kvm_intel && chmod 666 /dev/kvm'
```

Start long builds detached inside WSL (`setsid nohup bash script.sh &`). A build started as a plain
background process died when the WSL session ended.

### 3.2 Build

```powershell
wsl -d Ubuntu-24.04 -- bash packer/wsl/build.sh rocky9 --provider virtualbox
wsl -d Ubuntu-24.04 -- bash packer/wsl/build.sh elastomic --provider qemu
wsl -d Ubuntu-24.04 -- bash packer/wsl/build.sh windows11 --provider vmware
```

Add `-force` to overwrite an earlier box. Extra arguments go to `packer build`. `--provider` is
`virtualbox`, `vmware` or `qemu`. Boxes go to `packer/_output/`.

### 3.3 VirtualBox

Register the Windows-side Vagrant boxes, then bring the range up from the repo root in Git Bash or
PowerShell:

```sh
vagrant box add --force --name olympus/rocky9 --provider virtualbox packer/_output/virtualbox-olympus-rocky9-x86_64-2026.12.0.box   # repeat per box
VAGRANT_DEFAULT_PROVIDER=virtualbox ./olympus up --provider virtualbox
VAGRANT_DEFAULT_PROVIDER=virtualbox ./olympus provision
```

Known issues:

* **Stale VM blocks a rebuild.** If a build is killed, `VBoxManage unregistervm olympus-<box>-x86_64`
  and delete its folder under your VirtualBox machine folder ("Machine settings file already exists").
* **Old rocky9 box refuses SSH** ("Not allowed at this time", rsync fails). The box from 2026-12-14
  predates fixes; rebuild it. Always rebuild a box after template changes.
* **Elasticsearch or Kibana doesn't become ready in time.** elastomic needs 6 GB of RAM the host really has
  free (4 GB with `--scenario linux-only`), and nested virtualization is much slower. The failed run prints memory,
  container state and logs. If it is only slow, set `vars: { elastic_start_timeout: 7200 }` in
  `deploy/config.local.yml`. Then run `./olympus provision elastomic`; it continues where it stopped.
* **Windows 11 Defend degraded.** On VirtualBox the windows11 agent shows `degraded` because the
  Elastic Defend unit reports a degraded policy. The data components are healthy and the same agent is
  online on libvirt. Cause not found; start with the endpoint log under
  `C:\Program Files\Elastic\Endpoint\state\log` on the guest.
* **VirtualBox 7.2.4 with Extension Pack 7.0.22:** VRDP doesn't listen. Match the versions or use
  VirtualBox Manager.
* `vboxsf` mount failures from the guest additions appear in boxes but the repo uses rsync, so they
  don't block anything once the provider variable (2.4) is right.

### 3.4 VMware Workstation

Needs `vagrant-vmware-desktop` and the Vagrant VMware Utility. Boxes can come from `build.sh --provider
vmware` (uses the Windows `packer.exe`, 1.16+ for windows11).

```powershell
$env:VAGRANT_DEFAULT_PROVIDER = "vmware_desktop"; .\olympus up --provider vmware_desktop
```

* **Network collision.** If VirtualBox is installed, its host-only adapter holds 192.168.56.0/24 even
  with every VirtualBox VM off, and VMware stops with "would collide with another device". Either
  disable that adapter, or put this in the Git-ignored `deploy/config.local.yml`, moving every VM's IP
  (including `redops`, even if unused) into the new /24:

  ```yaml
  lab: { network_cidr: 192.168.57.0/24 }
  vms:
    elastomic: { ip: 192.168.57.10 }
    windows11: { ip: 192.168.57.11 }
    rocky9:    { ip: 192.168.57.12 }
    redops:    { ip: 192.168.57.20 }
  ```
* VMs don't appear in Workstation's library by themselves. Use File > Open on the `.vmx` files under
  the Vagrant state directory (`.vagrant/machines/<vm>/vmware_desktop/<id>/*.vmx`).
* Kibana from the host: `https://127.0.0.1:5601`. The lab IP isn't routable from Windows.
* Windows provisioning sometimes hits a transient DNS failure in the guest
  (`codeload.github.com` not resolved). Re-run `./olympus provision windows11`.

### 3.5 libvirt/QEMU inside WSL

This tests the Linux/KVM path without a Linux host. It is also the best model of native Linux.

1. Install in Ubuntu: `vagrant`, `libvirt-daemon-system`, `libvirt-clients`, `dnsmasq-base`,
   `libvirt-dev`, `build-essential`, `ruby-dev`, `pkg-config`, `rsync`, `ovmf`, `swtpm`, then
   `vagrant plugin install vagrant-libvirt`. Add your user to `libvirt`. Set `unix_sock_group =
   "libvirt"`, `unix_sock_rw_perms = "0770"` and `auth_unix_rw = "none"` in
   `/etc/libvirt/libvirtd.conf`.
2. After every WSL restart, as root (no systemd): `mkdir -p /run/libvirt; virtlogd -d; libvirtd -d`
   (`wsl -d Ubuntu-24.04 -u root -- bash -c '...'` needs no password). If a socket-activated
   `libvirtd --timeout=120` is already running without a socket, kill it and start `libvirtd -d`.
3. Vagrant refuses to run from `/mnt/c`. Copy the repo into the WSL filesystem:
   `rsync -a --delete --exclude .git --exclude packer/_output --exclude packer/_iso --exclude '.vagrant' /mnt/c/.../olympus/ ~/olympus-vt/`
   and run from `~/olympus-vt`.
4. Register the boxes (`--provider libvirt`, see 2.2), then:

   ```sh
   cd ~/olympus-vt && ./olympus up --provider libvirt
   ```

   Vagrant starts all three VMs; use `./olympus up --provider libvirt elastomic` first if memory is
   tight. The Windows 11 libvirt box is UEFI with a vTPM, SATA disk and e1000e NIC.
5. Inside WSL, Kibana is at `https://<elastomic-ip>:5601`, where the IP comes from
   `virsh -c qemu:///system net-dhcp-leases vagrant-libvirt`; the lab IPs are on a private network.

Build notes for QEMU (all fixed in the templates, but the reasoning matters if a host differs):

* QEMU's `-drive if=sata` is invalid. The Windows 11 template uses `disk_interface = "ide"`, which is the
  AHCI/SATA controller on q35.
* OVMF only shows "Press any key to boot from CD" a few seconds after power-on. The boot command
  presses space about 20 times over 40 seconds. Three presses in the first two seconds missed it, so
  Windows never installed and WinRM timed out after 50 minutes.
* The OVMF paths are `/usr/share/OVMF/OVMF_CODE_4M.fd` and `OVMF_VARS_4M.fd` (Ubuntu). Other
  distributions use other paths (`qemu_efi_x86_64_code`/`_vars` variables; the Windows 11
  `Vagrantfile.template` has them hard-coded for libvirt too).

## 4. Native Linux (untested)

Expected to be the simplest path, because it is what section 3.5 does without WSL's workarounds.
Treat every command as a hypothesis to verify, and record what you change.

### 4.1 libvirt/QEMU (recommended on Linux)

1. Install `qemu-system-x86`, `qemu-utils`, `ovmf`, `swtpm`, `xorriso`, `libvirt-daemon-system`,
   `libvirt-clients`, `libvirt-dev`, `dnsmasq-base`, `vagrant`, `packer`, `rsync`; add yourself to the
   `libvirt` and `kvm` groups and log out and in. `vagrant plugin install vagrant-libvirt`. Confirm
   `/dev/kvm` is openable and `virsh -c qemu:///system list` works.
2. Build: `./olympus build rocky9 --provider qemu` (and `elastomic`, `windows11`). The
   `qemu_accelerator` variable defaults to `kvm`. Distros whose OVMF files live elsewhere need
   `-var qemu_efi_x86_64_code=... -var qemu_efi_x86_64_vars=...` through `olympus build --var`.
3. `./olympus up --provider libvirt`, then run the checks in 2.5.
4. Things to confirm: the `libvirt` Vagrantfile blocks (`deploy/providers/libvirt.rb` and
   `packer/windows11/Vagrantfile.template` for the OVMF loader and NVRAM paths) match your distro; the
   Windows box's NVRAM path `/var/lib/libvirt/qemu/nvram/` is writable by libvirt; AppArmor/SELinux
   doesn't block the images in `/var/lib/libvirt/images`.

### 4.2 VirtualBox

Install VirtualBox and match the Extension Pack. If the host runs KVM modules that grab VT-x (kernel 6.12+),
set `kvm.enable_virt_at_load=0` and reboot, or VirtualBox VMs won't start (see
`packer/ci/bootstrap-runner.sh`). `./olympus build <box> --provider virtualbox`, then `./olympus up
--provider virtualbox`. Native Linux builds don't need the WSL translator or relay.

### 4.3 VMware Workstation

Install the Workstation `.bundle` from Broadcom (login needed) and `vagrant-vmware-desktop`. Same
KVM caveat as above. `./olympus build <box> --provider vmware`. `packer/ci/bootstrap-runner.sh` and
`.github/workflows/build-boxes.yml` describe a full Ubuntu 24.04 build host that does VirtualBox and
VMware builds; that CI path has never been run.

## 5. macOS (untested)

* **Intel:** VMware Fusion (recommended) or VirtualBox. Same flow as section 4.2/4.3, with
  `./olympus build <box> --provider vmware|virtualbox`. Check that Fusion's host-only network doesn't
  overlap 192.168.56.0/24 (the same collision logic as 3.4); if it does, use the `config.local.yml`
  override.
* **Apple Silicon:** VMware Fusion (free for personal use) is the recommended provider, with native
  arm64 guests. Parallels (`vagrant-parallels`) and QEMU (`vagrant-qemu`) are alternatives.
  * Build arm64 boxes with `-var arch=aarch64`: `./olympus build rocky9 --provider vmware --arch aarch64`.
  * QEMU on macOS needs `-var qemu_accelerator=hvf` and
    `-var qemu_efi_aarch64=/opt/homebrew/share/qemu/edk2-aarch64-code.fd`.
  * There is no ARM64 Windows 11 evaluation ISO. Create one (Microsoft's ARM64 media or UUP), place it
    at the ISO path and pass `-var arch=aarch64 -var iso_url=...`. VMware Tools on ARM64 is installed
    from Fusion's menu after the build.
  * The windows11 arm64 build, and arm64 QEMU boxes generally, have never been run.
  * `vagrant-qemu` can't configure private networks. `deploy/providers/qemu.rb` attaches a shared
    multicast NIC with a fixed MAC and `scripts/qemu-lab-nic.sh` assigns the lab IP. Linux guests only.

## 6. Files to know

| Path | Purpose |
|---|---|
| `olympus`, `olympus.ps1`, `cli/olympus/` | The CLI and its menu (`tui.py`). `helptext.py` holds the text that both the menu and `-h` show. `python -W error::ResourceWarning -m unittest discover cli/tests` runs its tests. |
| `packer/<box>/*.pkr.hcl` | Packer templates and variables. `packer fmt -check` and `packer validate -only='<source>.<box>'` run in CI. |
| `packer/wsl/` | `build.sh`, the `VBoxManage` translator, `relay.py` and the `win` xorriso shim for WSL builds. |
| `deploy/Vagrantfile`, `deploy/providers/*.rb` | The range. `deploy/config.yml` is the committed config; `deploy/config.local.yml` is Git-ignored. |
| `deploy/.state/` | Generated and ignored: `secrets.json` (never print it) and `resolved.json`. |
| `windows/modules/*.ps1`, `ansible/roles/*` | Provisioning for Windows and Linux guests. |
| `TODO.md`, `changelog.md` | Open work and history. |

## 7. Log

Add one line per test: date, host, hypervisor, what ran, result, commit.

| Date | Host / hypervisor | Result | Commit |
|---|---|---|---|
| 2026-12-24 | Windows + WSL, VirtualBox | elastomic and windows11 built and booted | — |
| 2026-12-24/25 | Windows + WSL, QEMU | rocky9, elastomic, windows11 built | 28e513b |
| 2026-12-25 | WSL libvirt | all three booted and provisioned, agents online | b3dfc00 |
| 2026-12-25 | Windows, VirtualBox | all three provisioned; windows11 Defend degraded; rocky9 rebuilt | 61fc010 |
| 2026-12-25 | Windows, VMware Workstation | all three provisioned, agents online (lab on 192.168.57.0/24) | 7072041 |
