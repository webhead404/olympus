"""Headless dataset generation: emulate, capture from Elasticsearch, write OTRF-style bundles."""
from __future__ import annotations

import base64
import json
import ssl
import time
import urllib.error
import urllib.request
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .core import DATASETS, STATE, OlympusError, enabled_vms, info, vagrant

WIN_ART = r"C:\AtomicRedTeam"
LINUX_ART = "/opt/AtomicRedTeam"
CALDERA_ATOMIC_PLANNER = "aaa7c857-37a0-4c4a-85f7-4e9f7f30e31a"


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def iso(ts: datetime) -> str:
    return ts.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


# ---- emulation ---------------------------------------------------------------------------------

def atomic_command(technique: str, os_name: str, tests: str | None) -> str:
    """The PowerShell that runs one technique: prereqs, execute, cleanup."""
    art = WIN_ART if os_name == "windows" else LINUX_ART
    sep = "\\" if os_name == "windows" else "/"
    sel = f" -TestNumbers {tests}" if tests else ""
    base = f"Invoke-AtomicTest {technique}{sel} -PathToAtomicsFolder '{art}{sep}atomics'"
    return "; ".join([
        f"Import-Module '{art}{sep}invoke-atomicredteam{sep}Invoke-AtomicRedTeam.psd1' -Force",
        f"{base} -GetPrereqs",
        f"{base}",
        "Start-Sleep -Seconds 5",
        f"{base} -Cleanup",
    ])


def run_atomic(vm_name: str, os_name: str, technique: str, tests: str | None) -> int:
    cmd = atomic_command(technique, os_name, tests)
    if os_name == "windows":
        args = ["winrm", vm_name, "--elevated", "--shell", "powershell", "--command", cmd]
    else:
        args = ["ssh", vm_name, "--command", f"sudo pwsh -NoProfile -Command \"{cmd}\""]
    return vagrant(args, check=False).returncode


# ---- Elasticsearch -----------------------------------------------------------------------------

