# Packer — golden boxes

Per-platform build and run steps, with what has and hasn't been tested, are in [docs/platforms.md](../docs/platforms.md).

HCL2 templates, one directory per OS. Shared values are in `common/olympus.pkrvars.hcl`. Each
directory declares the variables it uses, and Packer only warns about shared values that a
directory doesn't use.

| Box (`olympus build <box>`) | Directory | Sources | Arch |
|-----------------------------|-----------|---------|------|
| `elastomic` | `rocky9/`, as the `elastomic` build (Rocky is the default base; tested end to end) | vmware-iso, virtualbox-iso, qemu | x86_64, aarch64 |
| `rocky9` | `rocky9/` | vmware-iso, virtualbox-iso, qemu | x86_64, aarch64 |
| `windows11` | `windows11/` | vmware-iso, virtualbox-iso, qemu (x86_64 only) | x86_64, aarch64 (VMware Fusion) |

## What gets baked, and what doesn't

The rule is to bake what is slow and stable, and provision what is fast and variable.

* **Baked:** the OS install and updates, guest tools, the in-guest Ansible runtime
  (`/opt/olympus/ansible`), and the `common` role. The elastomic box also gets the `docker` role
  and the pinned Elastic images, pulled in advance.
* **Deploy time:** the Elastic stack itself, Fleet policy, agent enrollment, Sysmon, audit policy,
  Defender posture, Atomic Red Team, Caldera, and anything else a scenario toggles.
* **Never baked:** passwords, enrollment tokens and API keys.

## Building

```sh
cd packer/rocky9
packer init .
packer build -var-file=../common/olympus.pkrvars.hcl -only='vmware-iso.rocky9' .
vagrant box add --name olympus/rocky9 --provider vmware_desktop --architecture amd64 ../_output/vmware-olympus-rocky9-x86_64-*.box
```

`./olympus build rocky9 --provider vmware` runs the same steps for you.
For the detection node, use `-only='vmware-iso.elastomic'`. Without `-only`, Packer builds both boxes for every provider.

* **Ansible never runs on the build host.** Linux boxes bake with the `ansible-local` provisioner:
  Packer uploads `ansible/` into the VM and runs it from the venv that `bootstrap-ansible.sh`
  creates there, so any host OS (including Windows) can build. Lab hosts never need Ansible either.
* **VirtualBox guest additions:** if the guest kernel is newer than your VirtualBox's module source,
  the additions fail to build. The build warns and continues; deploys sync the repo with rsync, so
  shared folders are not needed.
* **arm64:** pass `-var arch=aarch64`. QEMU on macOS needs `-var qemu_accelerator=hvf` and
  `-var qemu_efi_aarch64=/opt/homebrew/share/qemu/edk2-aarch64-code.fd`.
* **ISOs and checksums:** Rocky verifies against the vendor's published `CHECKSUM` file and follows
  the `Rocky-9-latest` boot ISO.

### Windows 11

Microsoft doesn't publish a stable direct URL for the Windows 11 Enterprise Evaluation ISO.

