"""Link EvidenceForge's ground truth to the documents loaded into Elasticsearch.

EvidenceForge writes, for every storyline occurrence, which records each source is expected to contain
(`source_expectations`), described with the source's own field names (Zeek `uid`, ASA `msg_id`, Sysmon
`EventID`/`ProcessId`, eCAR `object`/`action`, ...). This module turns each of those selectors into an
Elasticsearch query against the documents loaded by `dataset forge` and `dataset defend`, and records what
it finds:

* an answer-key index, `olympus-groundtruth-<namespace>`, with one document per occurrence (storyline,
  activity, outcome, and per source: found, missing, absent as expected, ...), so "what was the attack and
  did each sensor see it" is a query;
* labels on the matching log documents (`labels.evidenceforge_*`), so an analyst can filter attack events
  from background. Elastic Defend's index template is `dynamic: false`, so on those documents the labels
  are kept in `_source` but cannot be searched; use the answer key for them.

Everything not linked is background: EvidenceForge only labels the storyline and red-herring occurrences.
"""
from __future__ import annotations

import json
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .core import OlympusError
from .defend import Host

NAMESPACE_DEFAULT = "evidenceforge"
WINDOW_SECONDS = 120  # either side of the expected time, on top of the expectation's own tolerance

_COMMON = {"src_ip": "source.ip", "src_port": "source.port", "dst_ip": "destination.ip", "dst_port": "destination.port"}

# format -> (index pattern, {selector key: [ECS fields]}).  "A|B" selector keys alias several names.
SOURCES: dict[str, tuple[str, dict[str, list[str]]]] = {
    "zeek_conn": ("logs-zeek.connection-{ns}", {"uid": ["zeek.session_id"]}),
    "zeek_http": ("logs-zeek.http-{ns}", {"uid": ["zeek.session_id"], "trans_depth": ["zeek.http.trans_depth"]}),
    "zeek_ssl": ("logs-zeek.ssl-{ns}", {"uid": ["zeek.session_id"]}),
    "zeek_dns": ("logs-zeek.dns-{ns}", {"uid": ["zeek.session_id"], "query": ["dns.question.name"]}),
    "zeek_files": ("logs-zeek.files-{ns}", {"fuid": ["zeek.files.fuid"]}),
    "cisco_asa": ("logs-cisco_asa.log-{ns}", {
        "msg_id": ["event.code"], **{k: [v] for k, v in _COMMON.items()},
        "mapped_src_ip": ["cisco.asa.mapped_source_ip"], "mapped_src_port": ["cisco.asa.mapped_source_port"],
        "mapped_dst_ip": ["cisco.asa.mapped_destination_ip"], "mapped_dst_port": ["cisco.asa.mapped_destination_port"]}),
    "snort_alert": ("logs-snort.log-{ns}", {"sid": ["rule.id"]}),
    "web_access": ("logs-apache.access-{ns}", {"client_ip": ["source.ip"], "method": ["http.request.method"],
                                               "url": ["url.original"], "path": ["url.path"]}),
    "proxy_access": ("logs-squid.log-{ns}", {"client_ip": ["source.ip"], "method": ["http.request.method"],
                                             "url": ["url.original"], "path": ["url.original"]}),
    "syslog": ("logs-system.syslog-{ns}", {"app_name": ["process.name"]}),
    "windows_event_sysmon": ("logs-windows.sysmon_operational-{ns}", {
        "EventID": ["event.code"], "ProcessId": ["process.pid"], "ImageLoaded": ["dll.path"],
        "TargetFilename": ["file.path"], "DestAddress": ["destination.ip"], "DestinationIp": ["destination.ip"],
        "DestPort": ["destination.port"], "DestinationPort": ["destination.port"], "SourceAddress": ["source.ip"],
        "SourceIp": ["source.ip"], "SourcePort": ["source.port"], "Initiated": ["network.direction"]}),
    "windows_event_security": ("logs-system.security-{ns}", {
        "EventID": ["event.code"], "ProcessId": ["process.pid"], "NewProcessId": ["process.pid"],
        "TargetLogonId": ["winlog.event_data.TargetLogonId"], "SubjectLogonId": ["winlog.event_data.SubjectLogonId"],
        "DestAddress": ["destination.ip"], "DestPort": ["destination.port"],
        "SourceAddress": ["source.ip"], "SourcePort": ["source.port"]}),
}
# eCAR rows as mirrored by dataset defend: (object, action) -> (stream, event.action)
ECAR = {("FLOW", "CONNECT"): ("logs-endpoint.events.network-{ns}", None),
        ("PROCESS", "CREATE"): ("logs-endpoint.events.process-{ns}", "start"),
        ("PROCESS", "TERMINATE"): ("logs-endpoint.events.process-{ns}", "end"),
        ("MODULE", "LOAD"): ("logs-endpoint.events.library-{ns}", "load"),
        ("USER_SESSION", "LOGIN"): ("logs-endpoint.events.security-{ns}", "log_on"),
        ("USER_SESSION", "LOGOUT"): ("logs-endpoint.events.security-{ns}", "log_off"),
        ("FILE", "CREATE"): ("logs-endpoint.events.file-{ns}", "creation")}
