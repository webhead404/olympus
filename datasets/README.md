# Datasets — labeled telemetry, headless

`olympus dataset run` executes emulation and captures what Elastic saw, with no clicking:

1. For each ATT&CK technique (from `--technique` or the scenario's `atomic_techniques`) it runs
   `Invoke-AtomicTest` on the victim over Vagrant (WinRM / SSH), recording start and end times.
   With `--caldera` it instead starts the scenario's `caldera_adversary` through Caldera's REST
   API and waits for the operation to finish.
2. It queries Elasticsearch (`logs-*`, the victim's `host.name`) for the window around each
   execution, using point-in-time + `search_after` so large windows page cleanly.
3. It writes an [OTRF Security-Datasets](https://github.com/OTRF/Security-Datasets)–style bundle:

```
datasets/out/<scenario>/<technique>/<UTC timestamp>/
  ├── events.json          # one ECS event per line (the format OTRF datasets ship)
  ├── metadata.yaml        # OTRF metadata: title, id, attack_mappings, simulation, datasets…
  └── execution.json       # what ran, where, when, exit status, query used
```

`datasets/out/` is gitignored; publish bundles you want to share deliberately.

```sh
olympus dataset run --scenario ransomware-sim                 # all of the scenario's techniques
olympus dataset run --technique T1059.001 --host windows11     # one technique, one host
olympus dataset run --scenario caldera-adversary --caldera
```

Run it from CI on a self-hosted runner with nested virtualization to regenerate reference datasets
(see `.github/workflows/datasets.yml`).

## Elastic Defend mirror (prototype)

[EvidenceForge](https://github.com/Cisco-Talos/EvidenceForge) generates synthetic logs from a scenario
without running anything. Its EDR source is eCAR; `olympus dataset defend` converts the Windows eCAR files
of a bundle into Elastic Defend documents (`endpoint.events.process`, `network`, `file`, `registry`,
`library`, `security`), written as bulk NDJSON, one file per data stream:

```sh
olympus dataset defend --ecar <bundle>/data --out datasets/out/defend --rebase-now \
  --compare 'datasets/out/baseline/*/*/events.json'
```

* `--rebase-now` shifts timestamps so the bundle starts now (EvidenceForge dates its scenarios).
* `--compare` diffs the field coverage against real Defend documents captured by `dataset run`.
  Coverage is about 30–60% of the common real fields per data stream. The gaps are what eCAR doesn't
  carry: code signatures, hashes, PE metadata, token and session detail, DLL sizes, GeoIP, and DNS lookups.
  Nothing is invented to fill them.
* Not mapped yet: Linux hosts, `PROCESS OPEN` and `THREAD REMOTE_CREATE` (Defend's `api` stream), file reads.

Add `--ingest` to load the documents into the lab's Elasticsearch. They go into their own data stream
namespace (`logs-endpoint.events.*-evidenceforge`), which gets Defend's mappings but stays apart from real
Defend data in `default`. Security rules and Kibana's `logs-*` views include it. `--purge` deletes those
data streams (it refuses the `default` namespace). The mirrored documents also carry
`labels.olympus_source`, but Defend's template doesn't index `labels`, so the namespace is the handle.
`olympus up --provider virtualbox elastomic` brings up the detection node if the lab is off.

## EvidenceForge sources through Elastic integrations (prototype)

`olympus dataset forge` loads the non-EDR EvidenceForge sources (Zeek, Cisco ASA, Snort, Sysmon, Windows
Security, Apache web access, the Squid proxy, Linux syslog and UFW) into the lab's
Elasticsearch through the real ingest pipelines of the matching Elastic integrations, so the documents
carry the same ECS fields an Elastic Agent would produce. Nothing is mapped by hand. See
[evidenceforge-elastic-mapping.md](evidenceforge-elastic-mapping.md) for the source-by-source analysis.

The pipelines are read from a checkout of `elastic/integrations` (Elastic License 2.0; not copied into
this repository) and need PyYAML (`pip install pyyaml`):

```powershell
git clone --depth 1 --filter=blob:none --sparse https://github.com/elastic/integrations ../integrations
git -C ../integrations sparse-checkout set packages/zeek packages/cisco_asa packages/snort packages/windows packages/system \
  packages/apache packages/squid packages/iptables
```

```powershell
./olympus up --provider virtualbox elastomic
# dry run: simulate a sample of every source through its pipeline, index nothing
./olympus dataset forge --bundle <evidenceforge output> --packages ../integrations/packages
# load everything, shifted so the bundle starts now
./olympus dataset forge --bundle <evidenceforge output> --packages ../integrations/packages --ingest --rebase-now
# remove it again (only this tool's data streams in the namespace)
./olympus dataset forge --purge --bundle <evidenceforge output> --packages ../integrations/packages
```

`--only zeek,asa,snort,sysmon,winsec,web,proxy,syslog` limits the sources; `--namespace` (default `evidenceforge`) names the data
streams, `logs-<package>.<dataset>-<namespace>`. Loading into `default` is refused.

What the adapter does: wraps each raw line the way an Agent log input would (`message`, `data_stream.*`,
`host.name` = the sensor, `log.file.path`), restores the year ASA and Snort lines leave out, drops the
empty strings EvidenceForge writes where Zeek omits a field, and runs the integration pipeline through a
small wrapper that shifts timestamps for `--rebase-now`. It reads the bundle's `COLLECTION_PROFILE.json`
for the start time.

The Windows files are EvidenceForge's raw event XML, so each event is converted to the `winlog` document
the Agent's Windows event log input emits (channel, provider, record id, `event_data`, audit keywords,
`event.original` as the XML) and the `windows` `sysmon_operational` and `system` `security` pipelines do the
rest. `--rebase-now` shifts the XML's timestamps (`SystemTime`, `UtcTime`, `CreationUtcTime`) before
conversion so `event.original`, `@timestamp` and the event data stay consistent.

Three sources needed a reshaping first, each to what the real service writes:

- **Web access** is Apache's combined format (`-` for a zero-byte body, which nginx never writes), so it goes
  to the `apache` integration unchanged.
- **Proxy** lines are combined-style with EvidenceForge's own `key=value` extras, so they are converted to
  Squid's native `access.log` format for the `squid` integration. That format has no user agent, referer or
  request size, so those extras are dropped; the client port and peer address are not in the source and are
  left unset.
- **Syslog** is RFC 5424, as it goes over the wire; Elastic Agent reads the files rsyslog writes, so the lines
  become RFC 3339 (`<time> <host> <app>[<pid>]: <message>`). The UFW kernel lines go to the `iptables`
  integration (as `/var/log/ufw.log` would hold them) and the rest to `system.syslog`. UFW's `BLOCK` action is
  not mapped to an ECS field by that pipeline.

Tested against the branch-office bundle: all 31,000 records (Zeek 9,431, ASA 6,767, Snort 56, Sysmon
4,525, Security 7,188, Apache 545, Squid 1,230, syslog 467, UFW 832) loaded with no pipeline errors. The 588 process creations match one-to-one across
Sysmon, Security 4688 and the Defend mirror by host, pid and executable, and the attacker IP shows up in
ASA, Zeek, Snort and the Defend mirror alike.
Limits: no index templates or mappings from the packages (the built-in `logs-*-*` template and ECS dynamic
mappings apply), no web / proxy / syslog yet, and Defend and forge use their
own rebase anchors (first eCAR event vs collection window start), so a load of each can differ by a few
seconds. Load both in the same session to keep them aligned.

## Ground truth: the answer key and labels (prototype)

EvidenceForge records, for every storyline occurrence, which records each source should contain and how to
find them in that source's own terms (Zeek `uid`, ASA `msg_id`, Sysmon `EventID`/`ProcessId`, eCAR
`object`/`action`, ...). `olympus dataset truth` turns those expectations into queries against what
`dataset defend` and `dataset forge` loaded, then writes two things:

- an **answer key**, the index `olympus-groundtruth-<namespace>`: one document per occurrence with the
  storyline, the activity ("Attacker obtains a shell on the web server..."), the outcome (completed, failed,
  prevented) and, per source, whether the expected record was found, missing, correctly absent, or not
  checked, plus the ids of the matching documents;
- **labels** on the matching log documents: `labels.evidenceforge_occurrence`, `_storyline` and `_outcome`.
  Anything unlabeled is background, since EvidenceForge only labels the storyline and red-herring
  occurrences. Elastic Defend's index template is `dynamic: false`, so the labels on the mirror documents
  stay in `_source` and cannot be searched; use the answer key to find them.

```powershell
# load both with the same session, so each records the time shift it applied
./olympus dataset defend --ecar <bundle>/data --rebase-now --ingest --purge
./olympus dataset forge --bundle <bundle> --packages ../integrations/packages --rebase-now --ingest --purge
./olympus dataset truth --bundle <bundle>
```

`--no-label` builds the answer key only; `--purge` deletes it. The loaders write the offset they applied
into the answer-key index (`meta-forge`, `meta-defend`) so the link step can find the same instants; load
again after a purge and rerun `truth`.

Statuses per expectation: `found`, `found_approx` (an identifier the mirror does not carry, such as a module
or session id, was dropped, so only host, pid and time matched; not labeled), `partial` (some requirements of
the expectation found, e.g. connection built but no teardown), `missing` (the source is loaded but the record
is not there), `absent_ok` (EvidenceForge expected the source not to see it, and it did not), `unexpected`,
`not_loaded` (the host has no data in that stream: Linux endpoints in the Defend mirror) and `not_checked`.

Branch-office bundle: all 182 occurrences link. Every expectation for Zeek, ASA, Snort, Sysmon, Windows
Security, Apache, Squid and syslog is found (the 109 ASA ones only once either orientation of the connection
is accepted), and all 53
"should be absent" expectations are absent. The 11 `missing` ones are real mirror gaps the check exposed:
eCAR flows of Linux hosts and flows of the `System` process, which the Windows-only mirror skips.


## Attacks as EvidenceForge storylines (prototype)

`olympus dataset compile` is the simulated counterpart of `olympus dataset run`: instead of executing an attack
on lab VMs, it reads the same definitions and writes them as the storyline of an EvidenceForge scenario, so
EvidenceForge generates the telemetry and its ground truth labels every step.

```powershell
# one-time: the attack definitions, read as data and never run (not vendored here)
git clone --depth 1 --filter=blob:none --sparse https://github.com/redcanaryco/atomic-red-team ; git -C atomic-red-team sparse-checkout set atomics
git clone --depth 1 https://github.com/mitre/stockpile

olympus dataset compile --base <EvidenceForge>/scenarios/branch-office-example/scenario.yaml `
  --host WS-NKAPOOR-01 --actor nina.kapoor --atomics atomic-red-team --stockpile stockpile `
  --technique T1082 --adversary de07f52d-9928-4071-9142-cb1d3bd851e8 --out out/scenario.yaml
```

`--scenario ransomware-sim` takes the techniques (or Caldera adversary) from an Olympus scenario file instead.
Then `eforge validate`/`eforge generate` the result and load it with `dataset forge`, `defend` and `truth` as usual.

- The base scenario's environment, personas and baseline are reused; its storyline is replaced (keep it first
  with `--keep-storyline`). The attack starts at `--start` (default `+2h`) with a console logon (Windows) or SSH
  session (Linux, `--source-ip`) as `--actor`, then one storyline step per test or ability, `--spacing` apart.
- Each step carries `process` events with the command lines the shell would run (`cmd.exe /c`, `powershell.exe
  -NoProfile -Command`, `sh -c`) and its ATT&CK id. EvidenceForge adds the process tree, Sysmon, Security and
  eCAR records, and the network traffic its model attaches to those processes.
- Atomic Red Team: the first test that runs on the host's OS is used (`--tests 1,3` picks numbers). Tests that
  need files from the atomics folder or have an argument without a default are skipped and reported.
- Caldera: abilities run in the adversary's order, preferring PowerShell on Windows. Facts Caldera learns while
  running (staged directory, found file, server) are fixed defaults here, built from the actor's profile;
  override with `--fact trait=value`. Facts from Caldera's `basic` source respect its allow/deny rules.
- Tested on the branch-office base: Ransack plus T1082 compiled to 16 steps on a Windows workstation, validated,
  generated, loaded into its own namespace (`--namespace atk`) and linked: 569 occurrences, the process steps
  found exactly in Sysmon and Security and approximately in the Defend mirror.
