# Vendored from peasead/elastic-container

- Upstream: https://github.com/peasead/elastic-container
- Commit:   `55c2b71f3fe7d4dc8da809256be59ae857712252` (2026-04-09)
- License:  Apache-2.0 (`LICENSE.md`, unchanged)

## Local modifications

| File | Change | Why |
|------|--------|-----|
| `docker-compose.yml` | Adds `${LAB_IP}` / `${LAB_HOSTNAME}` to every certificate's SANs | Victim agents reach ES/Fleet on the lab IP, not `localhost`; lets them verify TLS with the CA instead of `--insecure`. |
| `docker-compose.yml` | More health check retries | Upstream allows 2 minutes for the certificates and 20 for each service; slow hosts need longer. |
| `elastic-container.sh` | `get_host_ip` prefers `LAB_IP` from `.env` | In a Vagrant VM the first NIC is NAT (`10.0.2.15`); Fleet host URLs must use the lab NIC. |
| `elastic-container.sh` | `render_kibana_config` builds `kibana.yml` from `kibana.yml.tmpl` | Upstream commits a fixed `encryptionKey`; ours is generated per deploy. |
| `elastic-container.sh` | New `up` action: starts the containers and returns | `start` gives Kibana a fixed 10 minutes and hides why it failed; the `elastomic_stack` role now waits, configures Kibana and reports. |
| `kibana.yml` → `kibana.yml.tmpl` | Placeholder key, telemetry opt-out, longer `server.socketTimeout` | Same as above. |

To pull a newer upstream: diff upstream against the commit above, re-apply the table, bump the commit here.
