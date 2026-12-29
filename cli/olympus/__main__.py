"""olympus — config-driven CLI for the Olympus range (replaces legacy/vagrant/stationctl).

Every command reads the same variable surface as Vagrant (deploy/config.yml + config.local.yml +
an optional scenario). Standard library only.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import textwrap
import urllib.request
from pathlib import Path

from . import attack, dataset, defend, forge, helptext, ludus, prereqs, truth
from .core import (ANSIBLE, PACKER, REPO, OlympusError, enabled_vms, host_arch, host_os,
                   info, list_scenarios, load_resolved, load_secrets, render_inventory, resolve, run,
                   vagrant, vm_states, which)

# box name -> packer dir; the box name is also the name of its Packer build
BOXES = {
    "elastomic": "rocky9",
    "rocky9": "rocky9",
    "windows11": "windows11",
}
# CLI provider -> (packer source type, vagrant box provider, packer post-processor provider label)
PROVIDERS = {
    "vmware": ("vmware-iso", "vmware_desktop", "vmware"),
    "virtualbox": ("virtualbox-iso", "virtualbox", "virtualbox"),
    "qemu": ("qemu", "libvirt", "libvirt"),
}
PLUGINS = {
    "vmware_desktop": "vagrant-vmware-desktop",
    "libvirt": "vagrant-libvirt",
    "qemu": "vagrant-qemu",
    "parallels": "vagrant-parallels",
}


# ---- prereqs -----------------------------------------------------------------------------------

def cmd_prereqs(args) -> int:
    os_name, arch = host_os(), host_arch()
    print(f"Host: {os_name}/{arch}")
    boxes = args.box or sorted(BOXES)
    probe = prereqs.Probe()
    pm = prereqs.pkg_manager(os_name, probe)
    reports = prereqs.run_checks(os_name, arch, args.provider, boxes, args.deploy_only, probe)
    text, ok = prereqs.render(reports)
    print(text)
    if not args.provider:
        print("Providers on this host (pick one with --provider to check it in full):")
        for name in ("vmware", "virtualbox", "qemu"):
            rep = prereqs.provider(name, os_name, arch, probe, pm, boxes)
            ready = all(c.ok for c in rep.checks if c.required)
            print(f"  [{'x' if ready else ' '}] {name}")
    line = prereqs.install_line(reports, pm)
    if line:
        print("Install the missing packages in one go:\n  " + line)
    print("Ansible is not needed on the host: the Linux guests install and run their own.")
    return 0 if ok else 1


# ---- build -------------------------------------------------------------------------------------

def cmd_build(args) -> int:
    names = list(dict.fromkeys(args.boxes))
    failed = []
    for i, name in enumerate(names, 1):
        if len(names) > 1:
            info(f"box {i} of {len(names)}: {name}")
        try:
            build_box(name, args)
        except OlympusError as e:
            if len(names) == 1:
                raise
            info(f"{name} failed: {e}")
            failed.append(name)
    if failed:
        built = [n for n in names if n not in failed]
        raise OlympusError(f"failed: {', '.join(failed)}; built: {', '.join(built) or 'none'}")
    return 0


def build_box(box: str, args) -> None:
    source_type, box_provider, label = PROVIDERS[args.provider]
    arch = args.arch or ("aarch64" if host_arch() == "arm64" else "x86_64")
    cwd = PACKER / BOXES[box]
    run(["packer", "init", "."], cwd=cwd)
    run(["packer", "build", "-force", f"-only={source_type}.{box}",
         "-var-file=../common/olympus.pkrvars.hcl", "-var", f"arch={arch}", *args.var_args, "."], cwd=cwd)
    files = sorted((PACKER / "_output").glob(f"{label}-olympus-{box}-{arch}-*.box"),
                   key=lambda p: p.stat().st_mtime)
    if not files:
        raise OlympusError("packer finished but no .box was found in packer/_output")
    if args.no_add:
        info(f"built {files[-1]}")
        return
    vagrant(["box", "add", "--force", "--name", f"olympus/{box}", "--provider", box_provider,
             "--architecture", "arm64" if arch == "aarch64" else "amd64", str(files[-1])])


def cmd_boxes(args) -> int:
    return vagrant(["box", "list"], check=False).returncode


# ---- lifecycle ---------------------------------------------------------------------------------

def provider_env(args) -> dict:
    """The Vagrantfile picks synced-folder and WinRM settings from its own provider choice, which
    prefers VMware whenever the plugin is installed, so it must see an override for every verb."""
    name = getattr(args, "provider", None)
    return {"VAGRANT_DEFAULT_PROVIDER": {"vmware": "vmware_desktop"}.get(name, name)} if name else {}


def passthrough(verb: str):
    def handler(args) -> int:
        extra = provider_env(args)
        if getattr(args, "tags", None):
            extra["OLYMPUS_TAGS"] = args.tags
        cmd = [{"reboot": "reload"}.get(verb, verb), *args.machines]
        if verb == "destroy" and args.force:
            cmd.append("--force")
        if verb == "up" and args.provider:
            cmd += ["--provider", extra["VAGRANT_DEFAULT_PROVIDER"]]
        if verb == "resume":
            cmd.append("--no-provision")
        if verb == "reboot":
            cmd.append("--provision" if args.provision else "--no-provision")
        if verb == "provision":
            # Providers that rsync the repo into the guest (everything but VMware) do not re-sync
            # on `vagrant provision`, so edited roles would be ignored. Harmless on VMware.
            vagrant(["rsync", *args.machines], scenario=args.scenario, check=False, extra_env=extra)
        return vagrant(cmd, scenario=args.scenario, check=False, extra_env=extra).returncode
    return handler


def cmd_snapshot(args) -> int:
    extra = provider_env(args)
    names = args.machines
    if not names:
        names = [n for n, state in vm_states(args.scenario, extra).items() if state != "not_created"]
        if not names:
            raise OlympusError("no VMs exist yet: run `olympus up` first")
    failed = []
    for name in names:
        cmd = ["snapshot", args.action, name]
        if args.action != "list":
            cmd.append(args.name)
        if args.action == "save" and args.force:
            cmd.append("--force")
        if args.action == "restore":
            cmd.append("--no-provision")
        if vagrant(cmd, scenario=args.scenario, check=False, extra_env=extra).returncode:
            failed.append(name)
    if failed:
        raise OlympusError(f"snapshot {args.action} failed for: {', '.join(failed)}")
    return 0


def olympus_boxes(listing: str) -> list[tuple[str, str]]:
    """(name, provider) of every olympus/* box in `vagrant box list` output."""
    found = re.findall(r"^(olympus/\S+)\s+\(([^,)]+)", listing, re.M)
    return list(dict.fromkeys(found))


def cmd_nuke(args) -> int:
    boxes = olympus_boxes(vagrant(["box", "list"], capture=True).stdout)
    print("This deletes every VM in the lab, with its data and snapshots, and these boxes:")
    print("\n".join(f"  {n} ({p})" for n, p in boxes) or "  (no olympus boxes found)")
    if not args.force:
        try:
            answer = input("Type nuke to continue: ")
        except EOFError:
            answer = ""
        if answer.strip() != "nuke":
            print("Cancelled. Nothing was deleted.")
            return 1
    vagrant(["destroy", "--force"], scenario=args.scenario, extra_env=provider_env(args))
    for name, provider in boxes:
        vagrant(["box", "remove", name, "--provider", provider, "--all", "--all-architectures", "--force"])
    return 0


def cmd_ludus(args) -> int:
    # resolved.json is written by the Vagrantfile; refresh it so the scenario and local config apply.
    vagrant(["status"], scenario=args.scenario, check=False, capture=True)
    return ludus.cmd_ludus(args)


def cmd_creds(args) -> int:
    cfg, secrets = load_resolved(), load_secrets()
    vms = enabled_vms(cfg)
    if "elastomic" in vms:
        print(f"Kibana:   https://{vms['elastomic']['ip']}:5601")
        print(f"  user:     elastic\n  password: {secrets['elastic_password']}")
    if "redops" in vms:
        print(f"Caldera:  http://{vms['redops']['ip']}:8888")
        print(f"  users:    red / blue\n  password: {secrets['caldera_admin_password']}")
    print("Victims:  vagrant / vagrant (standard Vagrant box account)")
    return 0


def detect_health(es: dataset.Elastic, ip: str) -> int:
    ok = True
    try:
        h = es.call("GET", "/_cluster/health")
        ok = h["status"] != "red"
        print(f"Elasticsearch: {h['status']} ({h['number_of_nodes']} node, {h['active_shards']} active shards)")
    except (OlympusError, OSError) as e:
        ok = False
        print(f"Elasticsearch: not reachable ({e})")
    try:
        req = urllib.request.Request(f"https://{ip}:5601/api/status", headers={"Authorization": es.auth})
        with urllib.request.urlopen(req, context=es.ctx, timeout=30) as r:
            level = json.loads(r.read())["status"]["overall"]["level"]
        ok = ok and level == "available"
        print(f"Kibana:        {level}")
    except (OSError, ValueError, KeyError) as e:
        ok = False
        print(f"Kibana:        not ready ({e})")
    return 0 if ok else 1


def cmd_detect(args) -> int:
    if args.action in ("health", "clear-alerts"):
        vms = enabled_vms(load_resolved())
        if "elastomic" not in vms:
            raise OlympusError("this scenario has no elastomic VM")
        ip = vms["elastomic"]["ip"]
        es = dataset.Elastic(ip, load_resolved()["detect"]["share_port"], load_secrets()["elastic_password"])
        if args.action == "health":
            return detect_health(es, ip)
        try:
            res = es.call("POST", "/.alerts-security.alerts-*/_delete_by_query?conflicts=proceed&refresh=true",
                          {"query": {"term": {"kibana.alert.workflow_status": "open"}}})
        except OSError as e:
            raise OlympusError(f"cannot reach Elasticsearch on elastomic: {e}") from e
        print(f"Deleted {res.get('deleted', 0)} open alerts.")
        return 0
    if args.action == "start":
        return vagrant(["provision", "elastomic"], extra_env={"OLYMPUS_TAGS": "elastomic_stack"},
                       check=False).returncode
    cmd = f"cd /opt/olympus/elastic-container && sudo ./elastic-container.sh {args.action}"
    return vagrant(["ssh", "elastomic", "--command", cmd], check=False).returncode