ECAR_FIELDS = {**{k: [v] for k, v in _COMMON.items()}, "pid": ["process.pid"]}
# Families this module can see in Elasticsearch.
LOADED_FAMILIES = {"zeek", "asa", "ids", "sysmon", "windows_security", "ecar", "web", "proxy", "syslog"}


def index_name(namespace: str) -> str:
    return f"olympus-groundtruth-{namespace}"


# ---- offsets recorded at load time ------------------------------------------------------------------

def ensure_index(es, namespace: str) -> None:
    try:
        es.call("GET", f"/{index_name(namespace)}")
    except OlympusError:
        es.call("PUT", f"/{index_name(namespace)}", {"mappings": {"dynamic": True, "properties": {
            "type": {"type": "keyword"}, "source": {"type": "keyword"}, "@timestamp": {"type": "date"},
            "storyline_id": {"type": "keyword"}, "occurrence_id": {"type": "keyword"}, "kind": {"type": "keyword"},
            "section": {"type": "keyword"}, "result": {"type": "keyword"}}}})


def write_meta(es, namespace: str, source: str, offset_ms: int) -> None:
    """Remember how far a load shifted its timestamps, so the link step can find the same instants."""
    ensure_index(es, namespace)
    es.call("PUT", f"/{index_name(namespace)}/_doc/meta-{source}?refresh=true",
            {"type": "meta", "source": source, "offset_ms": offset_ms,
             "loaded_at": datetime.now(timezone.utc).isoformat(timespec="seconds")})


def read_offsets(es, namespace: str) -> dict[str, int]:
    out = {}
    for src in ("forge", "defend"):
        try:
            out[src] = int(es.call("GET", f"/{index_name(namespace)}/_doc/meta-{src}")["_source"]["offset_ms"])
        except OlympusError:
            pass
    return out


# ---- selector -> query ------------------------------------------------------------------------------

def _val(v, key: str = "") -> str:
    if key == "Initiated":  # the pipeline turns Sysmon's Initiated flag into network.direction
        return "egress" if str(v).lower() == "true" else "ingress"
    return str(v).lower() if isinstance(v, bool) else str(v)


def _host_clause(source_host: str) -> dict:
    return {"prefix": {"host.name": {"value": source_host, "case_insensitive": True}}}


