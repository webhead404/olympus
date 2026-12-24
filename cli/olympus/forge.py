"""Load EvidenceForge text and JSON sources into Elasticsearch through Elastic's own integration pipelines.

EvidenceForge writes the same raw lines an Elastic Agent input would read (Zeek JSON, Cisco ASA and Snort
text). Each record goes into a document the way a log input shapes it (`message` plus metadata), and the
integration's ingest pipeline, taken from the elastic/integrations package, turns it into ECS. Nothing is
mapped by hand here, so the output tracks whatever the integration does.

Covered: Zeek (conn, dns, http, ssl, x509, files, pe, ocsp, dhcp), Cisco ASA, Snort, Sysmon, Windows
Security, Apache-style web access logs, the forward proxy (as Squid native format), Linux syslog and UFW
firewall lines. The Windows XML is turned into the `winlog` documents the Agent's Windows event log input
emits before the pipeline sees it. Not covered: bash history, which has no Elastic integration.
See datasets/evidenceforge-elastic-mapping.md.

The pipelines come from a checkout of elastic/integrations (Elastic License 2.0), which is read at load
time and not copied into this repository.
"""
from __future__ import annotations

import json
import re
import xml.etree.ElementTree as ET
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .core import OlympusError

NAMESPACE_DEFAULT = "evidenceforge"
SOURCE_LABEL = "evidenceforge"

# glob under the bundle's data/ folder -> (package, data stream)
SOURCES: list[tuple[str, str, str]] = [
    ("*/conn.json", "zeek", "connection"), ("*/dns.json", "zeek", "dns"), ("*/http.json", "zeek", "http"),
    ("*/ssl.json", "zeek", "ssl"), ("*/x509.json", "zeek", "x509"), ("*/files.json", "zeek", "files"),
    ("*/pe.json", "zeek", "pe"), ("*/ocsp.json", "zeek", "ocsp"), ("*/dhcp.json", "zeek", "dhcp"),
    ("*/cisco_asa.log", "cisco_asa", "log"), ("*/snort_alert.log", "snort", "log"),
    ("*/windows_event_sysmon.xml", "windows", "sysmon_operational"),
    ("*/windows_event_security.xml", "system", "security"),
    ("*/web_access.log", "apache", "access"),
    ("*/proxy_access.log", "squid", "log"),
    ("*/syslog.log", "system", "syslog"),   # everything except the UFW kernel lines
    ("*/syslog.log", "iptables", "log"),    # the UFW kernel lines, as /var/log/ufw.log would hold them
]
_UFW = "[UFW "
# One EvidenceForge file feeding two integrations: which lines each one gets.
_LINE_FILTERS = {("system", "syslog"): lambda l: _UFW not in l, ("iptables", "log"): lambda l: _UFW in l}
# Sources that arrive as Windows event XML and are converted to winlog documents.
XML_SOURCES = {("windows", "sysmon_operational"), ("system", "security")}
# Short names accepted by --only.
# --only names -> data stream prefixes ("package.dataset")
GROUPS = {"zeek": ("zeek.",), "asa": ("cisco_asa.",), "snort": ("snort.",), "sysmon": ("windows.sysmon",),
          "winsec": ("system.security",), "web": ("apache.",), "proxy": ("squid.",),
          "syslog": ("system.syslog", "iptables.")}

_TEMPLATE = re.compile(r'\{\{\s*IngestPipeline\s+"([^"]+)"\s*\}\}')
_ASA_TIME = re.compile(r"^(<\d+>)?([A-Z][a-z]{2} +\d{1,2}) (\d\d:\d\d:\d\d)")
_SNORT_TIME = re.compile(r"^(\d\d/\d\d)-(\d\d:\d\d:\d\d)")

# Moves the parsed timestamps by a fixed offset so a bundle can start "now".
_SHIFT = """
def shift(def v, long o) {
  if (v instanceof Date) { return new Date(v.getTime() + o); }
  if (v instanceof String) { return ZonedDateTime.parse(v).toInstant().plusMillis(o).toString(); }
  return v;
}
long o = params.offset_ms;
if (ctx['@timestamp'] != null) { ctx['@timestamp'] = shift(ctx['@timestamp'], o); }
if (ctx.event != null) {
  if (ctx.event.created != null) { ctx.event.created = shift(ctx.event.created, o); }
  if (ctx.event.start != null) { ctx.event.start = shift(ctx.event.start, o); }
  if (ctx.event.end != null) { ctx.event.end = shift(ctx.event.end, o); }
}
"""


