"""Unit tests for the pure parts of the CLI (no VMs needed): python -m unittest discover cli/tests"""
import argparse
import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from olympus import attack, core, dataset, defend, forge, helptext, ludus, prereqs, truth, tui  # noqa: E402
from olympus import __main__ as cli  # noqa: E402
from olympus.__main__ import build_parser  # noqa: E402

CFG = {
    "lab": {"name": "olympus", "network_cidr": "192.168.56.0/24", "domain": "olympus.lab"},
    "versions": {"elastic": "9.5.7"}, "sources": {}, "detect": {"share_port": 8088}, "vars": {},
    "scenario": {"name": "t"},
    "vms": {
        "elastomic": {"enabled": True, "os": "linux", "ip": "192.168.56.10", "hostname": "elastomic",
                      "roles": ["common", "docker", "elastomic_stack"]},
        "windows11": {"enabled": True, "os": "windows", "ip": "192.168.56.11", "hostname": "windows11",
                      "modules": ["sysmon"]},
        "rocky9": {"enabled": False, "os": "linux", "ip": "192.168.56.12", "hostname": "rocky9", "roles": []},
    },
}


class ScenarioTests(unittest.TestCase):
    def test_every_shipped_scenario_parses(self):
        scenarios = core.list_scenarios()
        self.assertTrue(scenarios)
        for s in scenarios:
            self.assertEqual(s.get("name"), s["file"][:-4], f"{s['file']}: name must match file name")
            self.assertTrue(s.get("description"), s["file"])

    def test_inline_lists(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "x.yml"
            p.write_text("name: x\nhosts: [a, b]\n  nested: ignored\n", encoding="utf-8")
            self.assertEqual(core.scenario_summary(p), {"file": "x.yml", "name": "x", "hosts": ["a", "b"]})


class InventoryTests(unittest.TestCase):
    def test_only_enabled_hosts_and_groups(self):
        inv = core.render_inventory(CFG)
        children = inv["all"]["children"]
        self.assertEqual(set(children), {"detect", "victims"})
        self.assertIn("elastomic", children["detect"]["hosts"])
        self.assertEqual(children["victims"]["hosts"]["windows11"]["ansible_connection"], "winrm")
        self.assertNotIn("rocky9", json.dumps(children))
        self.assertNotIn("password", json.dumps(inv).lower())

    def test_facts_match_ansible_contract(self):
        facts = core.render_inventory(CFG)["all"]["vars"]["olympus"]
        self.assertEqual(facts["elastomic_ip"], "192.168.56.10")
        self.assertTrue(facts["elastomic_enabled"])
        self.assertEqual(set(facts["hosts"]), {"elastomic", "windows11"})


class DatasetTests(unittest.TestCase):
    def test_atomic_command_windows_and_linux(self):
        w = dataset.atomic_command("T1059.001", "windows", None)
        self.assertIn(r"C:\AtomicRedTeam\atomics", w)
        self.assertTrue(w.index("-GetPrereqs") < w.index("-Cleanup"))
        lnx = dataset.atomic_command("T1082", "linux", "1,2")
        self.assertIn("/opt/AtomicRedTeam/atomics", lnx)
        self.assertIn("-TestNumbers 1,2", lnx)

    def test_query_window_and_host(self):
        s = datetime(2026, 1, 1, tzinfo=timezone.utc)
        q = dataset.capture_query("WINDOWS11", s, s)
        self.assertEqual(q["bool"]["filter"][1], {"term": {"host.name": "windows11"}})
        self.assertEqual(q["bool"]["filter"][0]["range"]["@timestamp"]["gte"], "2026-01-01T00:00:00.000000Z")

    def test_attack_mapping(self):
        self.assertEqual(dataset.attack_mapping("t1059.001"),
                         {"technique": "T1059", "sub-technique": "001", "tactics": []})
        self.assertIsNone(dataset.attack_mapping("T1082")["sub-technique"])

    def test_metadata_yaml_shape(self):
        meta = dataset.metadata("x", ["T1082"], "Windows", "t", {"type": "Atomic Red Team", "name": "n",
                                "module": "T1082", "script": "a; b"}, datetime(2026, 1, 1), "d")
        text = dataset._yaml(meta)
        self.assertIn('title: "x"', text)
        self.assertIn('- technique: "T1082"', text)
        self.assertIn("    sub-technique: null", text)
        self.assertIn('datasets:\n  - type: "Host"', text)


def _ecar(i, obj, act, ts, props, **top):
    return {"timestamp_ms": ts, "id": f"id-{i}", "hostname": "WS-01", "object": obj, "action": act,
            "objectID": top.pop("objectID", f"obj-{i}"), "properties": props, **top}


class DefendTests(unittest.TestCase):
    def convert(self, rows, **kw):
        with tempfile.TemporaryDirectory() as d:
            host = Path(d) / "WS-01.corp.local"
            host.mkdir()
            (host / "ecar.json").write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
            return defend.convert_bundle(Path(d), **kw)

    def rows(self):
        exp, cmd = "C:\\Windows\\explorer.exe", "C:\\Windows\\System32\\cmd.exe"
        return [
            _ecar(1, "PROCESS", "CREATE", 1000, {"command_line": "explorer.exe", "image_path": exp,
                  "parent_image_path": "C:\\Windows\\winlogon.exe", "logon_id": "0x1"}, objectID="u-exp",
                  pid=10, ppid=1, principal="bob"),
            _ecar(2, "PROCESS", "CREATE", 2000, {"command_line": 'cmd.exe /c "dir x"', "image_path": cmd,
                  "parent_image_path": exp, "source_process_uuid": "u-exp"}, objectID="u-cmd", pid=20, ppid=10,
                  principal="bob"),
            _ecar(3, "FLOW", "CONNECT", 3000, {"src_ip": "10.0.0.5", "src_port": "5000", "dst_ip": "10.0.0.9",
                  "dst_port": "443", "protocol": "tcp", "direction": "OUTBOUND", "image_path": cmd},
                  actorID="u-cmd", pid=20, principal="bob"),
            _ecar(4, "FILE", "CREATE", 4000, {"file_path": "C:\\Temp\\a.ps1", "image_path": cmd}, actorID="u-cmd"),
            _ecar(5, "REGISTRY", "MODIFY", 5000, {"registry_key": "HKLM\\SOFTWARE\\X\\Run\\Evil",
                  "registry_value": "c:\\x.exe", "image_path": cmd}, actorID="u-cmd"),
            _ecar(6, "USER_SESSION", "LOGIN", 6000, {"outcome": "failure", "src_ip": "10.0.0.7"}, principal="eve"),
            _ecar(7, "PROCESS", "OPEN", 7000, {"image_path": cmd}),
        ]

    def test_mapping_and_ancestry(self):
        docs, skipped = self.convert(self.rows())
        by = {}
        for ds, d in docs:
            by.setdefault(ds, []).append(d)
        cmd = by["endpoint.events.process"][1]
        self.assertEqual(cmd["process"]["args"], ["cmd.exe", "/c", "dir x"])
        self.assertEqual(cmd["process"]["parent"]["name"], "explorer.exe")
        self.assertEqual(cmd["process"]["parent"]["entity_id"], by["endpoint.events.process"][0]["process"]["entity_id"])
        self.assertEqual(len(cmd["process"]["Ext"]["ancestry"]), 1)
        net = by["endpoint.events.network"][0]
        self.assertEqual((net["event"]["action"], net["network"]["direction"], net["destination"]["port"]),
                         (["connection_attempted"], "egress", 443))
        self.assertNotIn("command_line", net["process"])  # Defend carries it on process events only
        reg = by["endpoint.events.registry"][0]["registry"]
        self.assertEqual((reg["hive"], reg["key"], reg["value"]), ("HKLM", "SOFTWARE\\X\\Run", "Evil"))
        sec = by["endpoint.events.security"][0]
        self.assertEqual((sec["event"]["code"], sec["event"]["outcome"]), ("4625", "failure"))
        self.assertEqual(skipped["PROCESS OPEN"], 1)

    def test_deterministic_and_rebase(self):
        a, _ = self.convert(self.rows())
        b, _ = self.convert(self.rows())
        self.assertEqual(a, b)
        now = datetime(2030, 1, 1, tzinfo=timezone.utc)
        docs, _ = self.convert(self.rows(), rebase_to=now)
        self.assertEqual(docs[0][1]["@timestamp"], "2030-01-01T00:00:00.000Z")

    def test_purge_refuses_default_namespace(self):
        with self.assertRaises(ValueError):
            defend.purge(None, "default")

    def test_documents_use_own_namespace(self):
        docs, _ = self.convert(self.rows())
        self.assertTrue(all(d["data_stream"]["namespace"] == "evidenceforge" for _, d in docs))

    def test_compare_reports_gaps(self):
        docs, _ = self.convert(self.rows())
        real = [{"data_stream": {"dataset": "endpoint.events.process"}, "process": {"code_signature": {"status": "trusted"},
                 "pid": 1}}]
        rep = defend.compare((d for _, d in docs), real)["endpoint.events.process"]
        self.assertEqual(rep["missing"], ["process.code_signature.status"])
        self.assertEqual(rep["covered"], 1)


class ForgeTests(unittest.TestCase):
    def test_prepare_zeek_drops_empty_strings(self):
        out = json.loads(forge.prepare_line("zeek", '{"ts":1.5,"certificate.exponent":"","id":"F1"}', 2024))
        self.assertEqual(out, {"ts": 1.5, "id": "F1"})

    def test_prepare_asa_and_snort_gain_a_year(self):
        asa = "<166>May 14 12:00:18 fw %ASA-6-302013: Built inbound TCP connection 1"
        self.assertTrue(forge.prepare_line("cisco_asa", asa, 2024).startswith("<166>May 14 2024 12:00:18 fw"))
        self.assertTrue(forge.prepare_line("cisco_asa", "May  4 12:00:18 fw x", 2024).startswith("May  4 2024 12:00:18"))
        snort = "05/14-12:03:12.038830  [**] [1:384:1] PING [**]"
        self.assertTrue(forge.prepare_line("snort", snort, 2024).startswith("05/14/24-12:03:12.038830"))

    def test_sources_and_filters(self):
        self.assertEqual({p for _, p, _ in forge._wanted({"asa"})}, {"cisco_asa"})
        self.assertEqual(len(forge._wanted(None)), len(forge.SOURCES))
        with self.assertRaises(core.OlympusError):
            forge._wanted({"nope"})

    def test_syslog_5424_becomes_rfc3339_and_ufw_is_split(self):
        line = "<86>1 2024-05-14T13:04:57.231008Z WEB-BO-01 sshd 2356656 - - Connection from 1.2.3.4 port 1 on 5.6.7.8 port 22"
        self.assertEqual(forge.prepare_line("system", line, 2024),
                         "2024-05-14T13:04:57.231008Z WEB-BO-01 sshd[2356656]: Connection from 1.2.3.4 port 1 on 5.6.7.8 port 22")
        k = "<5>1 2024-05-14T12:00:21.5Z WEB-BO-01 kernel - - - [1.0] [UFW BLOCK] IN=ens192 SRC=1.1.1.1"
        self.assertEqual(forge.prepare_line("iptables", k, 2024), "2024-05-14T12:00:21.5Z WEB-BO-01 kernel: [1.0] [UFW BLOCK] IN=ens192 SRC=1.1.1.1")
        self.assertTrue(forge._LINE_FILTERS[("iptables", "log")](k))
        self.assertFalse(forge._LINE_FILTERS[("system", "syslog")](k))
        self.assertEqual({p for _, p, _ in forge._wanted({"syslog"})}, {"system", "iptables"})
        self.assertEqual([d for _, p, d in forge._wanted({"winsec"})], ["security"])  # not the syslog stream

    def test_proxy_line_becomes_squid_native(self):
        tunnel = ('10.44.10.22 - - [14/May/2024:12:03:21 +0000] "CONNECT media.akamai.net:443 HTTP/1.1" 200 - "-" "-" '
                  '"cs_bytes=293 wire_sc_bytes=247 proxy_action=tunnel tunnel_sc_bytes=16444 tunnel_duration_ms=3611"')
        self.assertEqual(forge.prepare_line("squid", tunnel, 2024),
                         "1715688201.000 3611 10.44.10.22 TCP_TUNNEL/200 16444 CONNECT media.akamai.net:443 - HIER_DIRECT/- -")
        deny = ('10.44.20.10 - NORTH\\bob [14/May/2024:13:29:36 +0000] "GET http://x.example/a HTTP/1.1" 403 575 "-" "-" '
                '"cs_bytes=2485 wire_sc_bytes=727 proxy_action=deny"')
        self.assertEqual(forge.prepare_line("squid", deny, 2024),
                         "1715693376.000 0 10.44.20.10 TCP_DENIED/403 727 GET http://x.example/a NORTH\\bob HIER_NONE/- -")

    def make_bundle(self, root: Path):
        (root / "data" / "zeek-1").mkdir(parents=True)
        (root / "data" / "fw").mkdir()
        (root / "COLLECTION_PROFILE.json").write_text(
            json.dumps({"collection_window": {"start": "2024-05-14T12:00:00Z"}}), encoding="utf-8")
        (root / "data" / "zeek-1" / "conn.json").write_text('{"ts":1.0,"uid":"C1"}\n\n{"ts":2.0,"uid":"C2"}\n', encoding="utf-8")
        (root / "data" / "fw" / "cisco_asa.log").write_text("May 14 12:00:18 fw %ASA-6-302013: x\n", encoding="utf-8")

    def test_records_and_documents(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            self.make_bundle(root)
            recs = list(forge.records(root))
            self.assertEqual([(r[0], r[1], r[2]) for r in recs],
                             [("zeek", "connection", "zeek-1")] * 2 + [("cisco_asa", "log", "fw")])
            self.assertEqual(len(list(forge.records(root, {"zeek"}, limit=1))), 1)
            start = forge.collection_start(root)
            doc = forge.document(*recs[2], start.year, "evidenceforge", start)
            self.assertEqual(doc["data_stream"]["dataset"], "cisco_asa.log")
            self.assertIn("May 14 2024 12:00:18", doc["message"])
            self.assertEqual(doc["labels"]["olympus_source"], "evidenceforge")

    def test_purge_refuses_default(self):
        with self.assertRaises(core.OlympusError):
            forge.purge(None, "default")
        with self.assertRaises(core.OlympusError):
            forge.ingest(None, Path("."), Path("."), "default")

    def test_install_wraps_and_templates_pipelines(self):
        class FakeEs:
            def __init__(self):
                self.puts = {}
            def call(self, method, path, body=None):
                self.puts[path] = body
                return {}
        with tempfile.TemporaryDirectory() as d:
            pkg = Path(d) / "snort"
            pipes = pkg / "data_stream" / "log" / "elasticsearch" / "ingest_pipeline"
            pipes.mkdir(parents=True)
            (pkg / "manifest.yml").write_text('name: snort\nversion: "1.2.3"\n', encoding="utf-8")
            (pipes / "default.yml").write_text('processors:\n- pipeline:\n    name: \'{{ IngestPipeline "json" }}\'\n', encoding="utf-8")
            (pipes / "json.yml").write_text("processors: []\n", encoding="utf-8")
            try:
                import yaml  # noqa: F401
            except ImportError:
                self.skipTest("PyYAML not installed")
            es = FakeEs()
            ids = forge.install_pipelines(es, Path(d), forge._wanted({"snort"}), offset_ms=1000)
            self.assertEqual(ids[("snort", "log")], "olympus-evidenceforge-snort.log")
            self.assertEqual(es.puts["/_ingest/pipeline/logs-snort.log-1.2.3"]["processors"][0]["pipeline"]["name"],
                             "logs-snort.log-1.2.3-json")
            wrapper = es.puts["/_ingest/pipeline/olympus-evidenceforge-snort.log"]["processors"]
            self.assertEqual(wrapper[0]["pipeline"]["name"], "logs-snort.log-1.2.3")
            self.assertEqual(wrapper[1]["script"]["params"]["offset_ms"], 1000)

    SYSMON = ("<Event xmlns='http://schemas.microsoft.com/win/2004/08/events/event'><System>"
              "<Provider Name='Microsoft-Windows-Sysmon' Guid='{5770385f-c22a-43e0-bf4c-06f5698ffbd9}'/>"
              "<EventID>22</EventID><Version>5</Version><Level>4</Level><Task>22</Task><Opcode>0</Opcode>"
              "<Keywords>0x8000000000000000</Keywords><TimeCreated SystemTime='2024-05-14T12:00:18.5713325Z'/>"
              "<EventRecordID>66</EventRecordID><Correlation/><Execution ProcessID='2384' ThreadID='2248'/>"
              "<Channel>Microsoft-Windows-Sysmon/Operational</Channel><Computer>WS-1.lab.local</Computer>"
              "<Security UserID='S-1-5-18'/></System><EventData><Data Name='UtcTime'>2024-05-14 12:00:18.569</Data>"
              "<Data Name='QueryName'>example.com</Data></EventData></Event>")

    def test_shift_stamp_keeps_precision(self):
        self.assertEqual(forge._shift_stamp("2024-05-14T12:00:18.5713325Z", 1500, "%Y-%m-%dT%H:%M:%S"),
                         "2024-05-14T12:00:20.0713325Z")
        self.assertEqual(forge._shift_stamp("2024-05-14 12:00:18.569", -700, "%Y-%m-%d %H:%M:%S"),
                         "2024-05-14 12:00:17.869")

    def test_winlog_document_matches_agent_shape(self):
        d = forge.winlog_document(self.SYSMON)
        w = d["winlog"]
        self.assertEqual((w["event_id"], w["record_id"], w["opcode"], w["level"]), ("22", 66, "Info", "information"))
        self.assertEqual(w["event_data"], {"UtcTime": "2024-05-14 12:00:18.569", "QueryName": "example.com"})
        self.assertEqual(w["user"], {"identifier": "S-1-5-18"})
        self.assertEqual((d["@timestamp"], d["event"]["code"], d["host"]["name"]),
                         ("2024-05-14T12:00:18.571Z", "22", "WS-1.lab.local"))
        self.assertNotIn("keywords", w)  # Sysmon events carry no audit keywords

    def test_winlog_document_audit_outcome_and_shift(self):
        sec = self.SYSMON.replace("0x8000000000000000", "0x8010000000000000")
        self.assertEqual(forge.winlog_document(sec)["event"]["outcome"], "failure")
        d = forge.winlog_document(self.SYSMON.replace("0x8000000000000000", "0x8020000000000000"), 2000)
        self.assertEqual((d["winlog"]["keywords"], d["event"]["outcome"]), (["Audit Success"], "success"))
        self.assertEqual(d["winlog"]["event_data"]["UtcTime"], "2024-05-14 12:00:20.569")
        self.assertIn("2024-05-14T12:00:20.5713325Z", d["event"]["original"])

    def test_xml_events_yield_compact_events(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "windows_event_sysmon.xml"
            f.write_text("<?xml version='1.0'?>\n<Events>\n" + self.SYSMON + "\n" + self.SYSMON + "\n</Events>\n", encoding="utf-8")
            evs = list(forge.xml_events(f))
            self.assertEqual(len(evs), 2)
            self.assertNotIn("\n", evs[0])
            self.assertEqual(forge.winlog_document(evs[1])["winlog"]["event_id"], "22")

    def test_link_pipelines_are_followed(self):
        class FakeEs:
            def __init__(self):
                self.puts = {}
            def call(self, method, path, body=None):
                self.puts[path] = body
                return {}
        try:
            import yaml  # noqa: F401
        except ImportError:
            self.skipTest("PyYAML not installed")
        with tempfile.TemporaryDirectory() as d:
            pkg = Path(d) / "windows"
            pipes = pkg / "data_stream" / "sysmon_operational" / "elasticsearch" / "ingest_pipeline"
            pipes.mkdir(parents=True)
            (pkg / "_dev" / "shared" / "ingest_pipeline").mkdir(parents=True)
            (pkg / "manifest.yml").write_text('version: 9.9.9\n', encoding="utf-8")
            (pkg / "_dev" / "shared" / "ingest_pipeline" / "sysmon_operational.yml").write_text(
                "processors:\n- set:\n    field: x\n    value: 1\n", encoding="utf-8")
            (pipes / "default.yml.link").write_text("../../../../_dev/shared/ingest_pipeline/sysmon_operational.yml abc123\n", encoding="utf-8")
            es = FakeEs()
            forge.install_pipelines(es, Path(d), forge._wanted({"sysmon"}), offset_ms=500)
            self.assertIn("/_ingest/pipeline/logs-windows.sysmon_operational-9.9.9", es.puts)
            # XML sources are shifted before conversion, so the wrapper must not shift them again
            wrapper = es.puts["/_ingest/pipeline/olympus-evidenceforge-windows.sysmon_operational"]["processors"]
            self.assertEqual(len(wrapper), 1)


class TruthTests(unittest.TestCase):
    WHEN = datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)

    def q(self, fmt, selector, host="dc-bo-01", sensor=False, until=None):
        return truth.build_query(fmt, "ns", host, sensor, selector, self.WHEN, 2.0, until)

    @staticmethod
    def terms(query):
        out = []
        def walk(n):
            if isinstance(n, dict):
                if "term" in n:
                    out.append(n["term"])
                for v in n.values():
                    walk(v)
            elif isinstance(n, list):
                for v in n:
                    walk(v)
        walk(query)
        return out

    def test_zeek_selector_maps_to_ecs_and_skips_host_for_sensors(self):
        index, query, approx = self.q("zeek_http", {"uid": "C1", "trans_depth": 1}, "zeek-bo-core", sensor=True)
        self.assertEqual(index, "logs-zeek.http-ns")
        self.assertIn({"zeek.session_id": "C1"}, self.terms(query))
        self.assertIn({"zeek.http.trans_depth": "1"}, self.terms(query))
        self.assertNotIn("prefix", json.dumps(query))
        self.assertFalse(approx)

    def test_asa_matches_either_orientation(self):
        _, query, _ = self.q("cisco_asa", {"msg_id": 302014, "src_ip": "1.1.1.1", "src_port": 5, "dst_ip": "2.2.2.2", "dst_port": 80},
                             "fw", sensor=True)
        t = self.terms(query)
        self.assertIn({"source.ip": "1.1.1.1"}, t)
        self.assertIn({"source.ip": "2.2.2.2"}, t)  # the swapped reading
        self.assertIn({"event.code": "302014"}, t)

    def test_sysmon_and_security_field_quirks(self):
        _, q1, _ = self.q("windows_event_sysmon", {"EventID": 3, "Initiated": "false", "DestAddress|DestinationIp": "10.0.0.1"})
        self.assertIn({"network.direction": "ingress"}, self.terms(q1))
        self.assertIn({"destination.ip": "10.0.0.1"}, self.terms(q1))
        _, q2, _ = self.q("windows_event_security", {"EventID": 4688, "ProcessId": 7, "NewProcessId": 9})
        t = self.terms(q2)
        self.assertIn({"process.parent.pid": "7"}, t)  # the creator, not the new process
        self.assertIn({"process.pid": "9"}, t)
        self.assertIn("prefix", json.dumps(q2))        # host filter, case-insensitive

    def test_ecar_mapping_and_approximation(self):
        index, query, approx = self.q("ecar", {"object": "FLOW", "action": "CONNECT", "direction": "INBOUND",
                                               "src_ip": "1.1.1.1", "dst_port": 445})
        self.assertEqual(index, "logs-endpoint.events.network-ns")
        self.assertIn({"event.action": "connection_accepted"}, self.terms(query))
        self.assertFalse(approx)
        _, q2, a2 = self.q("ecar", {"object": "PROCESS", "action": "CREATE", "objectID": "u-1", "pid": 4})
        self.assertIn({"process.entity_id": defend.Host("dc-bo-01", "").entity("u-1")}, self.terms(q2))
        self.assertFalse(a2)
        _, _, a3 = self.q("ecar", {"object": "MODULE", "action": "LOAD", "objectID": "m-1", "pid": 4})
        self.assertTrue(a3)  # the mirror carries no module ids, so the match is only "same host, pid and time"
        self.assertIsInstance(self.q("ecar", {"object": "PROCESS", "action": "OPEN"}), str)

    def test_unknown_selector_and_format_are_reported(self):
        self.assertIsInstance(self.q("zeek_conn", {"nope": 1}, sensor=True), str)
        self.assertIsInstance(self.q("bash_history", {"user": "nina"}), str)

    def test_syslog_contains_and_web_selectors(self):
        _, q, _ = truth.build_query("syslog", "ns", "web-bo-01", False, {"app_name": "sshd"}, self.WHEN, 0,
                                    contains=["Connection from 1.2.3.4 port 5"])
        self.assertIn({"process.name": "sshd"}, self.terms(q))
        self.assertIn({"match_phrase": {"message": "Connection from 1.2.3.4 port 5"}}, q["bool"]["filter"])
        idx, w, _ = self.q("web_access", {"client_ip": "1.1.1.1", "method": "GET", "url|path": "/a"}, "web-bo-01")
        self.assertEqual(idx, "logs-apache.access-ns")
        self.assertIn({"url.path": "/a"}, self.terms(w))
        self.assertIn({"url.original": "/a"}, self.terms(w))

    def test_later_instants_widen_the_window(self):
        _, narrow, _ = self.q("zeek_conn", {"uid": "C"}, sensor=True)
        _, wide, _ = self.q("zeek_conn", {"uid": "C"}, sensor=True, until=self.WHEN + timedelta(hours=1))
        rng = lambda q: q["bool"]["filter"][-1]["range"]["@timestamp"]["lte"]
        self.assertGreater(rng(wide), rng(narrow))

    def test_purge_refuses_default(self):
        with self.assertRaises(core.OlympusError):
            truth.purge(None, "default")


class LudusTests(unittest.TestCase):
    CFG = {
        "versions": {"elastic": "9.5.7", "atomics": "master"},
        "lab": {"name": "olympus", "domain": "olympus.lab", "timezone": "UTC", "network_cidr": "192.168.56.0/24"},
        "vars": {"defender_mode": "exclusions"},
        "vms": {
            "elastomic": {"enabled": True, "os": "linux", "hostname": "elastomic", "ip": "192.168.56.10",
                          "memory": 6144, "cpus": 4, "roles": ["common", "docker", "elastomic_stack"]},
            "windows11": {"enabled": True, "os": "windows", "hostname": "windows11", "ip": "192.168.56.11",
                          "memory": 4096, "cpus": 2,
                          "modules": ["lab_network", "windows_hardening", "sysmon", "elastic_agent_enroll",
                                      "atomic_red_team", "caldera_agent"]},
            "rocky9": {"enabled": True, "os": "linux", "hostname": "rocky9", "ip": "192.168.56.12",
                       "memory": 1536, "cpus": 1,
                       "roles": ["common", "victim_services", "elastic_agent", "atomic_red_team"]},
            "redops": {"enabled": False, "os": "linux", "hostname": "redops", "ip": "192.168.56.20",
                       "memory": 3072, "cpus": 2, "roles": ["common", "caldera"]},
        },
    }
    SECRETS = {"elastic_password": "pw-e", "samba_decoy_password": "pw-s"}

    def build(self, cfg=None, templates=None):
        return ludus.build_range(cfg or self.CFG, self.SECRETS, templates)

    def test_every_enabled_vm_becomes_an_entry_with_ludus_addressing(self):
        rng, _ = self.build()
        by = {e["vm_name"]: e for e in rng["ludus"]}
        self.assertEqual(list(by), ["{{ range_id }}-elastomic", "{{ range_id }}-windows11", "{{ range_id }}-rocky9"])
        self.assertEqual({e["ip_last_octet"] for e in by.values()}, {10, 11, 12})
        self.assertTrue(all(e["vlan"] == 10 for e in by.values()))
        self.assertEqual(by["{{ range_id }}-elastomic"]["ram_gb"], ludus.ELASTIC_MIN_RAM_GB)
        self.assertEqual(rng["router"]["template"], ludus.ROUTER_TEMPLATE)
        self.assertTrue(by["{{ range_id }}-windows11"]["windows"] is not None)
        self.assertTrue(by["{{ range_id }}-rocky9"]["linux"])

    def test_elastic_roles_and_agent_dependency(self):
        rng, notes = self.build()
        by = {e["vm_name"]: e for e in rng["ludus"]}
        server = by["{{ range_id }}-elastomic"]
        self.assertEqual(server["roles"], [ludus.ELASTIC_SERVER_ROLE])
        self.assertEqual(server["role_vars"]["ludus_elastic_password"], "pw-e")
        self.assertEqual(server["role_vars"]["ludus_elastic_stack_version"], ludus.ELASTIC_VERSION)
        rng2, notes2 = ludus.build_range(self.CFG, self.SECRETS, elastic_version="9.5.7")
        self.assertEqual(rng2["ludus"][0]["role_vars"]["ludus_elastic_stack_version"], "9.5.7")
        self.assertTrue(any("9.4.2" in n for n in notes))
        agent = by["{{ range_id }}-windows11"]["roles"][0]
        self.assertEqual(agent["name"], ludus.ELASTIC_AGENT_ROLE)
        self.assertEqual(agent["depends_on"], [{"vm_name": "{{ range_id }}-elastomic", "role": ludus.ELASTIC_SERVER_ROLE}])
        self.assertTrue(by["{{ range_id }}-windows11"]["role_vars"]["ludus_elastic_install_sysmon"])

    def test_only_what_ludus_lacks_is_packaged(self):
        rng, notes = self.build()
        by = {e["vm_name"]: e for e in rng["ludus"]}
        win = by["{{ range_id }}-windows11"]["role_vars"]
        self.assertEqual(win["olympus_modules"], ["windows_hardening", "atomic_red_team"])
        lin = by["{{ range_id }}-rocky9"]["role_vars"]
        self.assertEqual(lin["olympus_roles"], ["victim_services", "atomic_red_team"])
        self.assertEqual(lin["olympus_secrets"], {"samba_decoy_password": "pw-s"})
        self.assertFalse(any("lab_network" in n or "sysmon" in n for n in notes))

    def test_caldera_server_and_agent_use_community_roles(self):
        cfg = json.loads(json.dumps(self.CFG))
        cfg["vms"]["redops"]["enabled"] = True
        cfg["versions"]["caldera"] = "5.3.0"
        cfg["vars"]["caldera_agent"] = True
        rng, notes = ludus.build_range(cfg, {**self.SECRETS, "caldera_admin_password": "pw-c"})
        by = {e["vm_name"]: e for e in rng["ludus"]}
        red = by["{{ range_id }}-redops"]
        self.assertIn(ludus.CALDERA_SERVER_ROLE, red["roles"])
        self.assertEqual(red["role_vars"]["ludus_caldera_admin_pwd"], "pw-c")
        self.assertEqual(red["role_vars"]["ludus_caldera_branch"], "5.3.0")
        self.assertNotIn("olympus_linux", red["roles"])
        win = by["{{ range_id }}-windows11"]["roles"]
        self.assertIn(ludus.CALDERA_SERVER_ROLE, ludus.galaxy_roles(rng))
        self.assertNotIn("frack113.ludus_caldera_agent", ludus.galaxy_roles(rng))
        rv = by["{{ range_id }}-windows11"]["role_vars"]
        self.assertIn("caldera_agent", rv["olympus_modules"])
        self.assertEqual(rv["olympus_caldera_target"], "10.20")
        self.assertEqual(rv["olympus_caldera_port"], 8888)

    def test_caldera_agent_skipped_without_server_or_flag(self):
        _, notes = self.build()
        self.assertFalse(any("caldera" in n for n in notes))
        cfg = json.loads(json.dumps(self.CFG))
        cfg["vars"]["caldera_agent"] = True
        rng, notes = ludus.build_range(cfg, self.SECRETS)
        self.assertTrue(any("caldera_agent needs" in n for n in notes))

    def test_template_override_and_octet_collision(self):
        rng, _ = self.build(templates={"rocky9": "rocky-9-x64-server-template"})
        self.assertEqual(rng["ludus"][2]["template"], "rocky-9-x64-server-template")
        cfg = json.loads(json.dumps(self.CFG))
        cfg["vms"]["rocky9"]["ip"] = "192.168.56.11"
        with self.assertRaises(core.OlympusError):
            ludus.build_range(cfg, self.SECRETS)

    def test_render_and_deploy_commands(self):
        rng, _ = self.build()
        text = ludus.render(rng)
        self.assertTrue(text.startswith(ludus.SCHEMA))
        cmds = ludus.deploy_commands(Path("r"), Path("c.yml"), "user-defined-roles")
        self.assertEqual(cmds[0][:5], ["ludus", "ansible", "role", "add", "-d"])
        self.assertEqual(cmds[-1], ["ludus", "range", "deploy", "-t", "user-defined-roles"])
        as_user = ludus.deploy_commands(Path("r"), Path("c.yml"), None, ["a.b"], user="OLY")
        self.assertTrue(all(c[:3] == ["ludus", "--user", "OLY"] for c in as_user))

    def test_package_vendors_roles_and_modules(self):
        with tempfile.TemporaryDirectory() as t:
            out = ludus.package(Path(t) / "roles")
            self.assertTrue((out / "olympus_linux" / "vendor" / "victim_services" / "tasks" / "main.yml").exists())
            self.assertTrue((out / "olympus_windows" / "files" / "modules" / "windows_hardening.ps1").exists())


class AttackTests(unittest.TestCase):
    ATOMIC = """attack_technique: T1082
display_name: System Information Discovery
atomic_tests:
- name: needs files
  supported_platforms: [windows]
  executor: {name: command_prompt, command: 'run $PathToAtomicsFolder\\x.bat'}
- name: no default
  supported_platforms: [windows]
  input_arguments: {out: {default: ''}}
  executor: {name: command_prompt, command: 'dir > #{out}'}
- name: sysinfo
  supported_platforms: [windows]
  input_arguments: {file: {default: 'C:\\t.txt'}}
  executor:
    name: command_prompt
    command: |
      systeminfo
      dir > #{file}
- name: linux one
  supported_platforms: [linux]
  executor: {name: sh, command: uname -a}
"""
    ABILITIES = """- id: aaa
  name: Find files
  tactic: collection
  technique: {attack_id: T1005, name: Data from Local System}
  platforms:
    windows:
      psh,pwsh:
        command: |
          Get-ChildItem C:\\Users -Include *.#{file.sensitive.extension};
          exit 0;
    linux:
      sh:
        command: |
          find / -name '*.#{file.sensitive.extension}'
- id: bbb
  name: Stage
  tactic: collection
  technique: {attack_id: T1074.001, name: Staged}
  platforms:
    windows:
      psh:
        command: |
          Copy-Item #{host.file.path[filters(max=3)]} #{host.dir.staged[filters(max=1)]}
- id: ccc
  name: Needs unknown
  tactic: discovery
  technique: {attack_id: T1087, name: Accounts}
  platforms:
    windows:
      cmd:
        command: |
          net user #{mystery.fact}
"""
    ADVERSARY = "id: adv1\nname: Demo\natomic_ordering:\n  - aaa\n  - bbb\n  - ccc\n  - zzz\n"
    SOURCE = """facts:
  - {trait: file.sensitive.extension, value: exe}
  - {trait: file.sensitive.extension, value: wav}
rules:
  - {action: DENY, trait: file.sensitive.extension, match: '.*'}
  - {action: ALLOW, trait: file.sensitive.extension, match: wav}
"""
    BASE = {"name": "base", "environment": {"domain": "corp.example",
            "users": [{"username": "ann"}], "systems": [{"hostname": "WS-1", "os": "Windows 10"},
                                                        {"hostname": "LX-1", "os": "Ubuntu 22.04"}]},
            "storyline": [{"id": "old"}]}

    def setUp(self):
        import tempfile as tf
        self.tmp = tf.TemporaryDirectory()
        root = Path(self.tmp.name)
        (root / "atomics" / "T1082").mkdir(parents=True)
        (root / "atomics" / "T1082" / "T1082.yaml").write_text(self.ATOMIC, encoding="utf-8")
        data = root / "data"
        for sub in ("abilities/collection", "adversaries", "sources"):
            (data / sub).mkdir(parents=True)
        (data / "abilities/collection/a.yml").write_text(self.ABILITIES, encoding="utf-8")
        (data / "adversaries/adv1.yml").write_text(self.ADVERSARY, encoding="utf-8")
        (data / "sources/ed32b9c3-9593-4c33-b0db-e2007315096b.yml").write_text(self.SOURCE, encoding="utf-8")
        self.root = root
        self.stock = root

    def tearDown(self):
        self.tmp.cleanup()

    def test_atomic_picks_first_runnable_test_and_skips_unrunnable(self):
        steps, notes = attack.atomic_steps(self.root, "T1082", "windows")
        self.assertEqual(len(steps), 1)
        self.assertIn("sysinfo", steps[0]["name"])
        self.assertEqual([e["command_line"] for e in steps[0]["events"]],
                         ["cmd.exe /c systeminfo", "cmd.exe /c dir > C:\\t.txt"])
        self.assertEqual(steps[0]["technique"], "T1082 - System Information Discovery")
        self.assertEqual(len(notes), 2)  # the two tests passed over are reported
        self.assertEqual(attack.atomic_steps(self.root, "T1082", "windows", [1])[1][0].split(": ")[1][:7], "skipped")
        steps, _ = attack.atomic_steps(self.root, "T1082", "linux")
        self.assertEqual(steps[0]["events"][0]["command_line"], "sh -c 'uname -a'")
        with self.assertRaises(core.OlympusError):
            attack.atomic_steps(self.root, "T9999", "windows")

    def test_caldera_resolves_facts_and_reports_skips(self):
        facts = attack.runtime_facts("windows", "ann", "WS-1", "corp.example")
        steps, notes, adv = attack.caldera_steps(self.stock, "adv1", "windows", facts)
        self.assertEqual(adv["name"], "Demo")
        self.assertEqual([s["name"] for s in steps], ["Find files (Caldera collection)", "Stage (Caldera collection)"])
        ps = steps[0]["events"][0]["command_line"]
        self.assertTrue(ps.startswith("powershell.exe -NoProfile -Command "))
        self.assertIn("*.wav", ps)  # the exe fact is denied by the source's rules, wav allowed
        self.assertIn("exit 0", ps)
        self.assertIn("C:\\Users\\ann\\staged", steps[1]["events"][0]["command_line"])
        self.assertTrue(any("mystery.fact" in n for n in notes))
        self.assertTrue(any("zzz" in n for n in notes))
        self.assertEqual(attack.caldera_steps(self.stock, "adv1", "linux", facts)[1][0].split(": ")[0], "Stage")

    def test_compile_builds_storyline(self):
        steps, _ = attack.atomic_steps(self.root, "T1082", "windows")
        sc = attack.compile_scenario(self.BASE, steps, "ws-1", "ann", "+2h", "90s", "n", "d")
        self.assertEqual([e["id"] for e in sc["storyline"]], ["atk-000", "atk-001"])  # base storyline dropped
        self.assertEqual(sc["storyline"][0]["events"][0]["type"], "logon")
        self.assertEqual((sc["storyline"][0]["time"], sc["storyline"][1]["time"]), ("+2h", "+2h1m"))
        self.assertEqual(sc["storyline"][1]["events"][0]["technique"], steps[0]["technique"])
        self.assertNotIn("technique", sc["storyline"][1]["events"][1])
        linux = attack.compile_scenario(self.BASE, steps, "LX-1", "ann", "+1h", "1m", "n", "d", True, "10.0.0.9")
        self.assertEqual([e["id"] for e in linux["storyline"]], ["old", "atk-000", "atk-001"])
        self.assertEqual(linux["storyline"][1]["events"][0], {"type": "ssh_session", "source_ip": "10.0.0.9",
                                                              "technique": "T1021.004 - Remote Services: SSH"})
        with self.assertRaises(core.OlympusError):
            attack.compile_scenario(self.BASE, steps, "WS-1", "mallory", "+1h", "1m", "n", "d")
        with self.assertRaises(core.OlympusError):
            attack.compile_scenario(self.BASE, steps, "NOPE", "ann", "+1h", "1m", "n", "d")

    def test_offsets_round_trip(self):
        self.assertEqual(attack.offset(attack.parse_span("+1h5m30s")), "+1h5m30s")
        self.assertEqual(attack.offset(90), "+1m30s")
        with self.assertRaises(core.OlympusError):
            attack.parse_span("soon")


class FakeProbe(prereqs.Probe):
    def __init__(self, tools=(), paths=(), outputs=None, py=(3, 12, 0), free=500.0, kvm=True):
        self.python = py
        self.tools, self.paths, self.outputs, self.free, self.kvm = set(tools), set(paths), outputs or {}, free, kvm

    def which(self, name):
        return "/usr/bin/" + name if name in self.tools else None

    def exists(self, path):
        return path in self.paths or path.endswith(prereqs.WINDOWS_ISO) and "iso" in self.paths

    def output(self, cmd):
        return self.outputs.get(" ".join(cmd), "")

    def free_gb(self):
        return self.free

    def can_open(self, path):
        return self.kvm


class PrereqTests(unittest.TestCase):
    def failed(self, reports):
        return [c.label for r in reports for c in r.checks if not c.ok and c.required]

    def test_linux_qemu_windows11_lists_everything_missing(self):
        p = FakeProbe(tools={"apt-get"}, kvm=False)
        reports = prereqs.run_checks("linux", "amd64", "qemu", ["windows11"], False, p)
        missing = " | ".join(self.failed(reports))
        for word in ("vagrant", "packer", "qemu-system", "kvm", "virsh", "libvirt group", "ISO-creation", "OVMF",
                     "swtpm", "Windows 11 Enterprise"):
            self.assertIn(word, missing)
        line = prereqs.install_line(reports, "apt")
        self.assertTrue(line.startswith("sudo apt install "))
        for pkg in ("xorriso", "ovmf", "swtpm", "qemu-system-x86", "libvirt-dev", "rsync"):
            self.assertIn(pkg, line)

    def test_ready_linux_virtualbox_host_passes(self):
        p = FakeProbe(tools={"apt-get", "git", "vagrant", "rsync", "packer", "VBoxManage", "xorriso"},
                      paths={"iso"}, outputs={"packer version": "Packer v1.16.1"})
        reports = prereqs.run_checks("linux", "amd64", "virtualbox", ["windows11"], False, p)
        self.assertEqual(self.failed(reports), [])
        self.assertEqual(prereqs.install_line(reports, "apt"), "")
        self.assertTrue(prereqs.render(reports)[1])

    def test_windows11_needs_packer_1_16_but_rocky_only_1_10(self):
        p = FakeProbe(tools={"git", "vagrant", "rsync", "packer", "VBoxManage"},
                      outputs={"packer version": "Packer v1.12.0"})
        self.assertTrue(any("packer" in c for c in
                            self.failed(prereqs.run_checks("linux", "amd64", "virtualbox", ["windows11"], False, p))))
        self.assertFalse(any("packer" in c for c in
                             self.failed(prereqs.run_checks("linux", "amd64", "virtualbox", ["rocky9"], False, p))))

    def test_deploy_only_skips_build_checks_and_old_python_warns(self):
        p = FakeProbe(tools={"git", "vagrant", "rsync", "VBoxManage"}, py=(3, 9, 5))
        reports = prereqs.run_checks("linux", "amd64", "virtualbox", ["windows11"], True, p)
        self.assertEqual(len(reports), 2)
        self.assertEqual(self.failed(reports), [])
        self.assertTrue(any("recommended" in c.label for r in reports for c in r.checks))

    def test_dnf_hosts_get_dnf_packages(self):
        p = FakeProbe(tools={"dnf"})
        reports = prereqs.run_checks("linux", "amd64", "qemu", ["windows11"], False, p)
        self.assertTrue(prereqs.install_line(reports, "dnf").startswith("sudo dnf install "))

    def test_parser_accepts_prereq_options(self):
        a = build_parser().parse_args(["prereqs", "--provider", "qemu", "--box", "windows11", "--deploy-only"])
        self.assertEqual((a.provider, a.box, a.deploy_only), ("qemu", ["windows11"], True))


class ParserTests(unittest.TestCase):
    def test_commands_parse(self):
        p = build_parser()
        self.assertEqual(p.parse_args(["up", "-s", "baseline", "--tags", "sysmon"]).scenario, "baseline")
        self.assertEqual(p.parse_args(["build", "rocky9", "--provider", "qemu"]).provider, "qemu")
        a = p.parse_args(["dataset", "run", "-t", "T1082", "-t", "T1059.001"])
        self.assertEqual(a.technique, ["T1082", "T1059.001"])
        self.assertEqual(p.parse_args(["dataset", "defend", "--ecar", "x", "--rebase-now"]).action, "defend")
        a = p.parse_args(["dataset", "forge", "--bundle", "b", "--packages", "p", "--only", "zeek,asa"])
        self.assertEqual((a.action, a.bundle, a.only), ("forge", "b", "zeek,asa"))
        self.assertEqual(p.parse_args(["dataset", "truth", "--bundle", "b", "--no-label"]).no_label, True)



class HelpTests(unittest.TestCase):
    def test_every_command_is_explained_and_grouped_once(self):
        sub = next(a for a in build_parser()._actions if isinstance(a, argparse._SubParsersAction))
        grouped = [n for _, names in helptext.GROUPS for n in names]
        self.assertEqual(sorted(grouped), sorted(sub.choices))
        self.assertEqual(sorted(helptext.HELP), sorted(sub.choices))
        for name, parser in sub.choices.items():
            text = " ".join(parser.format_help().split())
            self.assertIn(" ".join(helptext.HELP[name][1].split()), text)

    def test_no_command_without_a_terminal_prints_help(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), mock.patch("sys.stdin", io.StringIO()):
            self.assertEqual(cli.main([]), 2)
        self.assertIn("Boxes (the VM images)", out.getvalue())


class Recorder:
    """Stands in for core.run: records the commands instead of running them."""

    def __init__(self, fail=(), stdout=""):
        self.calls, self.envs, self.fail, self.stdout = [], [], fail, stdout

    def __call__(self, cmd, cwd=None, env=None, check=True, capture=False):
        self.calls.append(cmd)
        self.envs.append(env or {})
        code = int(any(f in " ".join(cmd) for f in self.fail))
        if code and check:
            raise core.OlympusError("command failed")
        return subprocess.CompletedProcess(cmd, code, self.stdout, "")


class CommandTests(unittest.TestCase):
    def run_cli(self, *argv, **kw):
        rec = Recorder(**kw)
        with mock.patch.object(core, "run", rec), mock.patch.object(cli, "run", rec), \
                contextlib.redirect_stderr(io.StringIO()) as err, contextlib.redirect_stdout(io.StringIO()):
            code = cli.main(list(argv))
        return code, rec, err.getvalue()

    def build(self, *argv, **kw):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "_output").mkdir()
            for b in ("elastomic", "rocky9", "windows11"):
                (Path(d) / "_output" / f"virtualbox-olympus-{b}-x86_64-1.box").touch()
            with mock.patch.object(cli, "PACKER", Path(d)):
                return self.run_cli("build", *argv, "--provider", "virtualbox", "--arch", "x86_64", **kw)

    def test_build_several_boxes_in_order(self):
        code, rec, _ = self.build("elastomic", "rocky9", "elastomic")
        self.assertEqual(code, 0)
        self.assertEqual([a for c in rec.calls for a in c if a.startswith("-only")],
                         ["-only=virtualbox-iso.elastomic", "-only=virtualbox-iso.rocky9"])
        self.assertEqual([c[5] for c in rec.calls if c[1:3] == ["box", "add"]], ["olympus/elastomic", "olympus/rocky9"])

    def test_build_goes_on_after_a_failure_and_reports_it(self):
        code, rec, err = self.build("elastomic", "rocky9", fail=["iso.elastomic"])
        self.assertEqual(code, 2)
        self.assertIn("failed: elastomic; built: rocky9", err)

    def test_lifecycle_verbs(self):
        for argv, want in [
            (["reboot", "rocky9"], ["reload", "rocky9", "--no-provision"]),
            (["reboot", "rocky9", "--provision"], ["reload", "rocky9", "--provision"]),
            (["suspend"], ["suspend"]),
            (["resume", "rocky9"], ["resume", "rocky9", "--no-provision"]),
            (["up", "--provider", "vmware"], ["up", "--provider", "vmware_desktop"]),
            (["snapshot", "restore", "rocky9"], ["snapshot", "restore", "rocky9", "clean", "--no-provision"]),
        ]:
            _, rec, _ = self.run_cli(*argv)
            self.assertEqual(rec.calls[-1][1:], want)

    def test_provider_reaches_the_vagrantfile_for_every_call(self):
        _, rec, _ = self.run_cli("provision", "rocky9", "--provider", "virtualbox")
        self.assertEqual(len(rec.calls), 2)  # rsync, then provision
        self.assertTrue(all(e["VAGRANT_DEFAULT_PROVIDER"] == "virtualbox" for e in rec.envs))

    LISTING = ("bento/ubuntu-24.04 (virtualbox, 202510.26.0, (amd64))\n"
               "olympus/rocky9     (virtualbox, 0, (amd64))\nolympus/rocky9     (vmware_desktop, 0, (amd64))\n")

    def test_nuke_only_removes_olympus_boxes(self):
        code, rec, _ = self.run_cli("nuke", "--force", stdout=self.LISTING)
        self.assertEqual(code, 0)
        self.assertEqual(rec.calls[1][1:], ["destroy", "--force"])
        self.assertEqual([(c[3], c[5]) for c in rec.calls[2:]],
                         [("olympus/rocky9", "virtualbox"), ("olympus/rocky9", "vmware_desktop")])

    def test_nuke_needs_the_word_and_stops_if_destroy_fails(self):
        with mock.patch("builtins.input", return_value="y"):
            code, rec, _ = self.run_cli("nuke", stdout=self.LISTING)
        self.assertEqual((code, len(rec.calls)), (1, 1))
        code, rec, _ = self.run_cli("nuke", "--force", stdout=self.LISTING, fail=["destroy"])
        self.assertEqual((code, len(rec.calls)), (2, 2))

    def test_states_from_vagrant(self):
        out = "1,rocky9,metadata,provider,virtualbox\n2,rocky9,state,running\n2,,ui,info,x\n3,redops,state,not_created\n"
        self.assertEqual(core.parse_states(out), {"rocky9": "running", "redops": "not_created"})


class FakeTerm:
    def __init__(self, size=(80, 24)):
        self.keys, self.frames, self.dims = [], [], size

    def size(self):
        return self.dims

    def draw(self, lines):
        self.frames.append(lines)

    def key(self):
        return self.keys.pop(0)

    def open(self):
        pass

    close = open


class MenuTests(unittest.TestCase):
    STATES = {"elastomic": "running", "windows11": "not_created", "rocky9": "running"}

    def drive(self, label, keys, provider="virtualbox", states=None, scenario=None):
        """Pick one entry, press keys, and return (commands run, screens)."""
        term, ran = FakeTerm(), []
        menu = tui.Menu(term, lambda argv: ran.append(argv) or 0, pause=lambda _: None)
        menu.provider, menu.scenario = provider, scenario
        entry = next(e for _, es in tui.SECTIONS for e in es if e.label == label)
        term.keys = list(keys)
        with mock.patch.object(tui, "vm_states", lambda *a: dict(states or self.STATES)), \
                contextlib.redirect_stdout(io.StringIO()):
            menu.launch(entry)
        self.assertEqual(term.keys, [], "keys left over")
        for argv in ran:
            build_parser().parse_args(argv)  # what the menu builds is always a valid command
        return ran, term.frames

    def test_build_several(self):
        ran, frames = self.drive("Build boxes", ["enter", "space", "down", "space", "enter", "enter"])
        self.assertEqual(ran, [["build", "elastomic", "rocky9", "--provider", "virtualbox"]])
        last = "\n".join(frames[-1])
        self.assertIn("olympus", last)
        self.assertIn("build elastomic rocky9 --provider virtualbox", last)
        self.assertIn("packer build", last)

    def test_build_asks_for_a_hypervisor_when_auto(self):
        ran, _ = self.drive("Build boxes", ["a", "enter", "down", "enter", "enter"], provider="auto")
        self.assertEqual(ran, [["build", "elastomic", "rocky9", "windows11", "--provider", "virtualbox"]])

    def test_provision_ticks_running_vms(self):
        ran, _ = self.drive("Provision VMs", ["enter", "enter"], scenario="baseline")
        self.assertEqual(ran, [["provision", "elastomic", "rocky9", "--scenario", "baseline", "--provider", "virtualbox"]])

    def test_going_back_runs_nothing(self):
        self.assertEqual(self.drive("Provision VMs", ["back"])[0], [])
        self.assertEqual(self.drive("Provision VMs", ["enter", "back"])[0], [])

    def test_deleting_starts_unticked_and_needs_y(self):
        ran, frames = self.drive("Delete VMs", ["enter", "space", "enter", "enter", "y"], provider="auto")
        self.assertEqual(ran, [["destroy", "elastomic", "--force"]])
        self.assertTrue(any(line.startswith("!") for line in frames[-1]))

    def test_no_vm_in_a_fitting_state(self):
        ran, frames = self.drive("Resume VMs", ["enter"])
        self.assertEqual(ran, [])
        self.assertIn("No VM is in the right state", " ".join(frames[-1]))

    def test_every_entry_gives_a_valid_command(self):
        states = {"elastomic": "running", "rocky9": "saved"}
        for _, entries in tui.SECTIONS:
            for e in entries:
                picks = e.label not in ("Check this computer", "List boxes", "Show VM status", "Clear alerts", "Clear all data",
                                        "Show URLs and passwords", "Check Elasticsearch and Kibana", "Delete all VMs and boxes")
                keys = (["a", "enter"] if e.label in ("Build boxes", "Go back to the snapshot", "Delete VMs") else
                        ["enter"] if picks else []) + ["y" if e.danger else "enter"]
                with self.subTest(e.label):
                    self.assertEqual(len(self.drive(e.label, keys, states=states)[0]), 1)

    def test_selected_row_and_keys_stay_on_a_small_screen(self):
        term = FakeTerm((60, 16))
        menu = tui.Menu(term, lambda argv: 0)
        term.keys = ["down"] * 25 + ["q"]
        menu.loop()
        for frame in term.frames:
            self.assertLessEqual(len(frame), 16)
            self.assertTrue(any(line.startswith(">") for line in frame))
            self.assertIn("Q quit", frame[-1])

    def test_choosing_default_overrides_the_environment(self):
        with mock.patch.dict(os.environ, {"OLYMPUS_SCENARIO": "linux-only"}):
            term = FakeTerm()
            menu = tui.Menu(term, lambda argv: 0)
            self.assertEqual(menu.scenario, "linux-only")
            term.keys = ["enter"]
            menu.pick_scenario()
            self.assertIsNone(menu.scenario)
            self.assertNotIn("OLYMPUS_SCENARIO", os.environ)


if __name__ == "__main__":
    unittest.main()