def build_query(fmt: str, namespace: str, source_host: str, sensor: bool, selector: dict, when: datetime,
                tolerance: float, until: datetime | None = None, contains: list | None = None) -> tuple[str, dict, bool] | str:
    """Return (index, query, approximate) for one requirement, or a string naming why it cannot be checked.

    `until` extends the window for requirements about a later instant (connection close, intervals).
    `approximate` is true when an identifier the mirror does not carry was dropped, so the query can only
    say "something like this happened on that host at that time".
    """
    must: list[dict] = []
    approximate = False
    if fmt == "ecar":
        key = (str(selector.get("object")), str(selector.get("action")))
        if key not in ECAR:
            return f"{key[0]} {key[1]} is not mirrored"
        index, action = ECAR[key]
        fields = ECAR_FIELDS
        if action:
            must.append({"term": {"event.action": action}})
        elif selector.get("direction"):
            must.append({"term": {"event.action": "connection_accepted" if selector["direction"] == "INBOUND"
                                  else "connection_attempted"}})
        rest = {k: v for k, v in selector.items() if k not in ("object", "action", "direction")}
        if "objectID" in rest:
            if key[0] == "PROCESS":
                must.append({"term": {"process.entity_id": Host(source_host, "").entity(str(rest.pop("objectID")))}})
            else:  # the mirror does not carry module, file or session ids
                rest.pop("objectID")
                approximate = True
        if "logon_id" in rest:
            rest.pop("logon_id")
            approximate = True
        index = index.format(ns=namespace)
    elif fmt in SOURCES:
        index, fields = SOURCES[fmt]
        index = index.format(ns=namespace)
        rest = dict(selector)
        if fmt == "windows_event_security" and str(rest.get("EventID")) == "4688" and "ProcessId" in rest:
            must.append({"term": {"process.parent.pid": _val(rest.pop("ProcessId"))}})  # creator, not the new process
    else:
        return f"format {fmt} is not loaded"
    if fmt == "cisco_asa" and {"src_ip", "src_port", "dst_ip", "dst_port"} <= rest.keys():
        # ASA words a connection from the inside or the outside depending on who built it, so accept either way round
        a, b = ({"term": {"source.ip": _val(rest["src_ip"])}}, {"term": {"source.port": _val(rest["src_port"])}}), \
               ({"term": {"destination.ip": _val(rest["dst_ip"])}}, {"term": {"destination.port": _val(rest["dst_port"])}})
        c, d = ({"term": {"source.ip": _val(rest["dst_ip"])}}, {"term": {"source.port": _val(rest["dst_port"])}}), \
               ({"term": {"destination.ip": _val(rest["src_ip"])}}, {"term": {"destination.port": _val(rest["src_port"])}})
        must.append({"bool": {"should": [{"bool": {"filter": [*a, *b]}}, {"bool": {"filter": [*c, *d]}}],
                              "minimum_should_match": 1}})
        rest = {k: v for k, v in rest.items() if k not in ("src_ip", "src_port", "dst_ip", "dst_port")}
    for key, value in rest.items():
        names = [fields[k] for k in key.split("|") if k in fields]
        if not names:
            return f"selector {key} has no mapping"
        targets = [f for group in names for f in group]
        clauses = [{"term": {f: _val(value, key)}} for f in targets]
        must.append(clauses[0] if len(clauses) == 1 else {"bool": {"should": clauses, "minimum_should_match": 1}})
    if not sensor:
        must.append(_host_clause(source_host))
    for text in contains or []:  # log lines are matched on their message text
        must.append({"match_phrase": {"message": str(text)}})
    span = timedelta(seconds=WINDOW_SECONDS + tolerance)
    must.append({"range": {"@timestamp": {"gte": (when - span).isoformat(),
                                          "lte": (max(when, until or when) + span).isoformat()}}})
    return index, {"bool": {"filter": must}}, approximate


def _parse_time(text: str) -> datetime:
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


def _shift(text: str, offset_ms: int) -> datetime:
    return _parse_time(text) + timedelta(milliseconds=offset_ms)


# ---- the link ---------------------------------------------------------------------------------------

def load_truth(bundle: Path) -> tuple[list[dict], dict]:
    try:
        events = [json.loads(l) for l in (bundle / "GROUND_TRUTH_EVENTS.jsonl").open(encoding="utf-8") if l.strip()]
        meta = json.loads((bundle / "GROUND_TRUTH.json").read_text(encoding="utf-8"))
    except OSError as e:
        raise OlympusError(f"cannot read the ground truth from {bundle}: {e}") from e
    return events, meta