def _wanted(only: set[str] | None) -> list[tuple[str, str, str]]:
    if not only:
        return SOURCES
    unknown = only - set(GROUPS)
    if unknown:
        raise OlympusError(f"unknown source(s) {sorted(unknown)}; choose from {sorted(GROUPS)}")
    prefixes = tuple(p for g in only for p in GROUPS[g])
    return [s for s in SOURCES if f"{s[1]}.{s[2]}".startswith(prefixes)]


def collection_start(bundle: Path) -> datetime:
    """The bundle's collection window start; its year is what ASA and Snort lines leave out."""
    prof = bundle / "COLLECTION_PROFILE.json"
    try:
        start = json.loads(prof.read_text(encoding="utf-8"))["collection_window"]["start"]
        return datetime.fromisoformat(start.replace("Z", "+00:00"))
    except (OSError, KeyError, ValueError) as e:
        raise OlympusError(f"cannot read the collection window from {prof}: {e}") from e


_RFC5424 = re.compile(r"^<\d+>1 (\S+) (\S+) (\S+) (\S+) \S+ (?:-|\[.*?\]) ?(.*)$")
_COMBINED = re.compile(r'^(\S+) \S+ (\S+) \[([^\]]+)\] "(\S+) (\S+) [^"]*" (\d+) (\S+) "[^"]*" "[^"]*" "([^"]*)"')
_SQUID_CODES = {"tunnel": "TCP_TUNNEL", "tunnel-setup": "TCP_TUNNEL", "deny": "TCP_DENIED", "auth-required": "TCP_DENIED"}


def _syslog_line(line: str) -> str:
    """RFC 5424 as the syslog wire carries it -> the RFC 3339 line rsyslog writes to /var/log/syslog."""
    m = _RFC5424.match(line)
    if not m:
        return line
    ts, host, app, procid, msg = m.groups()
    return f"{ts} {host} {app}{'' if procid == '-' else f'[{procid}]'}: {msg}"


def _squid_line(line: str) -> str:
    """EvidenceForge's combined-style proxy line -> Squid's native access.log format.

    Squid's native format has no user agent, referer or request size, so those extras are not carried over.
    The client port and the peer address are not in the source line and are left unset ("-").
    """
    m = _COMBINED.match(line)
    if not m:
        return line
    client, user, when, method, url, status, size, extras = m.groups()
    kv = dict(p.split("=", 1) for p in extras.split() if "=" in p)
    epoch = datetime.strptime(when, "%d/%b/%Y:%H:%M:%S %z").timestamp()
    code = _SQUID_CODES.get(kv.get("proxy_action", ""), "TCP_MISS")
    nbytes = kv.get("tunnel_sc_bytes") or kv.get("wire_sc_bytes") or (size if size != "-" else "0")
    elapsed = kv.get("tunnel_duration_ms", "0")
    peer = "HIER_NONE" if code == "TCP_DENIED" else "HIER_DIRECT"
    return f"{epoch:.3f} {elapsed} {client} {code}/{status} {nbytes} {method} {url} {user} {peer}/- -"


def prepare_line(pkg: str, line: str, year: int) -> str:
    """Make one raw line what the Agent input would have read."""
    if pkg in ("system", "iptables"):
        return _syslog_line(line)
    if pkg == "squid":
        return _squid_line(line)
    if pkg == "zeek":
        rec = json.loads(line)
        # Zeek leaves an unset field out; EvidenceForge writes "" and the pipeline's numeric converts reject it.
        return json.dumps({k: v for k, v in rec.items() if v != ""}, separators=(",", ":"))
    if pkg == "cisco_asa":  # "May 14 12:00:18" -> "May 14 2024 12:00:18", which the pipeline's date format accepts
        return _ASA_TIME.sub(lambda m: f"{m.group(1) or ''}{m.group(2)} {year} {m.group(3)}", line, count=1)
    if pkg == "snort":      # "05/14-12:03:12" -> "05/14/24-12:03:12" (snort -y style)
        return _SNORT_TIME.sub(lambda m: f"{m.group(1)}/{year % 100:02d}-{m.group(2)}", line, count=1)
    return line


