"""Prototype: mirror Elastic Defend (endpoint.events.*) documents from EvidenceForge eCAR output.

EvidenceForge's EDR source is eCAR. This maps eCAR rows (Windows hosts) onto the ECS documents that
Elastic Defend writes, so synthetic bundles can be loaded into the lab's Elasticsearch next to real
Defend data. What eCAR doesn't carry (hashes, code signatures, token and session detail) is left out
rather than invented; `compare` reports the gap against real Defend documents.
"""
from __future__ import annotations

import base64
import hashlib
import json
import re
import uuid
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Iterable, Iterator

NAMESPACE = uuid.UUID("6f1d3a52-0b7e-4c0e-9d52-0a1b2c3d4e5f")  # fixed: same input, same IDs
SOURCE_LABEL = "evidenceforge-ecar"  # on every mirrored document, so it can be told from real Defend data
NAMESPACE_DEFAULT = "evidenceforge"  # own data stream namespace: same Defend mappings, kept apart from real data
WIN_PATH = re.compile(r"^[A-Za-z]:\\")
SYSTEM_ACCOUNTS = {"SYSTEM": "S-1-5-18", "LOCAL SERVICE": "S-1-5-19", "NETWORK SERVICE": "S-1-5-20"}

# eCAR file action -> (Defend event.action, event.type)
FILE_ACTIONS = {"CREATE": ("creation", "creation"), "WRITE": ("modification", "change"),
                "OPEN": ("open", "access")}
LOGON_CODES = {"LOGIN": ("log_on", "4624", "start"), "LOGOUT": ("log_off", "4634", "end")}


def _b64(data: bytes, n: int = 22) -> str:
    return base64.b64encode(data).decode().rstrip("=")[:n]


def entity_id(host_id: str, process_uuid: str) -> str:
    return _b64(hashlib.sha256(f"{host_id}/{process_uuid}".encode()).digest())


def split_args(command_line: str) -> list[str]:
    return [a.strip('"') for a in re.findall(r'"[^"]*"|\S+', command_line or "")]


