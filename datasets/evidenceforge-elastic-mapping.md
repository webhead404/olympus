# EvidenceForge sources vs. Elastic Agent integrations

How each EvidenceForge (EF) output would look if an Elastic Agent had collected
it. Built from the field definitions, agent stream configs and pipeline test
fixtures in `elastic/integrations` (main at 172996cb; package versions below)
compared with the branch-office bundle in `~/ef-out`. Read from the fixtures
only: no EF record has been run through the real ingest pipelines yet.

The eCAR to Elastic Defend converter already covers EF's EDR source. This
covers the rest.

## The rule that decides the work

An Elastic Agent integration is two halves: the Agent input emits a raw
document, and an Elasticsearch ingest pipeline turns it into ECS. To look like
Agent data, EF output has to be shaped like what the *input* emits, then run
through the *integration's own pipeline*. That gives real ECS with no
hand-written field mapping.

| Input type | What the pipeline expects | EF gap |
|---|---|---|
| `logfile` / `filestream` (text lines) | one raw line in `message` | none for most sources; add `log.file.path`, `host.*`, `agent.*`, `data_stream.*` |
| Zeek (`filestream`, JSON) | the Zeek JSON line (as `message`) | none, EF's JSON keys match the integration's fixtures |
| `winlog` (Windows event log) | JSON with `winlog.*` plus `event.original` XML | EF writes raw XML; it must be parsed into `winlog.event_data` etc. |

## Per source

| EF source | Integration (data stream) | Pipeline input | Work needed |
|---|---|---|---|
| Sysmon XML (`windows_event_sysmon.xml`) | `windows` 3.14.0 `sysmon_operational` | `winlog` JSON | XML to `winlog` doc, keep XML as `event.original` |
| Windows Security XML | `system` 3.7.0 `security` | `winlog` JSON | same XML to `winlog` conversion |
| Zeek: conn, dns, http, ssl, x509, files, pe, ocsp, dhcp, smtp, ntp | `zeek` 5.0.2 `connection`, `dns`, `http`, `ssl`, `x509`, `files`, `pe`, `ocsp`, `dhcp`, `smtp`, `ntp` | Zeek JSON line | none beyond metadata; sample `conn.json`, `dns.json` and `x509.json` lines match the fixtures' keys |
| Cisco ASA (`cisco_asa.log`) | `cisco_asa` 2.48.3 `log` | syslog line | set a timezone; EF's line has no year and sits behind a `<166>` priority |
| Snort (`snort_alert.log`) | `snort` 1.21.3 `log` | fast-alert line | EF lines match the "fast" fixture format, but have no year: set a timezone/year |
| Linux syslog + UFW (`syslog.log`) | `iptables` 1.23.2 `log` for `[UFW BLOCK]` lines; `system` `syslog` for the rest | RFC 5424 syslog line | `iptables` fixtures show RFC 3164 and a custom prefix, none with `UFW`. Unverified that it parses EF's RFC 5424 `UFW BLOCK` lines; test first |
| Web access (`web_access.log`, combined format) | `nginx` 3.2.3 `access` (or `apache` `access`) | access line | pick one; format already matches the fixtures |
| Proxy access (`proxy_access.log`) | `squid` 1.6.1 `log` | access line | EF's format is combined-style with `key=value` extras, not Squid native. Likely needs a custom pipeline, or EF emitting Squid native format |
| bash history | no integration | n/a | none exists. Options: map to Defend `process` events (Linux) or load as a plain custom log |
| eCAR | Elastic Defend | n/a | done (`olympus dataset defend`) |

## What the ECS output looks like (from fixtures)

- **Sysmon.** Event 22 becomes `event.category: network`, `dns.question.*`,
  `dns.answers`, `process.entity_id` (the ProcessGuid), `process.executable`,
  `process.name`, `user.id`, `related.*`, and the whole `winlog.*` block.
  Other events carry `process.*`, `file.*`, `registry.*`, `network.*` and
  `sysmon.*`. Hashes are split into `file.hash.*`.
- **Windows Security.** `event.code`, `event.action`, `event.outcome`,
  `user.*`, `source.ip` (logon events), `winlog.logon.*`, `winlog.event_data.*`.
  Event 5156 (the Windows Filtering Platform allow event EF emits) has network
  fields.
- **Zeek.** `source.*`/`destination.*`, `network.community_id`,
  `network.transport`, `network.direction`, `event.duration` (in ns),
  `zeek.<dataset>.*`, `zeek.session_id` (the uid), `tags`
  (`local_orig`, `local_resp`). conn also gets `network.bytes` and packets.
- **ASA.** `event.code` (e.g. 302013), `event.action` (`flow-creation`),
  `cisco.asa.*`, `observer.*` (vendor Cisco, product asa), interfaces in
  `observer.ingress/egress.interface.name`, `network.community_id`.
- **Snort.** `event.kind: alert`, `rule.id`, `rule.description`,
  `rule.category`, `snort.gid`, `network.community_id`, `observer.*`.
- **nginx/Apache.** `http.request.*`, `http.response.*`, `url.*`,
  `user_agent.*`, `source.geo.*` (the GeoIP processors need the databases).

## Things the pipelines do that EF data must survive

- **Time.** ASA, Snort and syslog lines carry no year or zone. The Agent
  stream config's timezone setting drives the pipeline; EF's 2024-05-14 dates
  need the year supplied.
- **Dates.** EF's scenario is dated May 2024. Defend data is rebased to "now"
  by the converter; the other sources need the same rebase, applied
  consistently across all of them, or sources won't line up in Kibana.
- **Cross-source keys.** The Defend converter keys events by
  `host.id` / `process.entity_id`. Sysmon's `process.entity_id` is the Sysmon
  ProcessGuid. They will not match unless eCAR and Sysmon share a process
  identity in EF (not checked).
- **`event.original`.** Pipelines expect it for `preserve_original_event`;
  EF's text lines supply it as `message`.

## Proposed approach (not started)

1. Add an Elastic target next to EF's `default` / `sof-elk` / `splunk` ones as
   an Olympus-side adapter (`olympus dataset ingest`), not a fork. Per source:
   read the EF file, wrap each record the way the Agent input would, bulk it
   into `logs-<dataset>-<namespace>`.
2. Install the integration packages in the lab's Fleet/Kibana so their index
   templates and ingest pipelines exist, then let the default pipeline run on
   ingest. Same `evidenceforge` namespace and purge-by-data-stream as the
   Defend mirror.
3. Validate with `_ingest/pipeline/_simulate` on a sample from each source
   before any bulk load, and compare against the integration's fixtures.
4. Order: Zeek (no conversion), ASA, Snort, web, Sysmon, Windows Security
   (needs XML parsing), then syslog/UFW and proxy (need decisions).

## Open questions

- Do the pipelines accept EF's records as-is? Only fixture comparison so far.
- Is the lab's Kibana/Fleet set up to install integration packages, or does
  Olympus load the pipelines itself from the package files?
- UFW and proxy: custom pipeline or change EF's output?
- bash history: process events or custom log?
