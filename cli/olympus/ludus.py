"""Deploy the Olympus range to a Ludus server (https://docs.ludus.cloud).

Ludus builds its own bare templates from ISOs and configures them with Ansible roles, so none of the
Packer boxes are used. Instead this module:

  * `export`  turns the resolved Olympus config (plus scenario) into a Ludus range config;
  * `package` builds two Ludus roles, `olympus_linux` and `olympus_windows`, that carry the Olympus
              Ansible roles and PowerShell modules Ludus has no equivalent for;
  * `deploy`  adds those roles and sets and deploys the range with the `ludus` CLI.

What Ludus already does is left to Ludus. The Elastic server uses `badsectorlabs.ludus_elastic_container`
and agents use `badsectorlabs.ludus_elastic_agent` (which also installs Sysmon on Windows). IP
addressing, DNS and the lab network come from the range (10.<range>.<vlan>.<octet>), so the Olympus
`lab_network` module, the baked images and the Vagrant plumbing have no part here.

Deployed once to a live Ludus 1.11.6 server (see docs/ludus.md for what that did and did not show).
"""
from __future__ import annotations

import math
import shutil
from pathlib import Path

from . import attack
from .core import ANSIBLE, REPO, STATE, OlympusError, load_resolved, load_secrets, run

ROLES_SRC = REPO / "ludus" / "roles"
WINDOWS_MODULES = REPO / "windows" / "modules"
OUT_DIR = STATE / "ludus"

SCHEMA = "# yaml-language-server: $schema=https://docs.ludus.cloud/schemas/range-config.json"
ELASTIC_SERVER_ROLE = "badsectorlabs.ludus_elastic_container"
ELASTIC_AGENT_ROLE = "badsectorlabs.ludus_elastic_agent"
# Community role by frack113. The community agent role starts Sandcat only from an HKLM Run key (at logon), which
# never fires on a Ludus VM nobody logs on to, so Windows agents use the packaged caldera_agent module instead.
CALDERA_SERVER_ROLE = "frack113.ludus_caldera_server"
CALDERA_PORT = 8888

# Default Ludus templates. The Rocky name is a guess at the Bad Sector Labs source's naming and has not
# been checked on a server (`ludus templates list`); override any of them with `--template vm=name`.
TEMPLATES = {
    "elastic": "debian-12-x64-server-template",
    "linux": "debian-12-x64-server-template",
    "windows": "win11-22h2-x64-enterprise-template",
}
ROUTER_TEMPLATE = "debian-12-x64-server-template"  # Ludus's default router is Debian 11, whose apt repos have moved
VLAN = 10
# Elasticsearch, Kibana and Fleet Server share one VM as containers. On Ludus (a shared Proxmox host) 6 GB was not
# enough: the VM stalled and the upstream script's Fleet step, which has no readiness wait, failed.
# The Ludus Elastic roles are tested at 9.4.2. Olympus's own lab runs 9.5.x, but on Ludus Kibana 9.5.7 dropped
# connections while the role created Fleet agent policies, so Ludus defaults to the role's version.
ELASTIC_VERSION = "9.4.2"
ELASTIC_MIN_RAM_GB = 8
ELASTIC_MIN_CPUS = 4

# Roles the Ludus range config can already express without Olympus code.
SERVER_ONLY = {"elastomic_stack", "docker", "beats"}
LUDUS_COVERS_LINUX = {"common", "elastic_agent", "caldera"}  # the Caldera server role replaces ours
LUDUS_COVERS_WINDOWS = {"lab_network", "sysmon", "elastic_agent_enroll"}
# Roles and modules packaged into the two Olympus Ludus roles.
LINUX_ROLES = ("victim_services", "atomic_red_team")
WINDOWS_MODULES_PACKAGED = ("windows_hardening", "windows_audit_policy", "atomic_red_team", "caldera_agent")
SECRETS_BY_ROLE = {
    "victim_services": ["samba_decoy_password"],
}
WINDOWS_NAME_LIMIT = 15  # NetBIOS; "<range_id>-" is added in front, so keep room for a 4-character id


def last_octet(ip: str) -> int:
    try:
        return int(ip.split(".")[3])
    except (IndexError, ValueError) as e:
        raise OlympusError(f"cannot take a last octet from IP {ip!r}") from e


