# Windows modules

The Windows victim is provisioned with native PowerShell. Ansible isn't involved, so the host never
needs WinRM tooling. Each module is a standalone, idempotent script in `modules/`. Vagrant's `shell`
provisioner runs it, in the order listed under the VM's `modules:` in `deploy/config.yml`, after
filtering by any scenario.

| Module | What it does | Inputs (env) |
|--------|--------------|--------------|
| `lab_network` | Sets the lab IP on the host-only adapter when the provider couldn't (vagrant-vmware-desktop doesn't configure secondary adapters on Windows). No-op on VirtualBox | `OLYMPUS_VM_IP`, `OLYMPUS_LAB_CIDR` |
| `windows_hardening` | Lab posture: enables RDP, trusts the lab network, sets the profile to Private, and sets Defender to `enabled`, `exclusions` or `disabled` | `OLYMPUS_DEFENDER_MODE`, `OLYMPUS_LAB_CIDR` |
| `windows_audit_policy` | Advanced audit policy by GUID, 4688 command lines, PowerShell script block and module logging, larger logs | none |
| `sysmon` | Installs Sysmon (native ARM64 binary on ARM) or refreshes its config | `OLYMPUS_SYSMON_URL`, `OLYMPUS_SYSMON_CONFIG_URL` |
| `elastic_agent_enroll` | Enrolls in the elastomic Fleet over verified TLS, using the share's CA and token | `OLYMPUS_ELASTOMIC_IP`, `OLYMPUS_SHARE_PORT`, `OLYMPUS_ELASTIC_ARTIFACTS` |
| `atomic_red_team` | Installs Invoke-AtomicRedTeam and the atomics from redcanaryco | `OLYMPUS_INVOKE_ART_BRANCH`, `OLYMPUS_ATOMICS_BRANCH` |
| `caldera_agent` | Runs Sandcat as a SYSTEM scheduled task. Added automatically when `vars.caldera_agent` is true and redops is enabled | `OLYMPUS_CALDERA_URL` |

Every input comes from `deploy/config.yml` (see `windows_env` in the Vagrantfile). To add a module:

1. Write `modules/<name>.ps1`. Make it idempotent, read its settings from `$env:OLYMPUS_*`, and
   `throw` on failure.
2. Add `<name>` to `WINDOWS_MODULES` in `deploy/lib/olympus_config.rb`.
3. List it under a Windows VM's `modules:`. To pass new settings, add them to `windows_env`.

To re-run one module: `./olympus provision windows11 --tags sysmon`.