def iso(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


class Host:
    """Per-host state: identity plus the process table eCAR needs to resolve parents."""

    def __init__(self, name: str, domain: str):
        self.name, self.domain = name, domain
        self.id = str(uuid.uuid5(NAMESPACE, name.lower()))
        self.agent_id = str(uuid.uuid5(NAMESPACE, "agent/" + name.lower()))
        self.procs: dict[str, dict] = {}

    def user(self, principal: str | None) -> dict:
        if not principal:
            return {}
        if principal.upper() in SYSTEM_ACCOUNTS:
            return {"name": principal.upper() if principal.upper() == "SYSTEM" else principal.title(),
                    "domain": "NT AUTHORITY", "id": SYSTEM_ACCOUNTS[principal.upper()]}
        return {"name": principal, "domain": self.domain}

    def entity(self, process_uuid: str) -> str:
        return entity_id(self.id, process_uuid)

    def ancestry(self, process_uuid: str, limit: int = 20) -> list[str]:
        out, cur = [], self.procs.get(process_uuid, {}).get("parent")
        while cur and len(out) < limit:
            out.append(self.entity(cur))
            cur = self.procs.get(cur, {}).get("parent")
        return out


class Converter:
    def __init__(self, rebase_to: datetime | None = None, namespace: str = NAMESPACE_DEFAULT):
        self.hosts: dict[str, Host] = {}
        self.rebase_to, self.namespace = rebase_to, namespace
        self.offset_ms = 0
        self.skipped: Counter = Counter()

    # -- loading -------------------------------------------------------------------------------
    @staticmethod
    def read_bundle(data_dir: Path) -> Iterator[tuple[str, str, dict]]:
        """Yield (hostname, domain, eCAR row) for each host directory that has ecar.json."""
        for f in sorted(Path(data_dir).glob("*/ecar.json")):
            fqdn = f.parent.name
            name, _, dns_domain = fqdn.partition(".")
            domain = (dns_domain.split(".")[0] if dns_domain else name).upper()
            with f.open(encoding="utf-8") as fh:
                for line in fh:
                    if line.strip():
                        yield name, domain, json.loads(line)

    def convert_bundle(self, data_dir: Path) -> Iterator[tuple[str, dict]]:
        rows = sorted(self.read_bundle(data_dir), key=lambda t: t[2]["timestamp_ms"])
        if self.rebase_to and rows:
            self.offset_ms = int(self.rebase_to.timestamp() * 1000) - rows[0][2]["timestamp_ms"]
        for host, domain, r in rows:
            h = self.hosts.setdefault(host, Host(host, domain))
            if r["object"] == "PROCESS" and r["action"] == "CREATE":
                self._learn(h, r)
        for host, _domain, r in rows:
            yield from self.convert(self.hosts[host], r)

    # -- mapping -------------------------------------------------------------------------------
    @staticmethod
    def _learn(h: Host, r: dict) -> None:
        p = r["properties"]
        h.procs[r["objectID"]] = {"pid": r.get("pid"), "image": p.get("image_path"), "cmd": p.get("command_line"),
                                  "parent": p.get("source_process_uuid"), "principal": r.get("principal"),
                                  "parent_image": p.get("parent_image_path"), "ppid": r.get("ppid")}

    def _process(self, h: Host, uid: str | None, r: dict, p: dict, full: bool = False) -> dict:
        """The `process` object for the acting process, from the table with the row as a fallback.
        Defend carries the command line only on process events, so `full` is for those."""
        info = h.procs.get(uid or "", {})
        image = info.get("image") or p.get("image_path") or ""
        cmd = info.get("cmd") or p.get("command_line") or ""
        out = {"pid": info.get("pid") or r.get("pid"), "executable": image,
               "name": image.rsplit("\\", 1)[-1] if image else None}
        if r.get("tid") and not full:
            out["thread"] = {"id": r["tid"]}
        if cmd and full:
            args = split_args(cmd)
            out.update(command_line=cmd, args=args, args_count=len(args))
        if uid:
            out["entity_id"] = h.entity(uid)
        return {k: v for k, v in out.items() if v not in (None, "")}

    def _doc(self, h: Host, r: dict, dataset: str, category: list[str], types: list[str], actions: list[str],
             outcome: str, message: str, principal: str | None) -> dict:
        ms = r["timestamp_ms"] + self.offset_ms
        seed = hashlib.sha256(r["id"].encode()).digest()
        doc = {
            "@timestamp": iso(ms), "message": message,
            "data_stream": {"type": "logs", "dataset": dataset, "namespace": self.namespace},
            "ecs": {"version": "8.11.0"},
            "labels": {"olympus_source": SOURCE_LABEL},
            "elastic": {"agent": {"id": h.agent_id}},
            "host": {"name": h.name.lower(), "hostname": h.name.lower(), "id": h.id, "os": {"type": "windows", "family": "windows"}},
            "event": {"kind": "event", "module": "endpoint", "dataset": dataset, "category": category,
                      "type": types, "action": actions, "outcome": outcome, "created": iso(ms),
                      "id": _b64(seed, 24), "agent_id_status": "verified"},
        }
        user = h.user(principal)
        if user:
            doc["user"] = user
        return doc

    def convert(self, h: Host, r: dict) -> Iterator[tuple[str, dict]]:
        obj, act, p = r["object"], r["action"], r.get("properties", {})
        image = p.get("image_path", "")
        if image and not WIN_PATH.match(image) and obj != "USER_SESSION":
            self.skipped["non-windows host data"] += 1
            return
        actor = r.get("actorID") or (r["objectID"] if obj == "PROCESS" else None)
        who = r.get("principal")

        if obj == "PROCESS" and act in ("CREATE", "TERMINATE"):
            start = act == "CREATE"
            info = h.procs.get(r["objectID"], {})
            doc = self._doc(h, r, "endpoint.events.process", ["process"], ["start" if start else "end"],
                            ["start" if start else "end"], "unknown", "Endpoint process event", who)
            proc = self._process(h, r["objectID"], r, p, full=True)
            if start:
                parent_uid = p.get("source_process_uuid")
                parent = {"pid": r.get("ppid"), "executable": p.get("parent_image_path")}
                if parent_uid:
                    parent["entity_id"] = h.entity(parent_uid)
                    pinfo = h.procs.get(parent_uid, {})
                    if pinfo.get("cmd"):
                        parent["command_line"] = pinfo["cmd"]
                        parent["args"] = split_args(pinfo["cmd"])
                        parent["args_count"] = len(parent["args"])
                    parent["executable"] = pinfo.get("image") or parent["executable"]
                if parent.get("executable"):
                    parent["name"] = parent["executable"].rsplit("\\", 1)[-1]
                proc["parent"] = {k: v for k, v in parent.items() if v not in (None, "")}
                anc = h.ancestry(r["objectID"])
                if anc:
                    proc.setdefault("Ext", {})["ancestry"] = anc
            if p.get("logon_id"):
                proc.setdefault("Ext", {})["authentication_id"] = p["logon_id"]
            doc["process"] = proc
            yield "endpoint.events.process", doc
            return
        if obj == "FLOW" and act == "CONNECT":
            outbound = p.get("direction", "OUTBOUND").upper() == "OUTBOUND"
            doc = self._doc(h, r, "endpoint.events.network", ["network"], ["start"],
                            ["connection_attempted" if outbound else "connection_accepted"],
                            "unknown" if outbound else "success", "Endpoint network event", who)
            doc["process"] = self._process(h, actor, r, p)
            doc["source"] = {"ip": p["src_ip"], "address": p["src_ip"]}
            doc["destination"] = {"ip": p["dst_ip"], "address": p["dst_ip"]}
            for side, key in (("source", "src_port"), ("destination", "dst_port")):
                if p.get(key):
                    doc[side]["port"] = int(p[key])
            proto = (p.get("protocol") or "").lower()
            doc["network"] = {"transport": proto, "type": "ipv6" if ":" in p["src_ip"] else "ipv4",
                              "direction": "egress" if outbound else "ingress"}
            yield "endpoint.events.network", doc
            return
        if obj == "FILE" and act in FILE_ACTIONS:
            action, etype = FILE_ACTIONS[act]
            path = p.get("file_path", "")
            name = path.rsplit("\\", 1)[-1]
            doc = self._doc(h, r, "endpoint.events.file", ["file"], [etype], [action],
                            "success" if act == "OPEN" else "unknown", "Endpoint file event", who)
            proc = self._process(h, actor, r, p)
            if r.get("ppid"):
                proc["parent"] = {"pid": r["ppid"]}
            doc["process"] = proc
            doc["Effective_process"] = {k: proc[k] for k in ("name", "pid", "entity_id", "executable") if k in proc}
            doc["file"] = {"path": path, "name": name, "extension": name.rsplit(".", 1)[-1] if "." in name else None}
            doc["file"] = {k: v for k, v in doc["file"].items() if v}
            yield "endpoint.events.file", doc
            return
        if obj == "REGISTRY" and act == "MODIFY":
            key_path = p.get("registry_key", "")
            hive, _, rest = key_path.partition("\\")
            key, _, value_name = rest.rpartition("\\")
            doc = self._doc(h, r, "endpoint.events.registry", ["registry"], ["change"], ["modification"],
                            "unknown", "Endpoint registry event", who)
            doc["process"] = self._process(h, actor, r, p)
            doc["registry"] = {"hive": hive, "path": key_path, "key": key, "value": value_name,
                               "data": {"strings": [p["registry_value"]]} if p.get("registry_value") else None}
            doc["registry"] = {k: v for k, v in doc["registry"].items() if v}
            yield "endpoint.events.registry", doc
            return
        if obj == "MODULE" and act == "LOAD":
            dll = p.get("file_path", "")
            doc = self._doc(h, r, "endpoint.events.library", ["library"], ["start"], ["load"], "success",
                            "Endpoint DLL load event", who)
            doc["process"] = self._process(h, actor, r, p)
            doc["dll"] = {"path": dll, "name": dll.rsplit("\\", 1)[-1]}
            yield "endpoint.events.library", doc
            return
        if obj == "USER_SESSION" and act in LOGON_CODES:
            action, code, etype = LOGON_CODES[act]
            ok = p.get("outcome", "success") != "failure"
            doc = self._doc(h, r, "endpoint.events.security", ["authentication", "session"], [etype], [action],
                            "success" if ok else "failure", "Endpoint security event", who)
            doc["event"]["code"] = "4624" if act == "LOGIN" and ok else ("4625" if act == "LOGIN" else code)
            doc["event"]["provider"] = "Microsoft-Windows-Security-Auditing"
            if p.get("logon_id"):
                doc["process"] = {"Ext": {"authentication_id": p["logon_id"]}}
            if p.get("src_ip"):
                doc["source"] = {"ip": p["src_ip"]}
            yield "endpoint.events.security", doc
            return
        self.skipped[f"{obj} {act}"] += 1


def convert_bundle(data_dir: Path, rebase_to: datetime | None = None,
                   namespace: str = NAMESPACE_DEFAULT, info: dict | None = None) -> tuple[list[tuple[str, dict]], Counter]:
    """`info`, when given, receives offset_ms: how far the timestamps were shifted (0 without a rebase)."""
    c = Converter(rebase_to, namespace)
    docs = list(c.convert_bundle(data_dir))
    if info is not None:
        info["offset_ms"] = c.offset_ms
    return docs, c.skipped


def write_ndjson(docs: Iterable[tuple[str, dict]], out_dir: Path) -> dict[str, int]:
    """One NDJSON file per data stream, in bulk-API form (action line + document)."""
    out_dir.mkdir(parents=True, exist_ok=True)
    counts: dict[str, int] = defaultdict(int)
    files: dict[str, object] = {}
    try:
        for dataset, doc in docs:
            fh = files.get(dataset) or files.setdefault(
                dataset, (out_dir / f"{dataset}.ndjson").open("w", encoding="utf-8", newline="\n"))
            fh.write(json.dumps({"create": {"_index": f"logs-{dataset}-{doc['data_stream']['namespace']}"}}) + "\n")
            fh.write(json.dumps(doc, separators=(",", ":")) + "\n")
            counts[dataset] += 1
    finally:
        for fh in files.values():
            fh.close()
    return dict(counts)


# ---- comparison with real Defend documents -----------------------------------------------------

# Fields the Elastic Agent and Fleet add around every document; not endpoint behavior.
_PLUMBING = ("agent.", "ecs.", "elastic_agent", "elastic.", "Endpoint.", "host.os", "host.ip", "host.mac",
             "host.architecture", "host.hostname", "host.id", "host.name", "data_stream.", "event.ingested",
             "event.sequence", "event.agent_id_status", "event.created", "event.id", "event.module",
             "event.kind", "event.dataset", "@timestamp", "message", "input.", "tags", "labels.")


def flatten(d: dict, prefix: str = "") -> Iterator[str]:
    for k, v in d.items():
        if isinstance(v, dict):
            yield from flatten(v, f"{prefix}{k}.")
        else:
            yield prefix + k


def field_sets(docs: Iterable[dict]) -> dict[str, Counter]:
    out: dict[str, Counter] = defaultdict(Counter)
    for d in docs:
        ds = d.get("data_stream", {}).get("dataset", "")
        if ds.startswith("endpoint.events."):
            out[ds].update(f for f in set(flatten(d)) if not f.startswith(_PLUMBING))
            out[ds]["#docs"] += 1
    return out


def compare(converted: Iterable[dict], real: Iterable[dict], min_share: float = 0.2) -> dict[str, dict]:
    """Per data stream: real fields (in at least min_share of real docs) that the mirror lacks, and
    mirror fields real Defend never emitted."""
    mine, ref = field_sets(converted), field_sets(real)
    report = {}
    for ds in sorted(set(mine) | set(ref)):
        m, r = mine.get(ds, Counter()), ref.get(ds, Counter())
        rn, mn = r.get("#docs", 0), m.get("#docs", 0)
        common = [f for f in r if f != "#docs" and rn and r[f] / rn >= min_share]
        missing = sorted(f for f in common if f not in m)
        report[ds] = {"real_docs": rn, "mirror_docs": mn,
                      "covered": len(common) - len(missing), "common_real_fields": len(common),
                      "missing": missing,
                      "extra": sorted(f for f in m if f != "#docs" and f not in r)}
    return report


# ---- loading into Elasticsearch ----------------------------------------------------------------

def ingest(es, out_dir: Path, namespace: str = NAMESPACE_DEFAULT, chunk: int = 5000) -> tuple[dict[str, int], list[str]]:
    """Bulk-load the NDJSON files written by write_ndjson. Returns per-stream counts and sample errors."""
    from .dataset import bulk
    done: dict[str, int] = {}
    errors: list[str] = []
    for f in sorted(Path(out_dir).glob("endpoint.events.*.ndjson")):
        buf: list[str] = []
        n = 0
        with f.open(encoding="utf-8") as fh:
            for line in fh:
                buf.append(line.rstrip("\n"))
                if len(buf) >= chunk * 2:
                    ok, errs = bulk(es, buf)
                    n, errors, buf = n + ok, errors + errs, []
        if buf:
            ok, errs = bulk(es, buf)
            n, errors = n + ok, errors + errs
        done[f.stem] = n
    es.call("POST", f"/logs-endpoint.events.*-{namespace}/_refresh")
    return done, errors[:5]


def purge(es, namespace: str = NAMESPACE_DEFAULT) -> int:
    """Delete the mirrored data streams. Real Defend data lives in other namespaces and is untouched."""
    if namespace == "default":
        raise ValueError("refusing to purge the default namespace: that is where real Defend data goes")
    gone = 0
    for name in (d["name"] for d in es.call("GET", f"/_data_stream/logs-endpoint.events.*-{namespace}")
                 .get("data_streams", [])):
        es.call("DELETE", f"/_data_stream/{name}")
        gone += 1
    return gone
