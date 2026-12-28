# Deploying to Ludus

[Ludus](https://docs.ludus.cloud) is a Proxmox-based cyber range platform. It builds bare templates
from ISOs (it deliberately keeps them uncustomized), then configures VMs with Ansible roles from a
range config. So this path doesn't use Olympus's Packer boxes or Vagrant. `olympus ludus` turns the
Olympus config into a Ludus range config and packages the Olympus-specific pieces as Ludus roles.

**Status: deployed once to a live Ludus 1.11.6 server** (a separate admin-created user, `caldera-adversary`
scenario, Elastic 9.4.2): the Ansible run finished on all five VMs (router, `elastomic`, `redops`, `windows11`,
`rocky9`) with no failed tasks, including `olympus_windows` and the `olympus_linux` role. Not yet checked, because the
range network was not reachable from the machine running the deploy: that the Elastic Agents enrolled in Fleet, that
Caldera answers, and that a scenario run works end to end.

What the live run changed, so you do not rediscover it:

- Ludus's default router (Debian 11) has dead apt repos, so the export sets a Debian 12 router.
- The Elastic stack needs 8 GB and 4 CPUs on Ludus (export sets these minimums), and Elastic 9.5.7 made Kibana drop
  connections while the role created Fleet agent policies. Ludus defaults to 9.4.2 (`--elastic-version` overrides).
- Ansible Galaxy can be down. Roles then install from a clone with `ludus ansible role add -d <dir>`, named
  `namespace.role` after the directory.
- The `ludus` client exits 0 when the server refuses, so `olympus ludus deploy` stops on `[ERROR]` output itself.
- Creating a second range means creating a second Ludus user (`ludus user add`, through the admin endpoint on
  127.0.0.1:8081 over an SSH tunnel). `olympus ludus deploy --user <ID>` acts on that user's range.

## What maps to what

| Olympus | On Ludus |
|---|---|
| `elastomic` VM (Elasticsearch, Kibana, Fleet) | Debian 12 template with `badsectorlabs.ludus_elastic_container`, using the generated Elastic password and `versions.elastic` |
| Elastic Agent on victims | `badsectorlabs.ludus_elastic_agent`, with `depends_on` the server. It also installs Sysmon on Windows. |
| `lab_network`, `sysmon`, `elastic_agent_enroll` modules; `common`, `elastic_agent` roles | Not used. Ludus provides addressing (`10.<range>.<vlan>.<octet>`), DNS and the agent roles. |
| `windows_hardening`, `windows_audit_policy`, `atomic_red_team` modules (and `caldera_agent`, below) | Packaged into the `olympus_windows` role |
| `victim_services`, `atomic_red_team` roles | Packaged into the `olympus_linux` role (`vendor/`) |
| `redops` VM (`caldera` role) | Debian 12 template with `frack113.ludus_caldera_server`, `versions.caldera` as the branch and the generated Caldera password for the admin, red and blue users |
| `caldera_agent` module (with `vars.caldera_agent: true`) | Packaged into `olympus_windows`: Sandcat runs as a SYSTEM scheduled task at startup, pointed at `http://10.<range>.10.<redops octet>:8888`. Linux victims get no agent. |
| Router | Debian 12 template (`router:` block); Ludus's default Debian 11 router fails on this server because its apt repos moved. Override with `--template router=<name>`. |
| VM IPs | Last octet kept (10, 11, 12, ...) on VLAN 10 |
| Memory and CPUs | `ram_gb` (rounded up) and `cpus` |

Caldera needs `redops` enabled (it is off by default) and `vars.caldera_agent: true` for agents. The Ludus
Caldera server role takes only user passwords, so the Olympus red/blue API keys and encryption key are not applied.
The community `frack113.ludus_caldera_agent` role is not used: it starts Sandcat only from an HKLM Run key at logon,
which never fires on a Ludus VM nobody logs on to (live test: no agent ever connected).

`deploy` also runs `ludus ansible role add` for each Galaxy role the range uses.

Left out for now, with a note printed on export: `beats`, and anything else without a Ludus equivalent.

## Use

You need the [`ludus` CLI](https://docs.ludus.cloud/docs/quick-start/install-client) configured for
your server (`ludus version` should reach it).

```sh
./olympus ludus export --scenario baseline     # deploy/.state/ludus/range.yml
./olympus ludus package                        # deploy/.state/ludus/roles/
./olympus ludus deploy --dry-run               # prints the ludus commands
./olympus ludus deploy                         # adds the roles, sets the config, deploys
```

`deploy` runs: `ludus ansible role add -d <roles>/olympus_linux --force`, the same for
`olympus_windows`, `ludus range config set -f range.yml` and `ludus range deploy`. Add
`--tags user-defined-roles` to re-run only the roles. Watch with `ludus range logs -f`.

Each command first runs `vagrant status` so that `deploy/.state/resolved.json` reflects your
`config.local.yml` and the chosen scenario.

`range.yml` contains the generated Elastic, Samba decoy and Caldera passwords. It lives under
`deploy/.state/`, which Git ignores. Don't copy it into the repository.

### Templates

Defaults are `debian-12-x64-server-template` (Elastic server and Linux victim) and
`win11-22h2-x64-enterprise-template`; both are Ludus built-ins. Override per VM or per kind:

```sh
./olympus ludus export --template rocky9=rocky-9-x64-server-template --template windows=win2022-server-x64-template
```

The Linux victim is named `rocky9` but uses Debian, because `ludus_elastic_agent` supports only
Windows, Debian and Ubuntu. A Rocky template name is a guess; check `ludus templates list`.

## Open items for whoever tests this

1. `ludus templates list` shows the templates, and they're built (`ludus templates build`).
2. `ludus ansible role add` accepts `-d <dir> --force`, and the role names resolve as
   `olympus_linux` and `olympus_windows` (the range config refers to them by that name).
3. `badsectorlabs.ludus_elastic_container` installs `ludus_elastic_stack_version` 9.5.7. Its default is 9.4.2, and
   the agent role needs the same version.
4. The Olympus roles declare `min_ansible_version: 2.18` in their own metadata, which Ludus's Ansible may be older than.
   The vendored copies run on Ansible 2.14+ in a syntax check, but that is untested on a server.
5. Windows: `olympus_windows` copies the `.ps1` modules and runs them with `win_shell`. Check
   `windows_hardening` with Ludus's own firewall rules and the `10.<range>.0.0/16` CIDR the role derives.
6. Checked live over WireGuard: Fleet shows the three victims and the Fleet server online, and Caldera (via
   `frack113.ludus_caldera_server`, 5.3.0) shows the Windows VM's Sandcat agent (elevated, group `red`). Not tried yet:
   whether Olympus's attack runner works against a Ludus-built Caldera. Not built yet: the dataset runner against a Ludus range, and a Rocky 9 victim with an
   agent (needs EL support in the agent role, or Olympus's own `elastic_agent` role against the Ludus Elastic server).
