# Changelog

## 2.0.0-dev — ground-up modernization (unreleased)

- New: modular, variable-driven layout: `detect/`, `packer/`, `deploy/`, `ansible/`, `windows/`,
  `scenarios/`, `datasets/`, `cli/`. The v1 tree moved to `legacy/`.
- New: containerized Elastic 9.x detection stack (vendored peasead/elastic-container) inside a lean
  `elastomic` Ubuntu VM, with idempotent Fleet reconciliation and verified TLS everywhere.
- New: `olympus ludus export|package|deploy` deploys the range to a Ludus server: a range config using the
  `badsectorlabs` Elastic roles plus `olympus_linux` and `olympus_windows` roles. Deployed once to a live Ludus 1.11.6 server with no failed tasks; see `docs/ludus.md`.
- New: `olympus prereqs --provider <p> --box <b>` checks Python, git, Vagrant, rsync, the provider and plugin, Packer version, the ISO tool, the Windows 11 ISO and free disk, and prints one install command.
- New: `olympus` with no command opens a menu (tick boxes to build and VMs to provision) that shows the exact command
  and what it does before running it. The menu and `-h` share one set of explanations.
- New: `olympus build` takes several boxes. New commands from `stationctl`: `boxes`, `suspend`, `resume`, `reboot`,
  `snapshot`, `nuke`, `detect health` and `detect clear-alerts`. `--provider` works on every VM command.
- Fixed: the rsync into Linux guests skips Packer caches and `deploy/.state`, which holds the lab's secrets.
- Changed: elastomic's single "first start" task is now separate steps with their own waits (`vars.elastic_start_timeout`,
  default 60 minutes). A failure prints memory, container state and logs, and
  provisioning again continues where it stopped, including the prebuilt rules, which used to be skipped.
- New: provider abstraction, VMware-first (Workstation/Fusion), with VirtualBox, libvirt, QEMU and
  Parallels as alternatives. Boxes are selected by architecture, so Apple Silicon runs native arm64
  guests.
- New: Packer HCL2 templates for Ubuntu LTS / elastomic, Rocky Linux 9 and Windows 11, covering
  vmware-iso, virtualbox-iso and qemu on x86_64 and aarch64.
- New: Ansible roles (`common`, `docker`, `elastomic_stack`, `elastic_agent`, `beats`,
  `atomic_red_team`, `caldera`, `caldera_agent`, `victim_services`) that run in the guest through
  `ansible_local`, so the host needs no Ansible.
- New: PowerShell modules for the Windows victim (`windows_hardening`, `windows_audit_policy`,
  `sysmon`, `elastic_agent_enroll`, `atomic_red_team`, `caldera_agent`).
- New: `olympus dataset forge` loads EvidenceForge Zeek, Cisco ASA, Snort, Sysmon, Windows Security, Apache, Squid, syslog and UFW
  data into Elasticsearch through the Elastic integrations' own ingest pipelines (prototype); Windows XML, proxy
  and syslog lines are first reshaped to what the Agent inputs would read.
- New: `olympus dataset compile` turns Atomic Red Team techniques and Caldera adversaries (read from checkouts of
  redcanaryco/atomic-red-team and mitre/stockpile) into the storyline of an EvidenceForge scenario, reusing a base
  scenario's environment and baseline, so EvidenceForge simulates and labels the attack.
- New: `olympus dataset truth` links EvidenceForge's ground truth to the loaded documents: an answer-key index per
  occurrence plus `labels.evidenceforge_*` on the matching logs (prototype).
- New: scenario framework (`scenarios/*.yml`) and headless dataset runner that exports in OTRF
  Security-Datasets style.
- New: `packer/wsl/build.sh` builds boxes from WSL2 on Windows with `--provider virtualbox|vmware|qemu`.
  VirtualBox and VMware drive the Windows install (a path translator and an SSH/WinRM relay for
  VirtualBox, the Windows Packer plus an `xorriso` shim for VMware); QEMU runs natively on WSL's KVM.
- New: a QEMU build of `windows11` (x86_64, UEFI via OVMF, SATA/e1000e) for libvirt; template validates, build not yet run.
- Update: the x86_64 QEMU box is built with BIOS rather than UEFI, because vagrant-libvirt cannot select
  UEFI firmware and a UEFI box hangs at "Booting from Hard Disk". aarch64 stays UEFI.
- Update: `packer/ci/bootstrap-runner.sh` installs QEMU and puts the user in the `kvm` group.
- New: stdlib-only `olympus` CLI, replacing `stationctl`.
- New: per-deploy generated secrets. Victims enroll with a token and never hold Elastic credentials.
- New: CI for yamllint, ansible-lint, packer fmt/validate, shellcheck, PSScriptAnalyzer, CLI tests
  and scenario resolution, plus box-build and dataset workflows.
- Update: Elastic 7.16 → 9.5, Windows 10 RTM → Windows 11, Debian 11 / CentOS 7 → Rocky 9 / Ubuntu
  24.04, Prelude Operator → Caldera 5.3 and Atomic Red Team.

## 0.9.3 -- 2021-10-11

- New: Virtualbox Guest Additions included in boxes
- New: Adds fourth "Red Ops" box
- Update: Elastic Stack on version `7.14`
- Update: Replace Caldera with [Prelude Operator](https://www.prelude.org/)
- Fix: Various fixes and enhancements



<!-- 
- New: 
- Update: 
- Fix: 
 -->
