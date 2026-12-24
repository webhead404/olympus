"""Compile Atomic Red Team tests and Caldera adversaries into an EvidenceForge scenario.

The live runner executes an attack on lab VMs and captures what the sensors saw. This module does the
other half of the plan: it reads the same attack definitions (Atomic Red Team's `atomics/` YAML and
Caldera's stockpile abilities and adversaries) and writes them as the `storyline` of an EvidenceForge
scenario, so EvidenceForge simulates the telemetry and its ground truth labels every step.

  * Atomic Red Team (MIT) and Caldera stockpile (Apache 2.0) are read from checkouts at runtime, not
    vendored: git clone --depth 1 --filter=blob:none --sparse https://github.com/redcanaryco/atomic-red-team
    (then `git sparse-checkout set atomics`) and git clone --depth 1 https://github.com/mitre/stockpile.
  * Each test or ability becomes one storyline entry with `process` events carrying the command line a
    shell would have run, tagged with its ATT&CK technique. EvidenceForge adds the process tree, logons,
    network and endpoint evidence around them.
  * A test or ability is skipped (and reported) when it needs files from the atomics folder, has an
    argument with no default, uses a fact no earlier step supplies, or has no executor for the target OS.
"""
from __future__ import annotations

import re
from pathlib import Path

from .core import OlympusError

CMD = "C:\\Windows\\System32\\cmd.exe"
POWERSHELL = "C:\\Windows\\System32\\WindowsPowerShell\\v1.0\\powershell.exe"

# atomic executor name -> (platform family, shell)
_ATOMIC_SHELLS = {"command_prompt": "cmd", "powershell": "psh", "sh": "sh", "bash": "sh"}
# Caldera executor names -> shell
_CALDERA_SHELLS = {"cmd": "cmd", "psh": "psh", "pwsh": "psh", "sh": "sh", "bash": "sh"}

_ARG = re.compile(r"#\{([^}]+)\}")


def _trait(name: str) -> str:
    """A fact reference without its filter suffix: host.dir.staged[filters(max=1)] -> host.dir.staged."""
    return re.sub(r"\[.*\]$", "", name)


def _yaml():
    try:
        import yaml
    except ImportError as e:
        raise OlympusError("compiling scenarios needs PyYAML (pip install pyyaml)") from e
    return yaml


def platform_of(os_name: str) -> str:
    """The attack-definition platform for an EvidenceForge system's `os` string."""
    low = os_name.lower()
    if "windows" in low:
        return "windows"
    if "mac" in low or "darwin" in low or "os x" in low:
        return "macos"
    return "linux"


# ---- command rendering -------------------------------------------------------------------------

def _lines(command: str) -> list[str]:
    return [ln.rstrip() for ln in command.strip().splitlines() if ln.strip()]


def _oneline(command: str) -> str:
    out = ""
    for ln in _lines(command):
        ln = ln.strip()
        out += ln if not out else (" " if out.endswith((";", "{", "|", ",")) else "; ") + ln
    return out.rstrip(";") if out.endswith(";;") else out


def process_events(shell: str, command: str, platform: str) -> list[dict]:
    """The `process` events a shell run of `command` would create, in EvidenceForge's schema."""
    if shell == "cmd":  # cmd runs a batch line by line
        return [{"type": "process", "process_name": CMD, "command_line": f"cmd.exe /c {ln.strip()}"}
                for ln in _lines(command)]
    if shell == "psh":
        script = _oneline(command).replace('"', '\\"')
        return [{"type": "process", "process_name": POWERSHELL,
                 "command_line": f'powershell.exe -NoProfile -Command "{script}"'}]
    # POSIX shell: one invocation per line keeps each command visible in endpoint telemetry
    return [{"type": "process", "process_name": "/bin/sh", "command_line": f"sh -c '{ln.strip()}'"}
            for ln in _lines(command)]


# ---- Atomic Red Team ---------------------------------------------------------------------------

def load_atomic(root: Path, technique: str) -> dict:
    """atomics/<id>/<id>.yaml, the technique's definition with its tests."""
    path = root / "atomics" / technique / f"{technique}.yaml"
    if not path.is_file():
        raise OlympusError(f"no atomic tests for {technique} under {root / 'atomics'}")
    return _yaml().safe_load(path.read_text(encoding="utf-8"))


def _fill_atomic(command: str, args: dict) -> str | None:
    missing = []

    def sub(m):
        spec = args.get(m.group(1))
        if not isinstance(spec, dict) or spec.get("default") in (None, ""):
            missing.append(m.group(1))
            return m.group(0)
        return str(spec["default"])

    out = _ARG.sub(sub, command)
    return None if missing else out


