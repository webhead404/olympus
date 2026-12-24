"""Load EvidenceForge text and JSON sources into Elasticsearch through Elastic's own integration pipelines.

EvidenceForge writes the same raw lines an Elastic Agent input would read (Zeek JSON, Cisco ASA and Snort
text). Each record goes into a document the way a log input shapes it (`message` plus metadata), and the
integration's ingest pipeline, taken from the elastic/integrations package, turns it into ECS. Nothing is
mapped by hand here, so the output tracks whatever the integration does.

Covered: Zeek (conn, dns, http, ssl, x509, files, pe, ocsp, dhcp), Cisco ASA, Snort.
Not covered yet: Sysmon and Windows Security (XML needs converting to winlog documents), web/proxy
access logs, syslog/UFW, bash history. See datasets/evidenceforge-elastic-mapping.md.

The pipelines come from a checkout of elastic/integrations (Elastic License 2.0), which is read at load
time and not copied into this repository.
"""
from __future__ import annotations

import json
import re
from collections import Counter
from datetime import datetime, timezone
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
]
# Short names accepted by --only.
GROUPS = {"zeek": {"zeek"}, "asa": {"cisco_asa"}, "snort": {"snort"}}

_TEMPLATE = re.compile(r'\{\{\s*IngestPipeline\s+"([^"]+)"\s*\}\}')
_ASA_TIME = re.compile(r"^(<\d+>)?([A-Z][a-z]{2} +\d{1,2}) (\d\d:\d\d:\d\d)")
_SNORT_TIME = re.compile(r"^(\d\d/\d\d)-(\d\d:\d\d:\d\d)")

# Moves the parsed timestamps by a fixed offset so a bundle can start "now".
_SHIFT = """
long o = params.offset_ms;
if (ctx['@timestamp'] instanceof String) {
  ctx['@timestamp'] = ZonedDateTime.parse(ctx['@timestamp']).toInstant().plusMillis(o).toString();
}
if (ctx.event != null) {
  if (ctx.event.start instanceof String) {
    ctx.event.start = ZonedDateTime.parse(ctx.event.start).toInstant().plusMillis(o).toString();
  }
  if (ctx.event.end instanceof String) {
    ctx.event.end = ZonedDateTime.parse(ctx.event.end).toInstant().plusMillis(o).toString();
  }
}
"""


def _wanted(only: set[str] | None) -> list[tuple[str, str, str]]:
    if not only:
        return SOURCES
    unknown = only - set(GROUPS)
    if unknown:
        raise OlympusError(f"unknown source(s) {sorted(unknown)}; choose from {sorted(GROUPS)}")
    pkgs = set().union(*(GROUPS[g] for g in only))
    return [s for s in SOURCES if s[1] in pkgs]


def collection_start(bundle: Path) -> datetime:
    """The bundle's collection window start; its year is what ASA and Snort lines leave out."""
    prof = bundle / "COLLECTION_PROFILE.json"
    try:
        start = json.loads(prof.read_text(encoding="utf-8"))["collection_window"]["start"]
        return datetime.fromisoformat(start.replace("Z", "+00:00"))
    except (OSError, KeyError, ValueError) as e:
        raise OlympusError(f"cannot read the collection window from {prof}: {e}") from e


def prepare_line(pkg: str, line: str, year: int) -> str:
    """Make one raw line what the Agent input would have read."""
    if pkg == "zeek":
        rec = json.loads(line)
        # Zeek leaves an unset field out; EvidenceForge writes "" and the pipeline's numeric converts reject it.
        return json.dumps({k: v for k, v in rec.items() if v != ""}, separators=(",", ":"))
    if pkg == "cisco_asa":  # "May 14 12:00:18" -> "May 14 2024 12:00:18", which the pipeline's date format accepts
        return _ASA_TIME.sub(lambda m: f"{m.group(1) or ''}{m.group(2)} {year} {m.group(3)}", line, count=1)
    if pkg == "snort":      # "05/14-12:03:12" -> "05/14/24-12:03:12" (snort -y style)
        return _SNORT_TIME.sub(lambda m: f"{m.group(1)}/{year % 100:02d}-{m.group(2)}", line, count=1)
    return line


def records(bundle: Path, only: set[str] | None = None, limit: int | None = None):
    """Yield (package, dataset, sensor, relative path, raw line) for each wanted source file."""
    data = bundle / "data"
    if not data.is_dir():
        raise OlympusError(f"{bundle} has no data/ folder; give the root of an EvidenceForge bundle")
    for pattern, pkg, ds in _wanted(only):
        for f in sorted(data.glob(pattern)):
            n = 0
            with f.open(encoding="utf-8") as fh:
                for line in fh:
                    if line.strip():
                        yield pkg, ds, f.parent.name, f.relative_to(bundle).as_posix(), line.rstrip("\n")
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
        files = sorted((pkg_dir / "data_stream" / ds / "elasticsearch" / "ingest_pipeline").glob("*.yml"))
        if not files:
            raise OlympusError(f"no ingest pipelines for {pkg}.{ds} under {pkg_dir}")
        for f in files:
            text = _TEMPLATE.sub(lambda m: pipeline_id(pkg, ds, version, m.group(1)), f.read_text(encoding="utf-8"))
            es.call("PUT", f"/_ingest/pipeline/{pipeline_id(pkg, ds, version, f.stem)}", _load_yaml(text))
        wrapper = f"olympus-{SOURCE_LABEL}-{pkg}.{ds}"
        procs: list[dict] = [{"pipeline": {"name": pipeline_id(pkg, ds, version)}}]
        if offset_ms:
            procs.append({"script": {"lang": "painless", "source": _SHIFT, "params": {"offset_ms": offset_ms}}})
        es.call("PUT", f"/_ingest/pipeline/{wrapper}",
                {"description": "Olympus: integration pipeline for EvidenceForge data", "processors": procs})
        ids[(pkg, ds)] = wrapper
    return ids


def document(pkg: str, ds: str, sensor: str, path: str, line: str, year: int, namespace: str, start: datetime) -> dict:
    """The document an Agent log input would hand to the pipeline."""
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
        buf.append(json.dumps(document(pkg, ds, sensor, path, line, start.year, namespace, start), separators=(",", ":")))
        pending[index] += 1
        if len(buf) >= chunk * 2:
            flush()
    flush()
    es.call("POST", f"/logs-*-{namespace}/_refresh")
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