def _hosts_present(es, index: str, cache: dict) -> set[str]:
    if index not in cache:
        try:
            r = es.call("POST", f"/{index}/_search", {"size": 0, "aggs": {"h": {"terms": {"field": "host.name", "size": 200}}}})
            cache[index] = {b["key"].lower() for b in r["aggregations"]["h"]["buckets"]}
        except OlympusError:
            cache[index] = set()
    return cache[index]


def link(es, bundle: Path, namespace: str = NAMESPACE_DEFAULT, label: bool = True) -> dict:
    events, meta = load_truth(bundle)
    offsets = read_offsets(es, namespace)
    if not offsets:
        raise OlympusError("no load offsets found; load the bundle with dataset forge / defend first "
                           f"(into namespace '{namespace}')")
    steps = {s["storyline_id"]: s for s in meta.get("storyline_steps", []) + meta.get("red_herring_steps", [])}
    hosts_cache: dict = {}
    summary: Counter = Counter()
    by_source: dict[str, Counter] = {}
    labels: dict[tuple[str, str], dict[str, set]] = {}
    answer_docs: list[dict] = []
    for occ in events:
        step = steps.get(occ["storyline_id"], {})
        result = (occ.get("outcome") or {}).get("result")
        expectations = []
        for exp in occ["source_expectations"]:
            fmt, family = exp["format"], exp["family"]
            offset = offsets.get("defend" if fmt == "ecar" else "forge")
            entry = {"expectation_id": exp["expectation_id"], "family": family, "format": fmt, "role": exp.get("role"),
                     "source_host": exp["source_host"], "expected": exp["expected"], "phase": exp.get("phase"),
                     "requirements": [], "matches": []}
            if family not in LOADED_FAMILIES or offset is None:
                entry["status"] = "not_loaded"
                entry["note"] = f"{family} is not loaded into Elasticsearch"
            else:
                when = _shift(exp["expected_time"], offset)
                entry["expected_time"] = when.isoformat().replace("+00:00", "Z")
                tol = float(exp.get("timing_tolerance_seconds") or 0)
                counts, unsupported, no_data, approximate = [], [], False, False
                closed = (occ.get("facts", {}).get("network") or {}).get("closed_at")
                for req in exp["requirements"]:
                    later = req.get("timing") in ("transport_close", "interval")
                    until = (_shift(closed, offset) if closed else when + timedelta(hours=1)) if later else None
                    q = build_query(fmt, namespace, exp["source_host"], exp.get("role") == "sensor",
                                    req["selector"], when, tol, until, req.get("contains"))
                    if isinstance(q, str):
                        unsupported.append(q)
                        entry["requirements"].append({"selector": req["selector"], "count": None, "note": q})
                        continue
                    index, query, approx = q
                    approximate = approximate or approx
                    if exp.get("role") != "sensor" and exp["source_host"].lower() not in {
                            h.split(".")[0] for h in _hosts_present(es, index, hosts_cache)}:
                        no_data = True
                        entry["requirements"].append({"selector": req["selector"], "count": None, "note": "host has no data"})
                        continue
                    try:
                        r = es.call("POST", f"/{index}/_search", {"size": 20, "query": query, "_source": False,
                                                                  "track_total_hits": True})
                    except OlympusError as e:
                        unsupported.append(str(e)[:120])
                        entry["requirements"].append({"selector": req["selector"], "count": None, "note": "query failed"})
                        continue
                    n = r["hits"]["total"]["value"]
                    counts.append((n, req.get("minimum") or 0, req.get("maximum")))
                    entry["requirements"].append({"selector": req["selector"], "count": n, "min": req.get("minimum"),
                                                  "max": req.get("maximum"), "approximate": approx})
                    entry["matches"] += [{"index": h["_index"], "id": h["_id"]} for h in r["hits"]["hits"]]
                if exp["expected"] == "absent":
                    entry["status"] = ("not_checked" if unsupported and not counts else
                                       "not_loaded" if no_data and not counts else
                                       "absent_ok" if all(n == 0 for n, _, _ in counts) else "unexpected")
                elif not counts:
                    entry["status"] = "not_loaded" if no_data else "not_checked"
                    entry["note"] = (unsupported or ["host has no data"])[0]
                else:
                    ok = [n >= lo for n, lo, _ in counts]
                    entry["status"] = "found" if all(ok) and not unsupported else (
                        "partial" if any(ok) else "missing")
                    if entry["status"] == "found" and approximate:
                        entry["status"] = "found_approx"
                    if any(hi and n > hi for n, _, hi in counts):
                        entry["excess_matches"] = True
            expectations.append(entry)
            by_source.setdefault(f"{family}/{fmt}", Counter())[entry["status"]] += 1
            summary[entry["status"]] += 1
            if label and exp["expected"] == "present" and entry["status"] in ("found", "partial"):
                for m in entry["matches"]:
                    tag = labels.setdefault((m["index"], m["id"]), {"occ": set(), "story": set(), "res": set()})
                    tag["occ"].add(occ["occurrence_id"])
                    tag["story"].add(occ["storyline_id"])
                    tag["res"].add(str(result))
        answer_docs.append({
            "type": "occurrence", "@timestamp": _shift(occ["time"], offsets.get("forge", offsets.get("defend", 0)))
            .isoformat().replace("+00:00", "Z"),
            "occurrence_id": occ["occurrence_id"], "intent_id": occ["intent_id"], "action_id": occ["action_id"],
            "storyline_id": occ["storyline_id"], "section": occ["section"], "kind": occ["kind"],
            "activity": step.get("activity"), "actor": step.get("actor"), "system": step.get("system"),
            "explanation": step.get("explanation"), "result": result, "outcome": occ.get("outcome"),
            "coverage_gaps": occ.get("coverage_gaps"), "expectations": expectations})
    _write_answer_key(es, namespace, answer_docs)
    labelled = _write_labels(es, namespace, labels) if label else 0
    return {"occurrences": len(events), "summary": dict(summary), "by_source": {k: dict(v) for k, v in by_source.items()},
            "labelled_documents": labelled}