# ---- scenarios ---------------------------------------------------------------------------------

def cmd_scenario(args) -> int:
    if args.action == "list":
        for s in list_scenarios():
            print(f"{s.get('name', s['file'][:-4]):<20} {s.get('description', '')}")
            if s.get("hosts"):
                print(f"{'':<20} hosts: {', '.join(s['hosts'])}")
        return 0
    if not args.name:
        raise OlympusError(f"`olympus scenario {args.action}` needs a scenario name")
    cfg = resolve(args.name)
    if args.action == "show":
        out = {"scenario": cfg.get("scenario"), "provider": cfg.get("provider_selected"),
               "versions": cfg.get("versions"), "vars": cfg.get("vars"),
               "vms": {n: {k: v[k] for k in ("ip", "memory", "cpus", "box") if k in v}
                       | {"provision": v.get("roles") or v.get("modules")}
                       for n, v in enabled_vms(cfg).items()}}
        print(json.dumps(out, indent=2))
        return 0
    path = ANSIBLE / "inventories" / "generated" / f"{args.name}.yml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("# Generated by `olympus scenario render` — JSON is valid YAML.\n"
                    + json.dumps(render_inventory(cfg), indent=2) + "\n", encoding="utf-8")
    print(path.relative_to(REPO))
    return 0