# ---- Windows event XML -> the winlog document the Agent's Windows event log input emits ----------------

_W = "{http://schemas.microsoft.com/win/2004/08/events/event}"
ET.register_namespace("", _W[1:-1])
_LEVELS = {0: "information", 1: "critical", 2: "error", 3: "warning", 4: "information", 5: "verbose"}
_EVENT_TIMES = ("UtcTime", "CreationUtcTime")


def _shift_stamp(text: str, offset_ms: int, fmt: str) -> str:
    """Shift a timestamp string; the fraction may have 3 digits (Sysmon UtcTime) or 7 (Windows ticks)."""
    head, dot, frac = text.rstrip("Z").partition(".")
    dt = datetime.strptime(head, fmt).replace(microsecond=int(frac[:6].ljust(6, "0")) if frac else 0)
    dt += timedelta(milliseconds=offset_ms)
    out = dt.strftime(fmt)
    if frac:
        micro = f"{dt.microsecond:06d}"
        out += "." + (micro + frac[6:] if len(frac) > 6 else micro[:len(frac)])
    return out + ("Z" if text.endswith("Z") else "")


def xml_events(path: Path):
    """Yield each <Event> of an EvidenceForge Windows file as a compact XML string."""
    for ev in ET.parse(path).getroot():
        for el in ev.iter():
            if el.text and not el.text.strip():
                el.text = None
            if el.tail and not el.tail.strip():
                el.tail = None
        yield ET.tostring(ev, encoding="unicode")


def winlog_document(xml: str, offset_ms: int = 0) -> dict:
    """Build the document an Agent winlog input would hand to the pipeline."""
    ev = ET.fromstring(xml)
    sysel = ev.find(_W + "System")
    tc = sysel.find(_W + "TimeCreated")
    if offset_ms:  # shift before serializing, so event.original, the timestamps and UtcTime stay consistent
        tc.set("SystemTime", _shift_stamp(tc.get("SystemTime"), offset_ms, "%Y-%m-%dT%H:%M:%S"))
        for d in ev.iter(_W + "Data"):
            if d.get("Name") in _EVENT_TIMES and d.text:
                d.text = _shift_stamp(d.text, offset_ms, "%Y-%m-%d %H:%M:%S")
        xml = ET.tostring(ev, encoding="unicode")
    prov = sysel.find(_W + "Provider")
    code = sysel.find(_W + "EventID").text
    level = _LEVELS.get(int(sysel.find(_W + "Level").text), "information")
    keywords = int(sysel.find(_W + "Keywords").text, 16)
    sysnode = sysel.find(_W + "Security")
    execution = sysel.find(_W + "Execution")
    stamp = tc.get("SystemTime")
    iso = stamp[:23].rstrip(".") + "Z"  # millisecond precision, as the Agent reports it
    winlog: dict = {
        "channel": sysel.find(_W + "Channel").text,
        "computer_name": sysel.find(_W + "Computer").text,
        "event_id": code,
        "provider_name": prov.get("Name"),
        "provider_guid": prov.get("Guid"),
        "record_id": int(sysel.find(_W + "EventRecordID").text),
        "opcode": "Info" if sysel.find(_W + "Opcode").text == "0" else sysel.find(_W + "Opcode").text,
        "version": int(sysel.find(_W + "Version").text),
        "level": level,
        "time_created": iso,
        "process": {"pid": int(execution.get("ProcessID")), "thread": {"id": int(execution.get("ThreadID"))}},
        "event_data": {d.get("Name"): (d.text or "") for d in ev.iter(_W + "Data") if d.get("Name")},
    }
    event: dict = {"kind": "event", "code": code, "provider": prov.get("Name"), "original": xml}
    if sysnode is not None and sysnode.get("UserID"):
        winlog["user"] = {"identifier": sysnode.get("UserID")}
    if keywords & 0x20000000000000:
        winlog["keywords"] = ["Audit Success"]
        winlog["outcome"] = event["outcome"] = "success"
    elif keywords & 0x10000000000000:
        winlog["keywords"] = ["Audit Failure"]
        winlog["outcome"] = event["outcome"] = "failure"
    return {"@timestamp": iso, "event": event, "log": {"level": level}, "winlog": winlog,
            "host": {"name": winlog["computer_name"]}}