def atomic_steps(root: Path, technique: str, platform: str, tests: list[int] | None = None) -> tuple[list[dict], list[str]]:
    """Steps for one technique: the first runnable test for the platform (or those numbered in `tests`)."""
    doc = load_atomic(root, technique)
    steps, notes = [], []
    for number, test in enumerate(doc.get("atomic_tests") or [], 1):
        if tests and number not in tests:
            continue
        if platform not in (test.get("supported_platforms") or []):
            continue
        ex = test.get("executor") or {}
        shell = _ATOMIC_SHELLS.get(ex.get("name"))
        label = f"{technique} test {number} ({test.get('name')})"
        if not shell or not ex.get("command"):
            notes.append(f"{label}: skipped, executor {ex.get('name')!r} is not scriptable")
            continue
        command = _fill_atomic(ex["command"], test.get("input_arguments") or {})
        if command is None:
            notes.append(f"{label}: skipped, an argument has no default")
            continue
        if "PathToAtomicsFolder" in command:
            notes.append(f"{label}: skipped, needs files from the atomics folder")
            continue
        steps.append({"technique": f"{technique} - {doc.get('display_name', '')}".rstrip(" -"),
                      "name": f"{test.get('name')} (Atomic Red Team {technique} test {number})",
                      "events": process_events(shell, command, platform),
                      "elevated": ex.get("elevation_required", False)})
        if not tests:
            break  # no explicit selection: the first runnable test is the representative one
    if not steps:
        notes.append(f"{technique}: no runnable {platform} test")
    return steps, notes


# ---- Caldera stockpile -------------------------------------------------------------------------

def load_abilities(stockpile: Path) -> dict[str, dict]:
    out = {}
    for path in sorted((stockpile / "data" / "abilities").rglob("*.yml")):
        for ab in _yaml().safe_load(path.read_text(encoding="utf-8")) or []:
            out[ab["id"]] = ab
    return out


def load_adversary(stockpile: Path, adversary_id: str) -> dict:
    path = stockpile / "data" / "adversaries" / f"{adversary_id}.yml"
    if not path.is_file():
        raise OlympusError(f"no Caldera adversary {adversary_id} under {stockpile / 'data' / 'adversaries'}")
    return _yaml().safe_load(path.read_text(encoding="utf-8"))


def default_facts(stockpile: Path) -> dict[str, str]:
    """The first value of each fact in Caldera's `basic` source that its own rules allow."""
    facts: dict[str, str] = {}
    path = stockpile / "data" / "sources" / "ed32b9c3-9593-4c33-b0db-e2007315096b.yml"
    if not path.is_file():
        return facts
    src = _yaml().safe_load(path.read_text(encoding="utf-8"))
    rules = src.get("rules") or []
    for fact in src.get("facts") or []:
        trait, value = fact["trait"], str(fact["value"])
        if trait in facts:
            continue
        allowed = [r for r in rules if r["trait"] == trait and r["action"] == "ALLOW" and re.fullmatch(r["match"], value)]
        denied = [r for r in rules if r["trait"] == trait and r["action"] == "DENY" and re.fullmatch(r["match"], value)]
        if allowed or not denied:
            facts[trait] = value
    return facts


def ability_executor(ability: dict, platform: str) -> tuple[str, str] | None:
    """(shell, command) for the ability on the platform, preferring PowerShell over cmd on Windows."""
    family = {"windows": "windows", "linux": "linux", "macos": "darwin"}[platform]
    best = None
    for names, ex in ((ability.get("platforms") or {}).get(family) or {}).items():
        for name in names.split(","):
            shell = _CALDERA_SHELLS.get(name.strip())
            if shell and ex.get("command") and (best is None or shell == "psh"):
                best = (shell, ex["command"])
    return best


def runtime_facts(platform: str, actor: str, host: str, domain: str = "", c2: str = "http://203.0.113.50:8888") -> dict[str, str]:
    """Values Caldera learns while an operation runs (from earlier abilities' parsers), picked here up front.

    Paths follow the actor's profile so later steps refer to what earlier steps created.
    """
    home = f"C:\\Users\\{actor}" if platform == "windows" else f"/home/{actor}"
    sep = "\\" if platform == "windows" else "/"
    staged = home + sep + "staged"
    return {"host.user.name": actor, "host.dir.staged": staged,
            "host.dir.compress": staged + (".zip" if platform == "windows" else ".tar.gz"),
            "host.file.path": home + sep + ("Documents\\Q2-claims-summary.docx" if platform == "windows" else "Documents/Q2-claims-summary.docx"),
            "target.org.domain": domain or "example.com", "server": c2, "paw": host.lower()}


