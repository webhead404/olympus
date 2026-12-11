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
