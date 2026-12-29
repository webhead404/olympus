"""Shared plumbing: repo paths, the resolved config, secrets, and running Vagrant/Packer.

Standard library only, so the CLI runs on any host with Python 3.9+ and nothing to pip install.
"""
from __future__ import annotations

import json
import os
import platform
import re
import shutil
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
DEPLOY = REPO / "deploy"
STATE = DEPLOY / ".state"
SCENARIOS = REPO / "scenarios"
PACKER = REPO / "packer"
ANSIBLE = REPO / "ansible"
DATASETS = REPO / "datasets"


class OlympusError(RuntimeError):
    """A user-facing failure: printed without a traceback."""


def info(msg: str) -> None:
    print(f"[olympus] {msg}", file=sys.stderr)


def host_os() -> str:
    s = platform.system()
    return {"Darwin": "macos", "Windows": "windows"}.get(s, "linux")


def host_arch() -> str:
    m = platform.machine().lower()
    return "arm64" if m in ("arm64", "aarch64") else "amd64"


def which(name: str) -> str | None:
    return shutil.which(name)


def run(cmd: list[str], cwd: Path | None = None, env: dict | None = None, check: bool = True,
        capture: bool = False) -> subprocess.CompletedProcess:
    full_env = {**os.environ, **(env or {})}
    info("$ " + " ".join(cmd))
    try:
        return subprocess.run(cmd, cwd=cwd, env=full_env, check=check, text=True,
                              capture_output=capture)
    except FileNotFoundError as e:
        raise OlympusError(f"{cmd[0]} not found on PATH — run `olympus prereqs`") from e
    except subprocess.CalledProcessError as e:
        if capture:
            sys.stderr.write((e.stdout or "") + (e.stderr or ""))
        raise OlympusError(f"command failed ({e.returncode}): {' '.join(cmd)}") from e


def vagrant(args: list[str], scenario: str | None = None, check: bool = True,
            capture: bool = False, extra_env: dict | None = None) -> subprocess.CompletedProcess:
    env = dict(extra_env or {})
    if scenario:
        env["OLYMPUS_SCENARIO"] = scenario
    return run(["vagrant", *args], cwd=DEPLOY, env=env, check=check, capture=capture)


# ---- scenarios ---------------------------------------------------------------------------------

_SCALAR = re.compile(r"^(?P<key>[A-Za-z_]+):\s*(?P<value>.*?)\s*$")


def scenario_summary(path: Path) -> dict:
    """Top-level scalar/inline-list keys of a scenario file, without a YAML dependency."""
    out: dict = {"file": path.name}
    for line in path.read_text(encoding="utf-8").splitlines():
        m = _SCALAR.match(line)
        if not m or line.startswith((" ", "\t")):
            continue
        key, value = m["key"], m["value"]
        if value.startswith("[") and value.endswith("]"):
            out[key] = [v.strip() for v in value[1:-1].split(",") if v.strip()]
        elif value:
            out[key] = value.strip("'\"")
    return out


def list_scenarios() -> list[dict]:
    return [scenario_summary(p) for p in sorted(SCENARIOS.glob("*.yml"))]


# ---- resolved config + secrets -----------------------------------------------------------------

def resolve(scenario: str | None = None) -> dict:
    """Have the Vagrantfile (the single resolver) merge config + scenario, then read the result."""
    vagrant(["status", "--machine-readable"], scenario=scenario, capture=True)
    path = STATE / "resolved.json"
    if not path.exists():
        raise OlympusError(f"{path} was not written — is deploy/Vagrantfile intact?")
    return json.loads(path.read_text(encoding="utf-8"))


def parse_states(output: str) -> dict:
    """VM name -> state from `vagrant status --machine-readable`, in lab order."""
    rows = (line.split(",", 3) for line in output.splitlines())
    return {r[1]: r[3].strip() for r in rows if len(r) == 4 and r[2] == "state" and r[1]}


def vm_states(scenario: str | None = None, extra_env: dict | None = None) -> dict:
    res = vagrant(["status", "--machine-readable"], scenario=scenario, check=False, capture=True,
                  extra_env=extra_env)
    if res.returncode:
        raise OlympusError("Vagrant could not report the VMs: " + (res.stderr or res.stdout).strip()[-600:])
    return parse_states(res.stdout)


def load_resolved() -> dict:
    path = STATE / "resolved.json"
    if not path.exists():
        raise OlympusError("no deploy/.state/resolved.json yet — run `olympus up` (or `olympus status`) first")
    return json.loads(path.read_text(encoding="utf-8"))


def load_secrets() -> dict:
    path = STATE / "secrets.json"
    if not path.exists():
        raise OlympusError("no deploy/.state/secrets.json yet — it is generated on the first `olympus up`")
    return json.loads(path.read_text(encoding="utf-8"))


def enabled_vms(cfg: dict) -> dict:
    return {n: v for n, v in cfg.get("vms", {}).items() if v.get("enabled")}


def render_inventory(cfg: dict) -> dict:
    """An Ansible inventory (as a dict; JSON is valid YAML) for a resolved config — no secrets."""
    groups: dict = {"detect": {"hosts": {}}, "victims": {"hosts": {}}, "attack": {"hosts": {}}}
    facts = {k: cfg.get(k) for k in ("lab", "versions", "sources", "detect", "vars", "scenario")}
    elastomic = cfg["vms"].get("elastomic", {})
    facts.update({
        "elastomic_ip": elastomic.get("ip"),
        "elastomic_enabled": bool(elastomic.get("enabled")),
        "redops_ip": cfg["vms"].get("redops", {}).get("ip"),
        "hosts": {n: {"ip": v["ip"], "hostname": v["hostname"], "os": v["os"]}
                  for n, v in enabled_vms(cfg).items()},
    })
    for name, vm in enabled_vms(cfg).items():
        group = "detect" if name == "elastomic" else "attack" if name == "redops" else "victims"
        host = {"ansible_host": vm["ip"], "olympus_vm": name}
        if vm["os"] == "windows":
            host.update({"ansible_connection": "winrm", "ansible_winrm_transport": "ntlm",
                         "ansible_port": 5985, "olympus_modules": vm.get("modules", [])})
        else:
            host["olympus_roles"] = vm.get("roles", [])
        groups[group]["hosts"][name] = host
    return {"all": {"vars": {"ansible_user": "vagrant", "ansible_become": True, "olympus": facts},
                    "children": {g: v for g, v in groups.items() if v["hosts"]}}}