def vm_entry(name: str, vm: dict, cfg: dict, secrets: dict, templates: dict, notes: list[str],
             elastic_version: str = ELASTIC_VERSION) -> dict:
    """One `ludus:` list item for an Olympus VM."""
    windows = vm["os"] == "windows"
    server = name == "elastomic"
    kind = "elastic" if server else ("windows" if windows else "linux")
    host = vm.get("hostname") or name
    if windows and len(host) + 5 > WINDOWS_NAME_LIMIT:
        notes.append(f"{name}: Windows host name '<range_id>-{host}' may exceed {WINDOWS_NAME_LIMIT} characters")
    entry: dict = {
        "vm_name": "{{ range_id }}-" + name,
        "hostname": "{{ range_id }}-" + host,
        "template": templates.get(name) or templates.get(kind) or TEMPLATES[kind],
        "vlan": VLAN,
        "ip_last_octet": last_octet(vm["ip"]),
        "ram_gb": max(1, math.ceil(int(vm.get("memory", 2048)) / 1024)),
        "cpus": int(vm.get("cpus", 2)),
    }
    if server:
        entry["ram_gb"] = max(entry["ram_gb"], ELASTIC_MIN_RAM_GB)
        entry["cpus"] = max(entry["cpus"], ELASTIC_MIN_CPUS)
    if windows:
        entry["windows"] = {"sysprep": False}
    else:
        entry["linux"] = True
    entry["testing"] = {"snapshot": False, "block_internet": False}

    roles: list = []
    role_vars: dict = {}
    if server:
        roles.append(ELASTIC_SERVER_ROLE)
        role_vars["ludus_elastic_stack_version"] = elastic_version
        if secrets.get("elastic_password"):
            role_vars["ludus_elastic_password"] = secrets["elastic_password"]
        else:
            notes.append("no generated elastic_password found: the role's default password applies")
    else:
        server_name = "{{ range_id }}-elastomic"
        if "elastomic" in cfg["vms"] and cfg["vms"]["elastomic"].get("enabled"):
            roles.append({"name": ELASTIC_AGENT_ROLE,
                          "depends_on": [{"vm_name": server_name, "role": ELASTIC_SERVER_ROLE}]})
            role_vars["ludus_elastic_agent_version"] = elastic_version
            if windows:
                role_vars["ludus_elastic_install_sysmon"] = True
        else:
            notes.append(f"{name}: elastomic is disabled, so no Elastic Agent is deployed")

    if "caldera" in (vm.get("roles") or []) and not windows:
        _caldera_server(role_vars, roles, cfg, secrets, notes, name)
    caldera_agent = windows and _wants_caldera_agent(cfg, name, notes)

    if (not server and not windows and "caldera" not in (vm.get("roles") or [])
            and cfg.get("vars", {}).get("caldera_agent") and _caldera_vm(cfg)):
        notes.append(f"{name}: the Ludus Caldera agent role is Windows-only, so this Linux VM gets no Sandcat agent")

    if not server and not windows and "rocky" in name and entry["template"].startswith("debian"):
        notes.append(f"{name}: uses a Debian template because {ELASTIC_AGENT_ROLE} supports Windows, Debian and "
                     "Ubuntu only; pass --template to use a Rocky template once Elastic Agent enrolment for EL is added")
    if not server:
        packaged = _packaged(name, vm, notes, caldera_agent)
        if packaged:
            roles.append("olympus_windows" if windows else "olympus_linux")
            role_vars.update(_olympus_vars(packaged, windows, cfg, secrets))
            if windows and "caldera_agent" in packaged:
                # vlan.octet of the Caldera server; the role adds the range prefix (10.<range>) from the VM's own IP
                role_vars["olympus_caldera_target"] = f"{VLAN}.{last_octet(cfg['vms'][_caldera_vm(cfg)]['ip'])}"
                role_vars["olympus_caldera_port"] = CALDERA_PORT
    if roles:
        entry["roles"] = roles
    if role_vars:
        entry["role_vars"] = role_vars
    return entry


def _caldera_vm(cfg: dict) -> str | None:
    for n, v in cfg["vms"].items():
        if v.get("enabled") and "caldera" in (v.get("roles") or []):
            return n
    return None


def _wants_caldera_agent(cfg: dict, name: str, notes: list[str]) -> bool:
    if not cfg.get("vars", {}).get("caldera_agent"):
        return False
    if not _caldera_vm(cfg):
        notes.append(f"{name}: caldera_agent needs a VM with the caldera role (redops) enabled; skipped")
        return False
    return True


