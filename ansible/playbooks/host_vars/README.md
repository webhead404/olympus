Optional per-VM overrides. Ansible auto-loads `host_vars/<vm name>.yml` (e.g. `rocky9.yml`) next to the
playbooks; it beats `group_vars/all.yml` and loses to the extra vars Vagrant passes. Prefer `deploy/config.yml` / scenarios for anything a
user should tune; use host_vars for role internals (e.g. `victim_services_enabled: [nginx]`).
