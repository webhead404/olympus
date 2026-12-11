# Legacy (Olympus v1 / Thremulation Station 0.9.x)

This is the pre-v2 tree, kept for reference only: JSON Packer templates, `vagrant/Vagrantfile`,
the `stationctl` TUI, and the Elastic 7.x provisioning scripts. It isn't maintained, and the CI
workflows here (`build-olympus.yml`, `deploy-on-gh.yml`) are no longer wired up.

| v1 | v2 replacement |
|----|----------------|
| `packer/*/*.json` | `packer/*/*.pkr.hcl` (HCL2, multi-provider, x86_64 and aarch64) |
| `packer/vbox-elastic` (Elastic 7.16 hand-provisioned) | `detect/` (containerized Elastic 9.x) inside the `elastomic` box |
| `packer/vbox-windows10` | `packer/windows11` and `windows/modules/` |
| `packer/vbox-debian11`, CentOS | `packer/rocky9`, `packer/ubuntu` and `ansible/roles/` |
| `vagrant/Vagrantfile` (hardcoded IPs and versions) | `deploy/Vagrantfile` and `deploy/config.yml` |
| `vagrant/scripts/install-ea*.{ps1,sh}` (7.x Fleet API, `--insecure`, superuser creds on victims) | `windows/modules/elastic_agent_enroll.ps1` and `ansible/roles/elastic_agent` (9.x, verified TLS, token-only) |
| `vagrant/scripts/setup-elastic.sh`, `install-fleet-server.sh` | `detect/elastic-container` and `ansible/roles/elastomic_stack` |
| Prelude Operator / Pneuma (discontinued) | MITRE Caldera 5.x (`ansible/roles/caldera`) and Atomic Red Team |
| `vagrant/stationctl` | `./olympus` (`cli/`) |

Some v1 files contain committed demo credentials and keys, such as `kibana.yml` and
`executive-credentials.secret`. v2 generates every secret per deploy. Delete this directory once
nothing references it.