def _caldera_server(role_vars: dict, roles: list, cfg: dict, secrets: dict, notes: list[str], name: str) -> None:
    roles.append(CALDERA_SERVER_ROLE)
    if cfg.get("versions", {}).get("caldera"):
        role_vars["ludus_caldera_branch"] = str(cfg["versions"]["caldera"])
    if secrets.get("caldera_admin_password"):
        # Olympus uses one generated password for the admin, red and blue users.
        for k in ("ludus_caldera_admin_pwd", "ludus_caldera_red_pwd", "ludus_caldera_blue_pwd"):
            role_vars[k] = secrets["caldera_admin_password"]
    if "ludus_caldera_admin_pwd" not in role_vars:
        notes.append(f"{name}: no generated Caldera admin password; the role's default ('admin') applies")
    notes.append(f"{name}: the Ludus Caldera role sets only the user passwords; the Olympus "
                 "red/blue API keys and encryption key are not applied")


def _packaged(name: str, vm: dict, notes: list[str], caldera_agent: bool = False) -> list[str]:
    """The Olympus roles or modules of a VM that the packaged Ludus role will run."""
    windows = vm["os"] == "windows"
    wanted = list(vm.get("modules" if windows else "roles") or [])
    keep = WINDOWS_MODULES_PACKAGED if windows else LINUX_ROLES
    covered = LUDUS_COVERS_WINDOWS if windows else LUDUS_COVERS_LINUX
    out = []
    for item in wanted:
        if item == "caldera_agent" and windows:
            if caldera_agent:
                out.append(item)
        elif item in keep:
            out.append(item)
        elif item in covered:
            continue
        elif name != "elastomic" and item in SERVER_ONLY:
            notes.append(f"{name}: {item} is Elastic server tooling and is not used here")
        else:
            notes.append(f"{name}: '{item}' has no Ludus equivalent yet and is skipped")
    return out


def _olympus_vars(items: list[str], windows: bool, cfg: dict, secrets: dict) -> dict:
    v = cfg.get("vars", {})
    if windows:
        return {"olympus_modules": items,
                "olympus_env": {
                    "OLYMPUS_DEFENDER_MODE": str(v.get("defender_mode", "exclusions")),
                    "OLYMPUS_INVOKE_ART_BRANCH": str(cfg.get("versions", {}).get("invoke_atomicredteam", "master")),
                    "OLYMPUS_ATOMICS_BRANCH": str(cfg.get("versions", {}).get("atomics", "master"))}}
    needed = sorted({k for r in items for k in SECRETS_BY_ROLE.get(r, [])})
    lab = cfg.get("lab", {})
    return {"olympus_roles": items,
            "olympus": {
                "lab": {k: lab.get(k) for k in ("name", "domain", "timezone") if lab.get(k)},
                "versions": cfg.get("versions", {}),
                "sources": cfg.get("sources", {}),
                "vars": v},
            "olympus_secrets": {k: secrets[k] for k in needed if k in secrets}}


def build_range(cfg: dict, secrets: dict, templates: dict | None = None,
                elastic_version: str = ELASTIC_VERSION) -> tuple[dict, list[str]]:
    """Ludus range config for the enabled VMs of a resolved Olympus config, and what was left out."""
    templates = templates or {}
    notes: list[str] = []
    if elastic_version != str(cfg.get("versions", {}).get("elastic", elastic_version)):
        notes.append(f"Elastic {elastic_version} is used on Ludus (the lab config says {cfg['versions']['elastic']}); "
                     "change it with --elastic-version")
    vms = {n: v for n, v in cfg["vms"].items() if v.get("enabled")}
    if "elastomic" not in vms:
        notes.append("elastomic is disabled: no detection stack is deployed")
    octets: dict[int, str] = {}
    entries = []
    for name in ("elastomic", "redops"):
        if name in vms:
            entries.append(vm_entry(name, vms[name], cfg, secrets, templates, notes, elastic_version))
    for name, vm in vms.items():
        if name not in ("elastomic", "redops"):
            entries.append(vm_entry(name, vm, cfg, secrets, templates, notes, elastic_version))
    for e in entries:
        o = e["ip_last_octet"]
        if o in octets:
            raise OlympusError(f"VMs {octets[o]} and {e['vm_name']} share last octet {o}; set distinct IPs")
        octets[o] = e["vm_name"]
        if o in (1, 254) or not 2 <= o <= 253:
            raise OlympusError(f"{e['vm_name']}: last octet {o} is reserved or out of range for Ludus")
    router = {"vm_name": "{{ range_id }}-router-debian12-x64", "hostname": "{{ range_id }}-router",
              "template": templates.get("router", ROUTER_TEMPLATE)}
    return {"ludus": entries, "router": router}, notes