def _text_lines(path: Path):
    with path.open(encoding="utf-8") as fh:
        for line in fh:
            if line.strip():
                yield line.rstrip("\n")


def records(bundle: Path, only: set[str] | None = None, limit: int | None = None):
    """Yield (package, dataset, sensor, relative path, raw line) for each wanted source file."""
    data = bundle / "data"
    if not data.is_dir():
        raise OlympusError(f"{bundle} has no data/ folder; give the root of an EvidenceForge bundle")
    for pattern, pkg, ds in _wanted(only):
        for f in sorted(data.glob(pattern)):
            n = 0
            rel = f.relative_to(bundle).as_posix()
            if (pkg, ds) in XML_SOURCES:
                lines = xml_events(f)
            else:
                lines = _text_lines(f)
                keep = _LINE_FILTERS.get((pkg, ds))
                if keep:
                    lines = (l for l in lines if keep(l))
            for line in lines:
                yield pkg, ds, f.parent.name, rel, line
                n += 1
                if limit and n >= limit:
                    break


def pipeline_id(pkg: str, ds: str, version: str, name: str = "default") -> str:
    base = f"logs-{pkg}.{ds}-{version}"
    return base if name == "default" else f"{base}-{name}"


def _load_yaml(text: str):
    try:
        import yaml
    except ImportError as e:
        raise OlympusError("loading integration pipelines needs PyYAML (pip install pyyaml)") from e
    return yaml.safe_load(text)


def install_pipelines(es, packages: Path, wanted: list[tuple[str, str, str]], offset_ms: int = 0) -> dict[tuple[str, str], str]:
    """PUT each package pipeline, plus a wrapper that runs it and shifts timestamps. Returns the pipeline ids to use."""
    ids: dict[tuple[str, str], str] = {}
    for _, pkg, ds in wanted:
        if (pkg, ds) in ids:
            continue
        pkg_dir = packages / pkg
        try:
            version = re.search(r'^version:\s*"?([\w.\-]+)"?', (pkg_dir / "manifest.yml").read_text(encoding="utf-8"), re.M).group(1)
        except (OSError, AttributeError) as e:
            raise OlympusError(f"{pkg_dir} is not an elastic/integrations package (point --packages at its packages/ folder)") from e
        pdir = pkg_dir / "data_stream" / ds / "elasticsearch" / "ingest_pipeline"
        files = sorted(pdir.glob("*.yml")) + sorted(pdir.glob("*.yml.link"))
        if not files:
            raise OlympusError(f"no ingest pipelines for {pkg}.{ds} under {pkg_dir}")
        for f in files:
            src, name = f, f.name.removesuffix(".link").removesuffix(".yml")
            if f.suffix == ".link":  # "<relative path> <checksum>", the file lives in the package's _dev/shared
                src = (f.parent / f.read_text(encoding="utf-8").split()[0]).resolve()
            text = _TEMPLATE.sub(lambda m: pipeline_id(pkg, ds, version, m.group(1)), src.read_text(encoding="utf-8"))
            es.call("PUT", f"/_ingest/pipeline/{pipeline_id(pkg, ds, version, name)}", _load_yaml(text))
        wrapper = f"olympus-{SOURCE_LABEL}-{pkg}.{ds}"
        procs: list[dict] = [{"pipeline": {"name": pipeline_id(pkg, ds, version)}}]
        if offset_ms and (pkg, ds) not in XML_SOURCES:  # XML sources are shifted before conversion
            procs.append({"script": {"lang": "painless", "source": _SHIFT, "params": {"offset_ms": offset_ms}}})
        es.call("PUT", f"/_ingest/pipeline/{wrapper}",
                {"description": "Olympus: integration pipeline for EvidenceForge data", "processors": procs})
        ids[(pkg, ds)] = wrapper
    return ids