1. Download it from the [Evaluation Center](https://www.microsoft.com/evalcenter/evaluate-windows-11-enterprise)
   into `packer/_iso/windows11-enterprise-eval-x86_64.iso`.
2. Build it, passing the ISO's checksum:
   `packer build -var-file=../common/olympus.pkrvars.hcl -var iso_checksum=sha256:<hash> -only='vmware-iso.windows11' .`
3. **Windows hosts:** the answer files are delivered on a CD image, so Packer needs `xorriso`, `mkisofs` or
   `oscdimg` on `PATH`. Packer 1.16 or newer is also required. `xorriso` can run inside WSL behind a small
   wrapper that converts `X:\` paths to `/mnt/x/`; the ADK's `oscdimg.exe` works directly.
4. On Apple Silicon there is no ARM64 evaluation ISO. Create an ARM64 Windows 11 ISO (for example
   with Microsoft's ARM64 media tools or UUP), then pass `-var arch=aarch64 -var iso_url=...`. The
   answer file switches to `arm64` automatically. VMware Tools on ARM64 is installed from the Fusion
   menu after the build.

The answer file creates the standard `vagrant`/`vagrant` box account and bypasses the TPM and
Secure Boot checks, because VirtualBox has no vTPM by default. VMware builds get a software vTPM
and Secure Boot. Set `-var windows_update=true` to apply updates during the build, which takes
longer.

## Building from WSL

[`wsl/build.sh`](wsl/build.sh) starts a build for the VirtualBox or VMware Workstation installed on
Windows. From the repository folder in PowerShell:

```powershell
wsl -d Ubuntu-24.04 -- bash packer/wsl/build.sh rocky9 --provider virtualbox
```

`--provider` is `virtualbox` (the default), `vmware` or `qemu`. The box is written to `packer/_output`, and
further arguments go to `packer build`. The repository has to be on a Windows drive (`/mnt/c/...`).

| Provider | Packer that runs | Also needs |
|---|---|---|
| `virtualbox` | the one in WSL (1.10 or newer) | `python3` in WSL, Python on the Windows `PATH` |
| `vmware` | the Windows `packer.exe` (`PATH` or `PACKER_EXE`) | Windows paths in any extra arguments |
| `qemu` | the one in WSL | `qemu-system-x86`, `qemu-utils` and a usable `/dev/kvm` (below) |

A `vmware` build is an ordinary Windows build, so the Windows notes above apply to it: `windows11`
needs Packer 1.16 or newer. The script supplies the CD tool itself (Packer calls WSL's `xorriso`
through [`wsl/win`](wsl/win)), so only `xorriso` has to be installed in WSL. For `virtualbox`, no firewall or
`.wslconfig` changes are needed:

* **`qemu`** builds `rocky9`, `elastomic` and `windows11` (x86_64 only, needs `ovmf`; installed on SATA and e1000e so no
  VirtIO disc is needed) as libvirt boxes, which only run on a Linux
  host with `vagrant-libvirt`. It needs KVM, which WSL2 provides only after `kvm_intel` is loaded, and
  `/dev/kvm` must be openable by your user. After each WSL restart, from PowerShell:
  `wsl -d Ubuntu-24.04 -u root -- sh -c 'modprobe kvm_intel && chmod 666 /dev/kvm'`
* [`wsl/bin/VBoxManage`](wsl/bin/VBoxManage) translates paths for `VBoxManage.exe`. Set
  `VBOXMANAGE_EXE` if VirtualBox isn't in `C:\Program Files`.
* [`wsl/relay.py`](wsl/relay.py) connects Packer to the VM's SSH or WinRM port, which WSL can't reach
  directly under its default (NAT) networking.

All three boxes (`rocky9`, `elastomic`, `windows11`) have been built from WSL for both `virtualbox` and `qemu`. The QEMU boxes also boot under libvirt in WSL (rocky9 and elastomic over SSH, windows11 over WinRM); `vmware` is untested. This is separate from the Linux runner below, which needs no wrapper.

## CI

`.github/workflows/lint.yml` runs `packer fmt -check` and `packer validate` for every box and
architecture on each PR.

## CI: building boxes

`.github/workflows/build-boxes.yml` builds rocky9, elastomic and windows11 for VirtualBox and VMware
on your own Linux machine whenever `packer/`, `ansible/` or the bootstrap script changes on `main`
(or when you start it by hand). That is six builds, one at a time; expect a few hours. The boxes
also work on Windows hosts.

The machine needs hardware virtualization (bare metal, or a VM with nested virtualization), 16 GB of
RAM and about 150 GB of free disk.

### Quick start (Ubuntu 24.04)

Copy [`ci/bootstrap-runner.sh`](ci/bootstrap-runner.sh), the Windows 11 ISO and the VMware
Workstation `.bundle` (download it from Broadcom, it needs a login) to the machine, then run as your
normal user:

```sh
./bootstrap-runner.sh --win11-iso ~/Win11.iso --vmware-bundle ~/VMware-Workstation-*.bundle
```

It installs VirtualBox, VMware, QEMU and the other tools, stops KVM from blocking them (it still works for
QEMU guests), adds you to the `kvm` group (log out and in afterwards), registers the
runner (it asks for the token from **Settings > Actions > Runners > New self-hosted runner**) and
prints the two repository variables to set. Add `--dry-run` to see what it would do first. It is safe
to re-run. Reboot if it tells you to.

### By hand (other distributions)

1. Install Git, VirtualBox, VMware Workstation and `xorriso` (needed for Windows 11). Packer is
   installed by the workflow. Put your user in the `vboxusers` group.
2. Stop KVM from holding the CPU's virtualization extensions, or VirtualBox and VMware VMs won't
   start: on kernel 6.12 and newer set `kvm.enable_virt_at_load=0` and reboot.
3. Register a Linux self-hosted runner with the label `olympus-builder`. Run it as a regular user,
   the same one that owns the VirtualBox and VMware setup (`sudo ./svc.sh install <user>`).
4. Copy the Windows 11 ISO to the machine. Under **Settings > Secrets and variables > Actions >
   Variables**, set `OLYMPUS_WIN11_ISO` (its full path) and `OLYMPUS_WIN11_ISO_SHA256`. Optionally
   set `OLYMPUS_BOX_DIR`; boxes otherwise land in `~/olympus-boxes`.

If a run is killed, remove the leftover `olympus-*` VM from VirtualBox or VMware before the next one.

**Security:** a self-hosted runner executes the workflow's code on your machine. This workflow has no
`pull_request` trigger on purpose. If the repository is public, also require approval for all
outside contributors (**Settings > Actions > General**), and don't add `olympus-builder` to any
workflow that pull requests can trigger.