def render(rng: dict) -> str:
    return SCHEMA + "\n" + attack.dump(rng)


def package(out: Path) -> Path:
    """Write the `olympus_linux` and `olympus_windows` Ludus roles under `out`."""
    if not ROLES_SRC.is_dir():
        raise OlympusError(f"missing {ROLES_SRC}")
    if out.exists():
        shutil.rmtree(out)
    shutil.copytree(ROLES_SRC, out)
    for r in LINUX_ROLES:
        shutil.copytree(ANSIBLE / "roles" / r, out / "olympus_linux" / "vendor" / r)
    mods = out / "olympus_windows" / "files" / "modules"
    mods.mkdir(parents=True, exist_ok=True)
    for m in WINDOWS_MODULES_PACKAGED:
        shutil.copy2(WINDOWS_MODULES / f"{m}.ps1", mods / f"{m}.ps1")
    return out


def ludus_cli() -> str:
    exe = shutil.which("ludus")
    if not exe:
        raise OlympusError("the `ludus` CLI is not on PATH (https://docs.ludus.cloud/docs/quick-start/install-client)")
    return exe


def galaxy_roles(rng: dict) -> list[str]:
    """Roles the range uses that come from Ansible Galaxy (`namespace.name`), in first-use order."""
    seen: list[str] = []
    for e in rng["ludus"]:
        for r in e.get("roles", []):
            n = r["name"] if isinstance(r, dict) else r
            if "." in n and n not in seen:
                seen.append(n)
    return seen


def deploy_commands(roles_dir: Path, config: Path, tags: str | None, galaxy: list[str] = (),
                    user: str | None = None) -> list[list[str]]:
    cmds = [["ludus", "ansible", "role", "add", g] for g in galaxy]
    cmds += [["ludus", "ansible", "role", "add", "-d", str(roles_dir / r), "--force"]
            for r in ("olympus_linux", "olympus_windows")]
    cmds.append(["ludus", "range", "config", "set", "-f", str(config)])
    cmds.append(["ludus", "range", "deploy"] + (["-t", tags] if tags else []))
    if user:  # an admin acts on another user's range with the global --user flag
        cmds = [c[:1] + ["--user", user] + c[1:] for c in cmds]
    return cmds


def run_ludus(cmd: list[str]) -> None:
    """Run a ludus command and fail on `[ERROR]` output: the client exits 0 when the server refuses."""
    r = run(cmd, capture=True)
    out = (r.stdout or "") + (r.stderr or "")
    print(out, end="" if out.endswith("\n") else "\n")
    if "[ERROR]" in out:
        raise OlympusError(f"ludus reported an error for: {' '.join(cmd)}")


def cmd_ludus(args) -> int:
    action = args.action
    cfg = load_resolved()
    try:
        secrets = load_secrets()
    except OlympusError:
        secrets = {}
    templates = {}
    for item in args.template or []:
        k, _, v = item.partition("=")
        if not v:
            raise OlympusError(f"--template wants vm=template, got {item!r}")
        templates[k] = v
    out = Path(args.out) if args.out else OUT_DIR
    config = out / "range.yml"
    roles_dir = out / "roles"

    rng, notes = build_range(cfg, secrets, templates, args.elastic_version or ELASTIC_VERSION)
    if action in ("export", "deploy"):
        out.mkdir(parents=True, exist_ok=True)
        config.write_text(render(rng), encoding="utf-8", newline="\n")
        print(f"wrote {config} (it holds generated passwords; keep it out of version control)")
    if action in ("package", "deploy"):
        package(roles_dir)
        print(f"wrote Ludus roles to {roles_dir}")
    for n in notes:
        print(f"note: {n}")
    if action == "deploy":
        cmds = deploy_commands(roles_dir, config, args.tags, galaxy_roles(rng), getattr(args, "user", None))
        if args.dry_run:
            for c in cmds:
                print("would run:", " ".join(c))
            return 0
        ludus_cli()
        for c in cmds:
            run_ludus(c)
    return 0