# ---- datasets ----------------------------------------------------------------------------------

def cmd_defend(args) -> int:
    from datetime import datetime, timezone
    from pathlib import Path
    es = None
    if args.ingest or args.purge:
        cfg, secrets = (resolve(args.scenario) if args.scenario else load_resolved()), load_secrets()
        vms = enabled_vms(cfg)
        if "elastomic" not in vms:
            raise OlympusError("loading needs the elastomic detection node in the lab")
        es = dataset.Elastic(vms["elastomic"]["ip"], cfg["detect"]["share_port"], secrets["elastic_password"])
    if args.purge:
        info(f"deleted {defend.purge(es, args.namespace)} mirrored data streams")
        if not args.ecar:
            return 0
    if not args.ecar:
        raise OlympusError("dataset defend needs --ecar, the data/ folder of an EvidenceForge bundle")
    rebase = datetime.now(timezone.utc) if args.rebase_now else None
    shift: dict = {}
    docs, skipped = defend.convert_bundle(Path(args.ecar), rebase, args.namespace, shift)
    out = Path(args.out or DATASETS / "out" / "defend")
    counts = defend.write_ndjson(docs, out)
    for ds, n in sorted(counts.items()):
        info(f"{ds}: {n} documents")
    for what, n in skipped.most_common():
        info(f"not mapped: {what} ({n})")
    info(f"written to {out}")
    if args.ingest:
        done, errors = defend.ingest(es, out, args.namespace)
        for ds, n in sorted(done.items()):
            info(f"indexed {n} into logs-{ds}-{args.namespace}")
        if errors:
            raise OlympusError("bulk errors, e.g.: " + "; ".join(errors))
        truth.write_meta(es, args.namespace, "defend", shift["offset_ms"])
    if args.compare:
        real = []
        for f in Path().glob(args.compare):
            with f.open(encoding="utf-8") as fh:
                real.extend(json.loads(line) for line in fh if line.strip())
        rep = defend.compare((d for _, d in docs), real)
        for ds, r in rep.items():
            info(f"{ds}: {r['covered']}/{r['common_real_fields']} common real fields covered "
                 f"({r['mirror_docs']} mirror / {r['real_docs']} real docs)")
            if r["missing"]:
                info("   missing: " + ", ".join(r["missing"][:40]))
            if r["extra"]:
                info("   not in real: " + ", ".join(r["extra"]))
    return 0


