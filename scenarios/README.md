# Scenarios — "cover a new use case" = add a file

A scenario is a declarative bundle layered over `deploy/config.yml`. Deploy one with

```sh
olympus up --scenario ransomware-sim          # or: OLYMPUS_SCENARIO=ransomware-sim vagrant up
```

Adding a use case never touches Packer, Vagrant or role code.

| Key | Effect |
|-----|--------|
| `name`, `description` | Shown by `olympus scenario list`. `name` should match the file name. |
| `hosts` | Which VMs from `config.yml` are brought up; all others are disabled. |
| `roles_enabled` | Allow-list applied to every VM's `roles` (Linux) / `modules` (Windows). Omit to keep them all. |
| `roles_disabled` | Deny-list, applied after `roles_enabled`. |
| `versions` | Overrides `config.yml` `versions` (e.g. pin a different Elastic release). |
| `vars` | Overrides `config.yml` `vars` (e.g. `defender_mode`, `caldera_agent`, `detection_rule_files`). |
| `vms` | Per-VM overrides (memory, cpus, box…). |
| `detect` | Overrides `config.yml` `detect` (container memory, prebuilt rule sets, integrations). |
| `atomic_techniques` | ATT&CK IDs the dataset runner executes with `Invoke-AtomicTest`. |
| `caldera_adversary` | Caldera adversary id the dataset runner launches (needs `redops` + `caldera_agent: true`). |

Resolution order: `config.yml` → `config.local.yml` → scenario. The Vagrantfile writes the result to
`deploy/.state/resolved.json`; `olympus scenario show <name>` prints it and
`olympus scenario render <name>` turns it into an Ansible inventory under
`ansible/inventories/generated/` for driving a running lab from a Linux controller.

Scenario-specific detection rules: export them from Kibana as NDJSON into `detect/rules/` and list
them under `vars.detection_rule_files`; files directly in `detect/rules/` load in every scenario.
