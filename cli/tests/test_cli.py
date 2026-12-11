"""Unit tests for the pure parts of the CLI (no VMs needed): python -m unittest discover cli/tests"""
import json
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from olympus import core, dataset  # noqa: E402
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


class ParserTests(unittest.TestCase):
    def test_commands_parse(self):
        p = build_parser()
        self.assertEqual(p.parse_args(["up", "-s", "baseline", "--tags", "sysmon"]).scenario, "baseline")
        self.assertEqual(p.parse_args(["build", "rocky9", "--provider", "qemu"]).provider, "qemu")
        a = p.parse_args(["dataset", "run", "-t", "T1082", "-t", "T1059.001"])
        self.assertEqual(a.technique, ["T1082", "T1059.001"])


if __name__ == "__main__":
    unittest.main()
