# TODO

Open work on the `modernize/ground-up` branch. Nothing here is pushed yet.
Items are grouped by area; the first group is the suggested next step.

## Datasets: EvidenceForge integration

Goal: scenarios built as Atomic Red Team / Caldera simulations that produce
EvidenceForge-style labeled output, with the data loaded into Elasticsearch.
EvidenceForge is currently an outside install (`~/EvidenceForge` in WSL) with
Olympus-side adapters. Fork vs. dependency is undecided.

- [x] **Ground-truth link** (`olympus dataset truth`): answer-key index and
      labels for Zeek, ASA, Snort, Sysmon, Windows Security and the Defend
      mirror. Remaining: carry module, file and session ids through the Defend mirror so
      the 25 `found_approx` expectations become exact; fix the 11 `missing`
      (Linux eCAR flows, `System` process flows); make `labels.*` searchable on
      Defend documents; use `ground_truth_events` to score detection rules
      (did a rule fire on each labeled event).
- [x] **Scenario compiler** (`olympus dataset compile`): first version turns
      Atomic Red Team tests and Caldera adversaries into the storyline of an
      EvidenceForge scenario. Remaining: only `process` events are emitted, so no
      network, file, registry or credential events of their own (a Ransack
      exfil step produces a process but not the upload's flow); one host and one
      actor per scenario; Caldera facts are fixed defaults, not learned from
      earlier steps; skipped tests (needing atomics files, unresolved arguments)
      are only reported; Atomic's `elevation_required`/cleanup/prerequisites are
      ignored; pick which test per technique (first runnable today); reading the
      Olympus scenario's own `hosts` to choose targets.
- [ ] **Other log sources into Elasticsearch.** eCAR (Defend) and, through
      `olympus dataset forge`, Zeek, ASA, Snort, Sysmon, Windows Security, Apache,
      Squid, syslog and UFW are loaded. Bash history is not (no integration). Plan: use Elastic's own integration pipelines. Source-by-source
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
- [x] VMware support: all three VMs provision on VMware Workstation (Windows host) with all agents online. Only one hypervisor is normally used at a time. When VirtualBox is also installed, its host-only adapter keeps 192.168.56.0/24 even with every VM off, so VMware refuses that CIDR; use another one, or remove the adapter. Running both providers on one checkout also needs a separate `VAGRANT_DOTFILE_PATH`.
- [ ] Flag failed runs.
- [ ] Tests for the capture and Caldera runner.
- [ ] Compress large bundles.
- [ ] Clean up incomplete run folders (`rocky9-20261212T003323Z`, `T003901Z`).

## Build and CI

- [ ] Run ShellCheck and PSScriptAnalyzer on the new scripts.
- [ ] Run the GitHub workflows (never run).
- [ ] Test `elastomic` and `windows11` builds through the WSL wrapper.
- [x] Deployed to a live Ludus server (OLY user, caldera-adversary scenario): all VMs provisioned with no failed tasks. Checked over WireGuard: Fleet agents enrolled (9.4.2) and the Windows Sandcat agent connects to Caldera. Still to check: an actual Caldera operation (Ransack) against the range.
- [ ] Test ARM QEMU boxes.
- [x] Test the full lab on VirtualBox (Windows host): all three VMs provision; rocky9 agent online, windows11 agent "degraded" because Elastic Defend reports a degraded policy (cause not yet found; online on libvirt).
- [x] Test the full lab on libvirt from WSL: all three VMs provision and the rocky9 and windows11 Elastic Agents enrol and report online. Scenarios not yet run on libvirt.
- [ ] Test the native Linux path: bootstrap script and runner on a real
      Linux machine.

## Housekeeping

- [ ] Push the branch and open a PR (needs explicit go-ahead).
- [ ] Investigate the `vboxsf` shared-folder mount failure on `elastomic`
      (the VM boots and Elasticsearch works, but Vagrant's mount fails).
- [ ] Delete scratch data: `~/olympus-wsl-test`, `~/qemu-test-boxes`,
      `~/ef-out` in WSL, and `D:\olympus-wsl-test`.