def cmd_compile(args) -> int:
    """Write an EvidenceForge scenario whose storyline is Atomic Red Team tests or a Caldera adversary."""
    import yaml
    if not (args.base and args.host and args.actor and args.out):
        raise OlympusError("dataset compile needs --base (EvidenceForge scenario.yaml), --host, --actor and --out")
    if not (args.atomics or args.stockpile):
        raise OlympusError("dataset compile needs --atomics (atomic-red-team checkout) and/or --stockpile (mitre/stockpile checkout)")
    if len(args.host) != 1:
        raise OlympusError("dataset compile takes exactly one --host (an EvidenceForge system hostname)")
    host = args.host[0]
    base = yaml.safe_load(Path(args.base).read_text(encoding="utf-8"))
    platform = attack.platform_of(attack.system_of(base, host)["os"])
    techniques, adversary = list(args.technique or []), args.adversary
    if args.scenario:  # an Olympus scenario names its own attacks
        own = yaml.safe_load((REPO / "scenarios" / f"{args.scenario}.yml").read_text(encoding="utf-8")) or {}
        techniques = techniques or list(own.get("atomic_techniques") or [])
        adversary = adversary or own.get("caldera_adversary")
    if not techniques and not adversary:
        raise OlympusError("nothing to compile: pass --technique, --adversary, or a --scenario that names them")
    steps, notes, label = [], [], []
    if techniques:
        if not args.atomics:
            raise OlympusError("atomic techniques need --atomics")
        tests = [int(n) for n in args.tests.split(",")] if args.tests else None
        for tech in techniques:
            got, skipped = attack.atomic_steps(Path(args.atomics), tech, platform, tests)
            steps += got
            notes += skipped
        label.append("Atomic Red Team " + ", ".join(techniques))
    if adversary:
        if not args.stockpile:
            raise OlympusError("a Caldera adversary needs --stockpile")
        facts = attack.runtime_facts(platform, args.actor, host, base.get("environment", {}).get("domain", ""))
        facts.update(dict(f.split("=", 1) for f in args.fact or []))
        got, skipped, adv = attack.caldera_steps(Path(args.stockpile), adversary, platform, facts)
        steps += got
        notes += skipped
        label.append(f"Caldera adversary {adv.get('name', adversary)}")
    for n in notes:
        info(n)
    if not steps:
        raise OlympusError(f"no runnable steps for {platform}")
    name = args.name or "olympus-" + "-".join(t.lower() for t in techniques or [adversary[:8]])[:48]
    scenario = attack.compile_scenario(base, steps, host, args.actor, args.start, args.spacing, name,
                                       f"{'; '.join(label)} on {host}, compiled by olympus.",
                                       keep_storyline=args.keep_storyline, source_ip=args.source_ip)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(attack.dump(scenario), encoding="utf-8", newline="\n")
    info(f"wrote {out}: {len(steps)} storyline steps on {host} ({platform}), {len(notes)} skipped")
    return 0