def caldera_steps(stockpile: Path, adversary_id: str, platform: str,
                  facts: dict[str, str] | None = None) -> tuple[list[dict], list[str], dict]:
    adversary = load_adversary(stockpile, adversary_id)
    abilities = load_abilities(stockpile)
    known = dict(default_facts(stockpile))
    known.update(facts or {})
    steps, notes = [], []
    for ability_id in adversary.get("atomic_ordering") or []:
        ab = abilities.get(ability_id)
        if ab is None:
            notes.append(f"{ability_id}: skipped, not in the stockpile")
            continue
        picked = ability_executor(ab, platform)
        if picked is None:
            notes.append(f"{ab['name']}: skipped, no {platform} executor")
            continue
        shell, command = picked
        unresolved = sorted({_trait(m) for m in _ARG.findall(command) if _trait(m) not in known})
        if unresolved:
            notes.append(f"{ab['name']}: skipped, no value for fact {', '.join(unresolved)}")
            continue
        command = _ARG.sub(lambda m: known[_trait(m.group(1))], command)
        tech = ab.get("technique") or {}
        steps.append({"technique": f"{tech.get('attack_id', '')} - {tech.get('name', '')}".strip(" -"),
                      "name": f"{ab['name']} (Caldera {ab.get('tactic', '')})",
                      "events": process_events(shell, command, platform), "elevated": False})
    return steps, notes, adversary


# ---- EvidenceForge scenario --------------------------------------------------------------------

_UNITS = (("d", 86400), ("h", 3600), ("m", 60), ("s", 1))


def parse_span(text: str) -> int:
    """Seconds in an offset such as `+1h5m`, `90s` or `2h`."""
    total = 0
    for n, unit in re.findall(r"(\d+)\s*([dhms])", text):
        total += int(n) * dict(_UNITS)[unit]
    if not total:
        raise OlympusError(f"cannot read {text!r} as a time offset (use forms like +2h, 90s, 1h30m)")
    return total


def offset(seconds: int) -> str:
    out = "+"
    for unit, size in _UNITS:
        n, seconds = divmod(seconds, size)
        if n:
            out += f"{n}{unit}"
    return out if out != "+" else "+0s"


def system_of(base: dict, host: str) -> dict:
    for sysd in (base.get("environment") or {}).get("systems") or []:
        if sysd["hostname"].lower() == host.lower():
            return sysd
    raise OlympusError(f"{host} is not a system in the base scenario")


def compile_scenario(base: dict, steps: list[dict], host: str, actor: str, start: str, spacing: str,
                     name: str, description: str, keep_storyline: bool = False, source_ip: str | None = None) -> dict:
    """The base scenario with `steps` as its storyline (after the existing one when keep_storyline)."""
    system_of(base, host)
    users = {u["username"].lower() for u in (base.get("environment") or {}).get("users") or []}
    builtin = {"system", "root", "www-data"}
    if actor.lower() not in users | builtin:
        raise OlympusError(f"{actor} is not a user in the base scenario")
    out = dict(base)
    out["name"] = name
    out["description"] = description
    storyline = list(base.get("storyline") or []) if keep_storyline else []
    t, gap = parse_span(start), parse_span(spacing)
    # a session first, so the attack's processes have an owner (EvidenceForge warns about orphans)
    if platform_of(system_of(base, host)["os"]) == "windows":  # console logon; RDP needs a receiver service
        entry = {"type": "logon", "logon_type": 2, "technique": "T1078 - Valid Accounts"}
    else:
        entry = {"type": "ssh_session", **({"source_ip": source_ip} if source_ip else {}),
                 "technique": "T1021.004 - Remote Services: SSH"}
    storyline.append({"id": "atk-000", "time": offset(t), "actor": actor, "system": host,
                      "activity": f"Attacker session on {host} as {actor}", "events": [entry]})
    t += 60
    for number, step in enumerate(steps, 1):
        events = []
        for i, ev in enumerate(step["events"]):
            ev = dict(ev)
            if i == 0:
                ev["technique"] = step["technique"]
            events.append(ev)
        storyline.append({"id": f"atk-{number:03d}", "time": offset(t), "actor": actor, "system": host,
                          "activity": step["name"],
                          "event_spacing": {"mode": "automated", "min_delay": "1s", "max_delay": "4s"},
                          "events": events})
        t += gap
    out["storyline"] = storyline
    return out


def dump(scenario: dict) -> str:
    return _yaml().safe_dump(scenario, sort_keys=False, allow_unicode=True, width=120)