def _write_answer_key(es, namespace: str, docs: list[dict]) -> None:
    from .dataset import bulk
    ensure_index(es, namespace)
    es.call("POST", f"/{index_name(namespace)}/_delete_by_query?refresh=true&conflicts=proceed",
            {"query": {"term": {"type": "occurrence"}}})
    lines: list[str] = []
    for d in docs:
        lines += [json.dumps({"index": {"_index": index_name(namespace), "_id": d["occurrence_id"]}}),
                  json.dumps(d, separators=(",", ":"))]
    ok, errors = bulk(es, lines)
    if errors:
        raise OlympusError("answer key bulk errors, e.g.: " + "; ".join(errors))
    es.call("POST", f"/{index_name(namespace)}/_refresh")


def _write_labels(es, namespace: str, labels: dict) -> int:
    from .dataset import bulk
    lines: list[str] = []
    done = 0
    for (index, doc_id), tag in labels.items():
        lines += [json.dumps({"update": {"_index": index, "_id": doc_id}}),
                  json.dumps({"doc": {"labels": {"evidenceforge_occurrence": sorted(tag["occ"]),
                                                 "evidenceforge_storyline": sorted(tag["story"]),
                                                 "evidenceforge_outcome": sorted(tag["res"])}}})]
        if len(lines) >= 5000:
            ok, errors = bulk(es, lines)
            done += ok
            lines = []
            if errors:
                raise OlympusError("label bulk errors, e.g.: " + "; ".join(errors))
    if lines:
        ok, errors = bulk(es, lines)
        done += ok
        if errors:
            raise OlympusError("label bulk errors, e.g.: " + "; ".join(errors))
    es.call("POST", f"/logs-*-{namespace}/_refresh")
    return done


def purge(es, namespace: str = NAMESPACE_DEFAULT) -> bool:
    """Delete the answer key (and the recorded offsets). Labels on log documents go away with a reload."""
    if namespace == "default":
        raise OlympusError("refusing to purge the default namespace")
    try:
        es.call("DELETE", f"/{index_name(namespace)}")
        return True
    except OlympusError:
        return False
