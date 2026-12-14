# Packer — golden boxes

HCL2 templates, one directory per OS. Shared values are in `common/olympus.pkrvars.hcl`. Each
directory declares the variables it uses, and Packer only warns about shared values that a
directory doesn't use.

| Box (`olympus build <box>`) | Directory | Sources | Arch |
|-----------------------------|-----------|---------|------|
| `elastomic` | `rocky9/` with `-var flavor=elastomic` (Rocky is the default base; tested end to end) | vmware-iso, virtualbox-iso, qemu | x86_64, aarch64 |
| `rocky9` | `rocky9/` | vmware-iso, virtualbox-iso, qemu | x86_64, aarch64 |
| `windows11` | `windows11/` | vmware-iso, virtualbox-iso | x86_64, aarch64 (VMware Fusion) |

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

## CI

`.github/workflows/lint.yml` runs `packer fmt -check` and `packer validate` for every box and
architecture on each PR.

## CI: building boxes

`.github/workflows/build-boxes.yml` builds rocky9, elastomic and windows11 for VirtualBox and VMware
on your own Windows machine whenever `packer/`, `ansible/` or the bootstrap script changes on `main`
(or when you start it by hand). That is six builds, one at a time; expect a few hours.

Set up the runner once:

1. In the repository on GitHub: **Settings > Actions > Runners > New self-hosted runner**, choose
   Windows, follow the steps and add the label `olympus-builder`.
2. Run it **as your own user**. VirtualBox, VMware and Packer plugins are per user, and so is WSL if
   you use it for `xorriso`; a service running as `NETWORK SERVICE` sees none of them.
3. Install Git, VirtualBox and VMware Workstation, and put `oscdimg`, `xorriso` or `mkisofs` on
   `PATH` (needed for Windows 11). Packer is installed by the workflow. Allow local scripts with
   `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`.
4. Under **Settings > Secrets and variables > Actions > Variables**, set
   `OLYMPUS_WIN11_ISO` (full path to the Windows 11 ISO on the runner) and
   `OLYMPUS_WIN11_ISO_SHA256`. Optionally set `OLYMPUS_BOX_DIR`; boxes otherwise land in
   `%USERPROFILE%\olympus-boxes`.

Keep lab VMs shut down while a build runs. If a run is killed, remove the leftover
`olympus-*` VM from VirtualBox or VMware before the next one.

**Security:** a self-hosted runner executes the workflow's code on your machine. This workflow has no
`pull_request` trigger on purpose. If the repository is public, also require approval for all
outside contributors (**Settings > Actions > General**), and don't add `olympus-builder` to any
workflow that pull requests can trigger.