def cmd_forge(args) -> int:
    from datetime import datetime, timezone
    from pathlib import Path
    if not args.bundle:
        raise OlympusError("dataset forge needs --bundle, the root of an EvidenceForge output folder")
    if not args.packages:
        raise OlympusError("dataset forge needs --packages, the packages/ folder of an elastic/integrations checkout "
                           "(git clone --depth 1 --filter=blob:none --sparse https://github.com/elastic/integrations, "
                           "then git sparse-checkout set packages/zeek packages/cisco_asa packages/snort packages/windows packages/system packages/apache packages/squid packages/iptables)")
    only = set(args.only.split(",")) if args.only else None
    cfg, secrets = (resolve(args.scenario) if args.scenario else load_resolved()), load_secrets()
    vms = enabled_vms(cfg)
    if "elastomic" not in vms:
        raise OlympusError("loading needs the elastomic detection node in the lab")
    es = dataset.Elastic(vms["elastomic"]["ip"], cfg["detect"]["share_port"], secrets["elastic_password"])
    bundle, packages = Path(args.bundle), Path(args.packages)
    if args.purge:
        info(f"deleted {forge.purge(es, args.namespace, only)} data streams")
        if not args.ingest:
            return 0
    if not args.ingest:  # dry run: simulate a sample, index nothing
        bad = 0
        for ds, r in sorted(forge.check(es, packages, bundle, only).items()):
            info(f"{ds}: {r['ok']}/{r['sent']} sample records parse" + (f"; {r['errors']}" if r["failed"] else ""))
            bad += r["failed"]
        info("dry run, nothing indexed; add --ingest to load everything" if not bad else f"{bad} sample records failed")
        return 0 if not bad else 1
    rebase = datetime.now(timezone.utc) if args.rebase_now else None
    done, errors = forge.ingest(es, packages, bundle, args.namespace, only, rebase)
    for index, n in sorted(done.items()):
        info(f"indexed {n} into {index}")
    if errors:
        raise OlympusError("bulk errors, e.g.: " + "; ".join(errors))
    return 0


def cmd_truth(args) -> int:
    from pathlib import Path
    cfg, secrets = (resolve(args.scenario) if args.scenario else load_resolved()), load_secrets()
    vms = enabled_vms(cfg)
    if "elastomic" not in vms:
        raise OlympusError("linking needs the elastomic detection node in the lab")
    es = dataset.Elastic(vms["elastomic"]["ip"], cfg["detect"]["share_port"], secrets["elastic_password"])
    if args.purge:
        info("deleted the answer key" if truth.purge(es, args.namespace) else "no answer key to delete")
        if not args.bundle:
            return 0
    if not args.bundle:
        raise OlympusError("dataset truth needs --bundle, the root of an EvidenceForge output folder")
    rep = truth.link(es, Path(args.bundle), args.namespace, label=not args.no_label)
    info(f"{rep['occurrences']} occurrences linked; answer key: {truth.index_name(args.namespace)}")
    for src, counts in sorted(rep["by_source"].items()):
        info(f"  {src}: " + ", ".join(f"{k} {v}" for k, v in sorted(counts.items())))
    info("total: " + ", ".join(f"{k} {v}" for k, v in sorted(rep["summary"].items())))
    if not args.no_label:
        info(f"labelled {rep['labelled_documents']} log documents (labels.evidenceforge_*)")
    return 0


def cmd_dataset(args) -> int:
    if args.action == "defend":
        return cmd_defend(args)
    if args.action == "truth":
        return cmd_truth(args)
    if args.action == "forge":
        return cmd_forge(args)
    if args.action == "compile":
        return cmd_compile(args)
    cfg = resolve(args.scenario) if args.scenario else load_resolved()
    secrets = load_secrets()
    vms = enabled_vms(cfg)
    if "elastomic" not in vms:
        raise OlympusError("datasets need the elastomic detection node in the lab")
    if args.caldera:
        adversary = args.adversary or cfg.get("vars", {}).get("caldera_adversary")
        if not adversary:
            raise OlympusError("no Caldera adversary: pass --adversary or set caldera_adversary in the scenario")
        dataset.run_caldera_dataset(cfg, secrets, adversary, args.timeout, args.pre, args.post, args.lag)
        return 0
    techniques = args.technique or cfg.get("vars", {}).get("atomic_techniques") or []
    if not techniques:
        raise OlympusError("no techniques: pass --technique or set atomic_techniques in the scenario")
    hosts = args.host or [n for n, v in vms.items()
                          if "atomic_red_team" in (v.get("roles") or v.get("modules") or [])]
    if not hosts:
        raise OlympusError("no enabled host has atomic_red_team")
    dataset.run_atomic_dataset(cfg, secrets, techniques, hosts, args.tests, args.pre, args.post, args.lag)
    return 0


