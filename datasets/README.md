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
