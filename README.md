# Thremulation Station — Olympus

<p align="center"><img src="img/ts-logo.png" width="40%" alt="Thremulation Station logo"></p>

<h3 align="center">Threat emulation and detection for your laptop — on Windows, macOS (Intel and Apple Silicon) and Linux</h3>

Olympus is a small, self-contained cyber range: emulate adversary behavior on victim VMs and watch
the **Elastic Security 9.x** stack detect it. It is built as a modular, variable-driven framework, so
adding software, defining a new use case, or generating a labeled telemetry dataset is a config change
rather than a multi-file edit.

> Olympus v2 is a ground-up rebuild. The 2020-era tree (CentOS 7, Elastic 7.x, Windows 10 RTM,
> VirtualBox-only, `stationctl`) is preserved under [`legacy/`](legacy/) for reference.

## What you get

| VM | Default | Role |
|----|---------|------|
| **elastomic** | Rocky Linux 9, 6 GB | Detection node: Elasticsearch, Kibana, Fleet Server and the Detection Engine as containers ([elastic-container](https://github.com/peasead/elastic-container), vendored in `detect/`), running *inside* this VM |
| **windows11** | Windows 11 Enterprise eval, 4 GB | Victim: Sysmon, advanced audit policy, Elastic Agent + Elastic Defend, Atomic Red Team |
| **rocky9** | Rocky Linux 9, 1.5 GB | Victim: nginx, Samba with decoy loot, Cockpit, Elastic Agent, Atomic Red Team |
| redops | off | Optional MITRE Caldera 5.x server (Sandcat agents on the victims) |

All of them sit on a private lab network (`192.168.56.0/24` by default). Victims enroll in Fleet
without ever holding Elastic credentials: elastomic publishes only the lab CA and an enrollment
token, and TLS is verified end to end.

## Requirements

Build and run steps per host and hypervisor, with test status, are in [docs/platforms.md](docs/platforms.md). To deploy to a Ludus server instead, see [docs/ludus.md](docs/ludus.md).

**To deploy, a host needs only [Vagrant](https://developer.hashicorp.com/vagrant/install) and a hypervisor.**
It doesn't need Ansible, WSL or Docker: Linux guests run Ansible themselves and Windows is provisioned
with native PowerShell. (Building boxes is separate: on Windows, `packer/wsl/build.sh` can drive
VirtualBox, VMware or QEMU from WSL2, see [packer/README.md](packer/README.md#building-from-wsl).)

| Host | Recommended provider | Alternatives |
|------|----------------------|--------------|
| Windows | VMware Workstation Pro (free for personal use) + `vagrant-vmware-desktop` | VirtualBox |
| macOS, Apple Silicon | VMware Fusion (free for personal use) + `vagrant-vmware-desktop`, with native arm64 guests | Parallels (paid), QEMU (`vagrant-qemu`) |
| macOS, Intel | VMware Fusion | VirtualBox |
| Linux | VMware Workstation, or libvirt/KVM (`vagrant-libvirt`) | VirtualBox |

The whole range needs about 12 GB of free RAM. The `linux-only` scenario runs in about 6 GB.
Run `./olympus prereqs` (`.\olympus.ps1 prereqs` on Windows) to check your host and get the install
commands for anything missing.

## Quick start

```sh
git clone https://github.com/webhead404/olympus && cd olympus
./olympus prereqs

# Option A: build the boxes yourself (Packer is the source of truth; see packer/README.md)
./olympus build elastomic rocky9 windows11

# Option B: try it without building any Linux boxes. Copy the example local config and point it at
#           public boxes; the roles install whatever a stock box is missing.
cp deploy/config.local.yml.example deploy/config.local.yml   # then uncomment the bento/* lines

./olympus up                      # or: cd deploy && vagrant up
./olympus creds                   # Kibana URL + generated elastic password
```

Open `https://192.168.56.10:5601`. Then run an attack and see it detected:

```sh
./olympus dataset run --technique T1059.001 --host windows11
```

The command runs the Atomic test on the victim and writes the telemetry Elastic captured to
`datasets/out/`.

## How it fits together

```
deploy/config.yml  ─┬─►  deploy/Vagrantfile (provider-abstracted: VMware-first)
 (+ config.local)   │        ├─ Linux guests  ─► ansible_local ─► ansible/roles/*
 (+ scenarios/*.yml)│        └─ Windows guest ─► windows/modules/*.ps1
                    └─►  .state/resolved.json ─► ./olympus (scenarios, datasets, inventories)
packer/  (HCL2)  ─► golden boxes: elastomic, rocky9, windows11 × {vmware, virtualbox, qemu} × {x86_64, aarch64}
detect/          ─► Elastic 9.x compose stack, brought up inside elastomic at deploy time
```

* **Detect** (`detect/`): vendored [peasead/elastic-container](https://github.com/peasead/elastic-container)
  with lab-network patches ([OLYMPUS-CHANGES.md](detect/elastic-container/OLYMPUS-CHANGES.md)).
  To upgrade Elastic, change `versions.elastic` in one place.
* **Build** (`packer/`): HCL2 templates. Packer bakes the slow, stable layer, and deploy time
  handles the fast, variable layer plus enrollment. Secrets and tokens are never baked into a box.
* **Deploy** (`deploy/`): a thin Vagrantfile, with providers in `deploy/providers/*.rb`. Every IP,
  version, size and toggle comes from [`deploy/config.yml`](deploy/config.yml).
* **Operate**: [scenarios](scenarios/README.md), [datasets](datasets/README.md), and the `olympus` CLI.

## Everyday commands

Run `./olympus` (`.\olympus.ps1` on Windows) with no command to open a menu. You can tick several
boxes to build or several VMs to provision, and it covers what `stationctl` did: suspend, resume,
reboot, snapshots, clearing alerts or data, and deleting the lab. Before anything runs, it shows
the exact command and what that command does. `./olympus -h` and `./olympus <command> -h` give the
same explanations.

```sh
./olympus build elastomic rocky9 --provider virtualbox   # one or more boxes
./olympus reboot rocky9 --provision         # restart, copy the repo in again, provision
./olympus snapshot save                     # and later: ./olympus snapshot restore
./olympus up --scenario ransomware-sim      # bring up only what a scenario needs
./olympus provision rocky9 --tags atomic_red_team
./olympus scenario list | show <name> | render <name>
./olympus detect health|status|stop|restart|clear|clear-alerts   # the Elastic stack on elastomic
./olympus dataset run --scenario baseline
./olympus destroy -f
```

The CLI needs only Python 3.9 or later, with no packages to install. Every command is also plain
Vagrant: `cd deploy && OLYMPUS_SCENARIO=linux-only vagrant up`.

## Secrets

On the first `vagrant` run, Olympus generates the Elastic, Kibana, Caldera and decoy passwords into
`deploy/.state/secrets.json`, which is gitignored and has mode 0600. Each guest receives only the
secrets its roles need, and nothing sensitive is committed. Standalone Ansible runs use
ansible-vault (see `ansible/playbooks/group_vars/vault.yml.example`). Victims use the public
`vagrant`/`vagrant` box account. That is a Vagrant convention for boxes on a host-only network, not
a secret.

## Extending

* **Add a tool**: add a role (Linux) or a module (Windows), then list it on a VM in
  `config.yml`. See [CONTRIBUTING.md](CONTRIBUTING.md#extending-olympus).
* **Add a use case**: add a file to `scenarios/`.
* **Add detections**: drop NDJSON rule exports into `detect/rules/`.

## Disclaimer

Olympus runs real attack techniques. Keep it on a host-only network and don't treat it as a malware
sandbox. *If you break it, you bought it.*

## Credits

Elastic stack containers: [peasead/elastic-container](https://github.com/peasead/elastic-container) (Apache-2.0).
Emulation: [Atomic Red Team](https://github.com/redcanaryco/atomic-red-team) and [MITRE Caldera](https://github.com/mitre/caldera).
Dataset format: [OTRF Security-Datasets](https://github.com/OTRF/Security-Datasets).
Design references: GOAD, Ludus, DetectionLab.