# ---- parser ------------------------------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="olympus", usage="olympus [command] [options]",
        description="Build, run and reset the Olympus threat emulation lab.\n\n" + helptext.overview(),
        formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="command", metavar="command", prog="olympus", help=argparse.SUPPRESS)

    def command(name: str) -> argparse.ArgumentParser:
        summary, detail = helptext.HELP[name]
        return sub.add_parser(name, description=f"{summary[0].upper()}{summary[1:]}.\n\n"
                              + textwrap.fill(detail, 90, break_on_hyphens=False),
                              formatter_class=argparse.RawDescriptionHelpFormatter)

    command("menu").set_defaults(func=cmd_menu)

    pr = command("prereqs")
    pr.add_argument("--provider", choices=["vmware", "virtualbox", "qemu", "ludus"],
                    help="check this provider in full (default: general checks and which providers are ready)")
    pr.add_argument("--box", action="append", choices=sorted(BOXES),
                    help="box you will build (repeatable; default: all). Windows 11 adds ISO, packer 1.16 and ISO-tool checks")
    pr.add_argument("--deploy-only", action="store_true", help="skip the box-building checks (Packer, ISO)")
    pr.set_defaults(func=cmd_prereqs)

    b = command("build")
    b.add_argument("boxes", nargs="+", choices=sorted(BOXES), metavar="box",
                   help=f"one or more of: {', '.join(sorted(BOXES))}")
    b.add_argument("--provider", choices=sorted(PROVIDERS), default="vmware",
                   help="hypervisor to build for (default: vmware)")
    b.add_argument("--arch", choices=["x86_64", "aarch64"], help="default: the host's architecture")
    b.add_argument("--no-add", action="store_true", help="build only; don't `vagrant box add`")
    b.add_argument("--var", dest="var_args", action="append", default=[], type=lambda v: f"-var={v}",
                   help="extra Packer variable, e.g. --var iso_checksum=sha256:...")
    b.set_defaults(func=cmd_build)

    command("boxes").set_defaults(func=cmd_boxes)

    def vm_options(c: argparse.ArgumentParser) -> None:
        c.add_argument("--scenario", "-s", help="scenarios/<name>.yml to layer over the config")
        c.add_argument("--provider", help="hypervisor to use, by its Vagrant name: vmware_desktop, virtualbox, "
                                          "libvirt, qemu, parallels (default: chosen from what is installed)")

    for verb in ("up", "provision", "status", "suspend", "resume", "reboot", "halt", "destroy"):
        c = command(verb)
        c.add_argument("machines", nargs="*", metavar="vm", help="VM names (default: all enabled)")
        vm_options(c)
        if verb in ("up", "provision"):
            c.add_argument("--tags", help="comma-separated roles/modules to run (e.g. sysmon,elastic_agent)")
        if verb == "reboot":
            c.add_argument("--provision", action="store_true", help="also provision the VMs after the restart")
        if verb == "destroy":
            c.add_argument("--force", "-f", action="store_true", help="don't ask for confirmation")
        c.set_defaults(func=passthrough(verb))

    sn = command("snapshot")
    sn.add_argument("action", choices=["save", "restore", "list", "delete"])
    sn.add_argument("machines", nargs="*", metavar="vm", help="VM names (default: every VM that exists)")
    sn.add_argument("--name", default="clean", help="snapshot name (default: clean)")
    sn.add_argument("--force", "-f", action="store_true", help="save: replace a snapshot with the same name")
    vm_options(sn)
    sn.set_defaults(func=cmd_snapshot)

    nk = command("nuke")
    nk.add_argument("--force", "-f", action="store_true", help="don't ask for confirmation")
    vm_options(nk)
    nk.set_defaults(func=cmd_nuke)

    command("creds").set_defaults(func=cmd_creds)

    d = command("detect")
    d.add_argument("action", choices=["health", "status", "start", "stop", "restart", "clear", "clear-alerts"])
    d.set_defaults(func=cmd_detect)

    s = command("scenario")
    s.add_argument("action", choices=["list", "show", "render"])
    s.add_argument("name", nargs="?")
    s.set_defaults(func=cmd_scenario)

    lu = command("ludus")
    lu.add_argument("action", choices=["export", "package", "deploy"],
                    help="export: write the Ludus range config; package: build the olympus_linux and "
                         "olympus_windows roles; deploy: both, then add the roles and deploy with the ludus CLI")
    lu.add_argument("--scenario", "-s", help="scenarios/<name>.yml to layer over the config")
    lu.add_argument("--out", help="output folder (default deploy/.state/ludus)")
    lu.add_argument("--template", action="append", metavar="VM=TEMPLATE",
                    help="Ludus template for a VM name or for elastic|linux|windows (repeatable)")
    lu.add_argument("--tags", help="deploy: only run these Ludus tags, e.g. user-defined-roles")
    lu.add_argument("--elastic-version", help="Elastic stack and agent version on Ludus (default: the Ludus role's 9.4.2)")
    lu.add_argument("--user", help="deploy: Ludus user ID whose range to act on (admins only; own range by default)")
    lu.add_argument("--dry-run", action="store_true", help="deploy: print the ludus commands instead of running them")
    lu.set_defaults(func=cmd_ludus)

    ds = command("dataset")
    ds.add_argument("action", choices=["run", "defend", "forge", "truth", "compile"])
    ds.add_argument("--scenario", "-s")
    ds.add_argument("--technique", "-t", action="append", help="ATT&CK id (repeatable)")
    ds.add_argument("--host", action="append", help="victim VM name (repeatable)")
    ds.add_argument("--tests", help="Atomic test numbers, e.g. 1,2")
    ds.add_argument("--caldera", action="store_true", help="run the scenario's Caldera adversary instead")
    ds.add_argument("--adversary", help="Caldera adversary id (overrides the scenario)")
    ds.add_argument("--timeout", type=int, default=3600, help="Caldera operation timeout, seconds")
    ds.add_argument("--pre", type=int, default=30, help="seconds of telemetry before execution")
    ds.add_argument("--post", type=int, default=120, help="seconds of telemetry after execution")
    ds.add_argument("--lag", type=int, default=60, help="seconds to wait for ingestion before querying")
    ds.add_argument("--ecar", help="defend: EvidenceForge bundle data/ folder holding per-host ecar.json")
    ds.add_argument("--out", help="defend: output folder for the NDJSON bulk files")
    ds.add_argument("--rebase-now", action="store_true", help="defend: shift timestamps so the bundle starts now")
    ds.add_argument("--ingest", action="store_true", help="defend: bulk-load the documents into the lab's Elasticsearch")
    ds.add_argument("--purge", action="store_true", help="defend: delete the mirrored data streams first")
    ds.add_argument("--namespace", default=defend.NAMESPACE_DEFAULT, help="defend: data stream namespace (default evidenceforge)")
    ds.add_argument("--bundle", help="forge: root of an EvidenceForge output folder (holds data/ and COLLECTION_PROFILE.json)")
    ds.add_argument("--packages", help="forge: packages/ folder of an elastic/integrations checkout")
    ds.add_argument("--only", help="forge: comma list of sources: zeek, asa, snort, sysmon, winsec, web, proxy, syslog (default all)")
    ds.add_argument("--base", help="compile: EvidenceForge scenario.yaml whose environment and baseline are reused")
    ds.add_argument("--actor", help="compile: user (or root/SYSTEM) the attack runs as")
    ds.add_argument("--atomics", help="compile: atomic-red-team checkout (holds atomics/)")
    ds.add_argument("--stockpile", help="compile: mitre/stockpile checkout (holds data/abilities)")
    ds.add_argument("--source-ip", help="compile: where the attacker's session comes from (default: EvidenceForge picks)")
    ds.add_argument("--fact", action="append", help="compile: Caldera fact override trait=value (repeatable)")
    ds.add_argument("--name", help="compile: scenario name (default derived from the attack)")
    ds.add_argument("--start", default="+2h", help="compile: when the first step runs, as an offset into the window (default +2h)")
    ds.add_argument("--spacing", default="3m", help="compile: gap between steps (default 3m)")
    ds.add_argument("--keep-storyline", action="store_true", help="compile: keep the base scenario's own storyline before the compiled steps")
    ds.add_argument("--no-label", action="store_true", help="truth: build the answer key but do not label the log documents")
    ds.add_argument("--compare", help="defend: glob of real events.json files to diff field coverage against")
    ds.set_defaults(func=cmd_dataset)
    return p


def cmd_menu(args) -> int:
    from . import tui
    return tui.start(main)


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not args.command:
        if not (sys.stdin.isatty() and sys.stdout.isatty()):  # a script or CI: no menu to show
            parser.print_help()
            return 2
        args.func = cmd_menu
    try:
        return args.func(args)
    except OlympusError as e:
        print(f"olympus: {e}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