class Elastic:
    def __init__(self, ip: str, share_port: int, password: str):
        self.base = f"https://{ip}:9200"
        ca = STATE / "elastic-ca.crt"
        # Always refresh: a rebuilt lab mints a new CA, and a stale cached copy fails verification.
        # The cache only covers the share being briefly unreachable.
        try:
            with urllib.request.urlopen(f"http://{ip}:{share_port}/ca.crt", timeout=15) as r:
                ca.write_bytes(r.read())
        except (urllib.error.URLError, OSError) as e:
            if not ca.exists():
                raise OlympusError(f"cannot fetch the lab CA from elastomic ({e}); is the lab up?") from e
        self.ctx = ssl.create_default_context(cafile=str(ca))
        self.auth = "Basic " + base64.b64encode(f"elastic:{password}".encode()).decode()

    def call(self, method: str, path: str, body: dict | None = None) -> dict:
        req = urllib.request.Request(self.base + path, method=method,
                                     data=json.dumps(body).encode() if body is not None else None,
                                     headers={"Authorization": self.auth, "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, context=self.ctx, timeout=60) as r:
                return json.loads(r.read() or b"{}")
        except urllib.error.HTTPError as e:
            raise OlympusError(f"Elasticsearch {method} {path}: {e.code} {e.read()[:300]!r}") from e


def bulk(es: Elastic, lines: list[str]) -> tuple[int, list[str]]:
    """Send NDJSON bulk lines; return (documents indexed, first few error reasons)."""
    req = urllib.request.Request(es.base + "/_bulk", method="POST", data=("\n".join(lines) + "\n").encode(),
                                 headers={"Authorization": es.auth, "Content-Type": "application/x-ndjson"})
    try:
        with urllib.request.urlopen(req, context=es.ctx, timeout=300) as r:
            res = json.loads(r.read())
    except urllib.error.HTTPError as e:
        raise OlympusError(f"Elasticsearch POST /_bulk: {e.code} {e.read()[:300]!r}") from e
    results = [next(iter(item.values())) for item in res["items"]]  # create / index / update, one key each
    errors = [f"{r.get('status')} {json.dumps(r['error'])[:200]}" for r in results if r.get("error")]
    return len(res["items"]) - len(errors), errors[:3]


def capture_query(hostname: str, start: datetime, end: datetime) -> dict:
    return {
        "bool": {
            "filter": [
                {"range": {"@timestamp": {"gte": iso(start), "lte": iso(end)}}},
                {"term": {"host.name": hostname.lower()}},
            ],
            # The agent's own logs/metrics are noise in an attack dataset.
            "must_not": [{"prefix": {"data_stream.dataset": "elastic_agent"}}],
        }
    }


def capture(es: Elastic, query: dict, out: Path, page: int = 5000) -> int:
    pit = es.call("POST", "/logs-*/_pit?keep_alive=2m")["id"]
    count, after = 0, None
    try:
        with out.open("w", encoding="utf-8", newline="\n") as fh:
            while True:
                body = {"size": page, "query": query, "pit": {"id": pit, "keep_alive": "2m"},
                        "sort": [{"@timestamp": "asc"}, {"_shard_doc": "asc"}]}
                if after:
                    body["search_after"] = after
                res = es.call("POST", "/_search", body)
                pit = res.get("pit_id", pit)
                hits = res["hits"]["hits"]
                if not hits:
                    break
                for h in hits:
                    fh.write(json.dumps(h["_source"], separators=(",", ":")) + "\n")
                count += len(hits)
                after = hits[-1]["sort"]
    finally:
        try:
            es.call("DELETE", "/_pit", {"id": pit})
        except OlympusError:
            pass
    return count


# ---- OTRF-style metadata -----------------------------------------------------------------------

def attack_mapping(technique: str) -> dict:
    tech, _, sub = technique.upper().partition(".")
    return {"technique": tech, "sub-technique": sub or None, "tactics": []}


def _yaml(value, indent: int = 0) -> str:
    """Tiny YAML emitter for the metadata shape (dicts, lists, scalars) — avoids a PyYAML dependency."""
    pad = "  " * indent
    if isinstance(value, dict):
        lines = []
        for k, v in value.items():
            if isinstance(v, (dict, list)) and v:
                lines.append(f"{pad}{k}:\n{_yaml(v, indent + 1)}")
            else:
                lines.append(f"{pad}{k}: {_scalar(v)}")
        return "\n".join(lines)
    if isinstance(value, list):
        lines = []
        for item in value:
            if isinstance(item, dict) and item:
                body = _yaml(item, indent + 1).lstrip()
                lines.append(f"{pad}- {body}")
            else:
                lines.append(f"{pad}- {_scalar(item)}")
        return "\n".join(lines)
    return pad + _scalar(value)


def _scalar(v) -> str:
    if v is None:
        return "null"
    if v is True or v is False:
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return str(v)
    if isinstance(v, (list, dict)):
        return "[]" if isinstance(v, list) else "{}"
    return json.dumps(str(v))  # JSON strings are valid YAML scalars


def metadata(title: str, techniques: list[str], platform: str, scenario: str, tool: dict,
             created: datetime, description: str) -> dict:
    return {
        "title": title,
        "id": f"SDOLY-{uuid.uuid4().hex[:12]}",
        "type": "atomic" if len(techniques) <= 1 else "compound",
        "contributors": ["Olympus dataset runner"],
        "creation_date": created.strftime("%Y/%m/%d"),
        "modification_date": created.strftime("%Y/%m/%d"),
        "platform": [platform],
        "description": description,
        "attack_mappings": [attack_mapping(t) for t in techniques],
        "notebooks": [],
        "tags": ["olympus", scenario],
        "simulation": {
            "environment": f"Olympus lab ({scenario})",
            "tools": [tool],
            "permissions_required": ["Administrator" if platform == "Windows" else "root"],
            "adversary_view": "",
        },
        "datasets": [{"type": "Host", "link": "events.json"}],
        "references": ["https://github.com/OTRF/Security-Datasets"],
    }


def write_bundle(root: Path, meta: dict, execution: dict) -> None:
    with (root / "metadata.yaml").open("w", encoding="utf-8", newline="\n") as fh:
        fh.write(_yaml(meta) + "\n")
    with (root / "execution.json").open("w", encoding="utf-8", newline="\n") as fh:
        fh.write(json.dumps(execution, indent=2) + "\n")


# ---- runners -----------------------------------------------------------------------------------

def run_atomic_dataset(cfg: dict, secrets: dict, techniques: list[str], hosts: list[str],
                       tests: str | None, pre: int, post: int, lag: int) -> list[Path]:
    vms = enabled_vms(cfg)
    es = Elastic(vms["elastomic"]["ip"], cfg["detect"]["share_port"], secrets["elastic_password"])
    scenario = (cfg.get("scenario") or {}).get("name") or "baseline"
    written = []
    for host in hosts:
        vm = vms.get(host)
        if not vm:
            raise OlympusError(f"host {host} is not enabled in this lab")
        os_name = vm["os"]
        for technique in techniques:
            info(f"{technique} on {host}")
            start = utcnow()
            rc = run_atomic(host, os_name, technique, tests)
            end = utcnow()
            info(f"waiting {lag}s for ingestion")
            time.sleep(lag)
            stamp = start.strftime("%Y%m%dT%H%M%SZ")
            root = DATASETS / "out" / scenario / technique / f"{host}-{stamp}"
            root.mkdir(parents=True, exist_ok=True)
            query = capture_query(vm["hostname"], start - timedelta(seconds=pre), end + timedelta(seconds=post))
            n = capture(es, query, root / "events.json")
            platform = "Windows" if os_name == "windows" else "Linux"
            meta = metadata(f"Atomic Red Team {technique} on {platform}", [technique], platform, scenario,
                            {"type": "Atomic Red Team", "name": "Invoke-AtomicTest", "module": technique,
                             "script": atomic_command(technique, os_name, tests)},
                            start, f"Telemetry captured by Elastic {cfg['versions']['elastic']} while "
                                   f"Invoke-AtomicTest {technique} ran on {host}.")
            write_bundle(root, meta, {"host": host, "technique": technique, "tests": tests,
                                      "start": iso(start), "end": iso(end), "exit_code": rc,
                                      "events": n, "query": query})
            info(f"{n} events -> {root}")
            written.append(root)
    return written


def _caldera(url: str, key: str, method: str, path: str, body: dict | None = None):
    req = urllib.request.Request(url + path, method=method,
                                 data=json.dumps(body).encode() if body is not None else None,
                                 headers={"KEY": key, "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.loads(r.read() or b"null")
    except urllib.error.URLError as e:
        raise OlympusError(f"Caldera {method} {path}: {e}") from e


def run_caldera_dataset(cfg: dict, secrets: dict, adversary: str, timeout: int,
                        pre: int, post: int, lag: int) -> Path:
    vms = enabled_vms(cfg)
    if "redops" not in vms:
        raise OlympusError("Caldera datasets need the redops VM (use the caldera-adversary scenario)")
    url, key = f"http://{vms['redops']['ip']}:8888", secrets["caldera_api_key_red"]
    scenario = (cfg.get("scenario") or {}).get("name") or "caldera"
    start = utcnow()
    op = _caldera(url, key, "POST", "/api/v2/operations", {
        "name": f"olympus-{start.strftime('%Y%m%dT%H%M%SZ')}", "adversary": {"adversary_id": adversary},
        "group": "red", "planner": {"id": CALDERA_ATOMIC_PLANNER}, "auto_close": True, "state": "running"})
    info(f"Caldera operation {op['id']} started")
    deadline = time.time() + timeout
    while True:
        op = _caldera(url, key, "GET", f"/api/v2/operations/{op['id']}")
        if op["state"] in ("finished", "out_of_time", "cleanup"):
            break
        if time.time() > deadline:
            # Long adversaries (each ability waits for an agent beacon) can outlast the limit. Stop
            # the operation and keep what it produced rather than throwing the telemetry away.
            info(f"operation {op['id']} still {op['state']} after {timeout}s; stopping it and capturing")
            _caldera(url, key, "PATCH", f"/api/v2/operations/{op['id']}", {"state": "finished"})
            op = _caldera(url, key, "GET", f"/api/v2/operations/{op['id']}")
            break
        time.sleep(15)
    end = utcnow()
    time.sleep(lag)
    techniques = sorted({link["ability"]["technique_id"] for link in op.get("chain", [])
                         if link.get("ability", {}).get("technique_id")})
    es = Elastic(vms["elastomic"]["ip"], cfg["detect"]["share_port"], secrets["elastic_password"])
    root = DATASETS / "out" / scenario / f"caldera-{adversary[:8]}" / start.strftime("%Y%m%dT%H%M%SZ")
    root.mkdir(parents=True, exist_ok=True)
    victims = [v["hostname"] for n, v in vms.items() if n not in ("elastomic", "redops")]
    query = capture_query(victims[0], start - timedelta(seconds=pre), end + timedelta(seconds=post))
    query["bool"]["filter"][1] = {"terms": {"host.name": [h.lower() for h in victims]}}
    n = capture(es, query, root / "events.json")
    meta = metadata(f"Caldera adversary {op['adversary'].get('name', adversary)}", techniques,
                    "Windows" if any(v["os"] == "windows" for v in vms.values()) else "Linux", scenario,
                    {"type": "C2", "name": "MITRE Caldera", "module": adversary, "script": ""}, start,
                    f"Telemetry from Caldera operation {op['id']} ({len(op.get('chain', []))} links).")
    write_bundle(root, meta, {"operation": op["id"], "adversary": adversary, "state": op["state"],
                              "start": iso(start), "end": iso(end), "events": n, "techniques": techniques,
                              "query": query})
    info(f"{n} events -> {root}")
    return root
