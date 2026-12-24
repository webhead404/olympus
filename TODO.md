# TODO

Open work on the `modernize/ground-up` branch. Nothing here is pushed yet.
Items are grouped by area; the first group is the suggested next step.

## Datasets: EvidenceForge integration

Goal: scenarios built as Atomic Red Team / Caldera simulations that produce
EvidenceForge-style labeled output, with the data loaded into Elasticsearch.
EvidenceForge is currently an outside install (`~/EvidenceForge` in WSL) with
Olympus-side adapters. Fork vs. dependency is undecided.

- [ ] **Ground-truth link (suggested next).** Tie `GROUND_TRUTH.json` and
      `GROUND_TRUTH_EVENTS.jsonl` to the mirrored Defend documents so datasets
      are labeled, not just generated. eCAR rows carry no direct reference to
      ground-truth occurrences, so this needs a join key.
- [ ] **Scenario compiler.** Turn Olympus scenarios into EvidenceForge
      storylines driven by Atomic Red Team / Caldera. Largest item. First read
      EvidenceForge's scenario reference.
- [ ] **Other log sources into Elasticsearch.** eCAR (Defend) and, through
      `olympus dataset forge`, Zeek, ASA and Snort are loaded. Sysmon, Windows
      Security (needs XML to `winlog` conversion), web, syslog/UFW and proxy are
      not. Plan: use Elastic's own integration pipelines. Source-by-source
      mapping and approach: `datasets/evidenceforge-elastic-mapping.md`.
- [ ] **Scenario authoring and packs.**
- [ ] **Fork or dependency decision** for EvidenceForge (it has no plugin
      interface; its architecture doc says it is not a public Python API).

## Datasets: Elastic Defend mirror (`olympus dataset defend`)

- [ ] Linux hosts (1,558 rows skipped in the branch-office example).
- [ ] `api` stream: map `PROCESS OPEN` and `THREAD REMOTE_CREATE`.
- [ ] Map `FILE READ`.
- [ ] Missing fields: code signatures, hashes, PE metadata, token and session
      detail, GeoIP, DNS lookups, `process.working_directory`. Field coverage
      vs. real Defend is about 30-60% per stream.
- [ ] Check action and code mappings against Elastic's published schema.
- [ ] Open Kibana on the mirrored data and run Security rules against it.

## Datasets: live runner (`olympus dataset run`)

- [ ] Label events (they are unlabeled today).
- [ ] Fill `tactics` and `adversary_view`, which are empty.
- [ ] VMware support (VirtualBox only today).
- [ ] Flag failed runs.
- [ ] Tests for the capture and Caldera runner.
- [ ] Compress large bundles.
- [ ] Clean up incomplete run folders (`rocky9-20261212T003323Z`, `T003901Z`).

## Build and CI

- [ ] Run ShellCheck and PSScriptAnalyzer on the new scripts.
- [ ] Run the GitHub workflows (never run).
- [ ] Test `elastomic` and `windows11` builds through the WSL wrapper.
- [ ] Test ARM QEMU boxes.
- [ ] Test the full lab on libvirt (only box boot and SSH verified).
- [ ] Test the native Linux path: bootstrap script and runner on a real
      Linux machine.

## Housekeeping

- [ ] Push the branch and open a PR (needs explicit go-ahead).
- [ ] Investigate the `vboxsf` shared-folder mount failure on `elastomic`
      (the VM boots and Elasticsearch works, but Vagrant's mount fails).
- [ ] Delete scratch data: `~/olympus-wsl-test`, `~/qemu-test-boxes`,
      `~/ef-out` in WSL, and `D:\olympus-wsl-test`.