def document(pkg: str, ds: str, sensor: str, path: str, line: str, year: int, namespace: str, start: datetime,
             offset_ms: int = 0) -> dict:
    """The document an Agent log input would hand to the pipeline."""
    if (pkg, ds) in XML_SOURCES:
        doc = winlog_document(line, offset_ms)
        doc.update({"tags": ["preserve_original_event"], "data_stream": {"type": "logs", "dataset": f"{pkg}.{ds}", "namespace": namespace},
                    "labels": {"olympus_source": SOURCE_LABEL}})
        doc["event"]["dataset"] = f"{pkg}.{ds}"
        return doc
    doc = {
        "@timestamp": start.astimezone(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z"),
        "message": prepare_line(pkg, line, year),
        "tags": ["preserve_original_event"],
        "data_stream": {"type": "logs", "dataset": f"{pkg}.{ds}", "namespace": namespace},
        "event": {"dataset": f"{pkg}.{ds}"},
        "host": {"name": sensor},
        "log": {"file": {"path": path}},
        "input": {"type": "log"},
        "labels": {"olympus_source": SOURCE_LABEL},
    }
    if pkg == "snort":  # set by the Agent stream's processors
        doc["_tmp"] = {"internal_networks": ["private"], "tz_offset": "UTC"}
    return doc


def check(es, packages: Path, bundle: Path, only: set[str] | None = None, per_source: int = 200) -> dict[str, dict]:
    """Run a sample of each source through its pipeline without indexing anything."""
    start = collection_start(bundle)
    wanted = _wanted(only)
    ids = install_pipelines(es, packages, wanted)
    batches: dict[tuple[str, str], list[dict]] = {}
    for pkg, ds, sensor, path, line in records(bundle, only, per_source):
        batches.setdefault((pkg, ds), []).append(
            {"_source": document(pkg, ds, sensor, path, line, start.year, NAMESPACE_DEFAULT, start)})
    report: dict[str, dict] = {}
    for (pkg, ds), docs in batches.items():
        res = es.call("POST", f"/_ingest/pipeline/{ids[(pkg, ds)]}/_simulate", {"docs": docs})
        ok, errors = 0, Counter()
        for d in res["docs"]:
            err = d.get("error") or d.get("doc", {}).get("_source", {}).get("error")
            if err:
                errors[str(err.get("reason") or err)[:160]] += 1
            else:
                ok += 1
        report[f"{pkg}.{ds}"] = {"sent": len(docs), "ok": ok, "failed": len(docs) - ok, "errors": errors.most_common(3)}
    return report


def ingest(es, packages: Path, bundle: Path, namespace: str = NAMESPACE_DEFAULT, only: set[str] | None = None,
           rebase_to: datetime | None = None, chunk: int = 5000) -> tuple[dict[str, int], list[str]]:
    """Bulk-load every wanted source. Returns per-data-stream counts and sample errors."""
    from .dataset import bulk
    if namespace == "default":
        raise OlympusError("load into a named namespace, not 'default'")
    start = collection_start(bundle)
    offset = int((rebase_to - start).total_seconds() * 1000) if rebase_to else 0
    ids = install_pipelines(es, packages, _wanted(only), offset)
    done: Counter = Counter()
    errors: list[str] = []
    buf: list[str] = []
    pending: Counter = Counter()

    def flush():
        nonlocal buf, pending, errors
        if buf:
            ok, errs = bulk(es, buf)
            errors += errs
            buf = []
        for k, v in pending.items():
            done[k] += v
        pending = Counter()

    for pkg, ds, sensor, path, line in records(bundle, only):
        index = f"logs-{pkg}.{ds}-{namespace}"
        buf.append(json.dumps({"create": {"_index": index, "pipeline": ids[(pkg, ds)]}}))
        buf.append(json.dumps(document(pkg, ds, sensor, path, line, start.year, namespace, start, offset), separators=(",", ":")))
        pending[index] += 1
        if len(buf) >= chunk * 2:
            flush()
    flush()
    es.call("POST", f"/logs-*-{namespace}/_refresh")
    if not errors:
        from .truth import write_meta
        write_meta(es, namespace, "forge", offset)
    return dict(done), errors[:5]


def purge(es, namespace: str = NAMESPACE_DEFAULT, only: set[str] | None = None) -> int:
    """Delete the data streams this module creates in the namespace. Other namespaces are untouched."""
    if namespace == "default":
        raise OlympusError("refusing to purge the default namespace")
    gone = 0
    for _, pkg, ds in _wanted(only):
        name = f"logs-{pkg}.{ds}-{namespace}"
        # wildcard so a missing stream gives an empty list, not a 404; the exact-name check keeps neighbours safe
        if any(d["name"] == name for d in es.call("GET", f"/_data_stream/{name}*").get("data_streams", [])):
            es.call("DELETE", f"/_data_stream/{name}")
            gone += 1
    return gone
