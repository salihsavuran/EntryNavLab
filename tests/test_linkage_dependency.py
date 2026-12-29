from __future__ import annotations

import json
import random
import tempfile
import unittest
from pathlib import Path

from tools.linkage_dependency import (
    LinkageDependencyError,
    REPORT_SCHEMA,
    analyze_dependency_graph,
    load_dependency_graph,
    parse_dependency_graph,
)

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests/fixtures/linkage/dependency_graph.json"


class LinkageDependencyTests(unittest.TestCase):
    def test_first_unresolved_edge_and_blocker_paths_for_each_root(self) -> None:
        graph = load_dependency_graph(FIXTURE)
        report = analyze_dependency_graph(graph)
        self.assertEqual(report["schema"], REPORT_SCHEMA)
        by_root = {row["root"]: row for row in report["roots"]}
        diamond = by_root["root_diamond"]
        self.assertEqual(diamond["status"], "resolved")
        self.assertIsNone(diamond["first_unresolved_edge"])
        self.assertEqual(diamond["blockers"], [])
        self.assertEqual(diamond["expanded_nodes"], 7)

        missing = by_root["root_missing"]
        self.assertEqual(missing["status"], "blocked")
        self.assertEqual(
            missing["first_unresolved_edge"],
            {
                "path": ["root_missing", "libOk.so.1", "libMissing.so.1"],
                "from": "libOk.so.1",
                "to": "libMissing.so.1",
                "reason": "missing_provider",
            },
        )

        cycle = by_root["root_cycle"]
        self.assertEqual(cycle["status"], "blocked")
        self.assertEqual(cycle["first_unresolved_edge"]["reason"], "cycle")
        self.assertEqual(
            cycle["first_unresolved_edge"]["path"],
            ["root_cycle", "libCycleA.so.1", "libCycleB.so.1", "libCycleA.so.1"],
        )
        self.assertEqual(
            cycle["first_unresolved_edge"]["from"], "libCycleB.so.1"
        )

        ambiguous = by_root["root_ambiguous"]
        self.assertEqual(ambiguous["status"], "blocked")
        edge = ambiguous["first_unresolved_edge"]
        self.assertEqual(edge["reason"], "ambiguous_provider")
        self.assertEqual(edge["candidate_ids"], ["amb-a", "amb-b"])
        self.assertEqual(edge["path"], ["root_ambiguous", "libAmb.so.1"])

        no_edges = by_root["root_without_edges"]
        self.assertEqual(no_edges["status"], "blocked")
        self.assertEqual(
            no_edges["first_unresolved_edge"],
            {
                "path": ["root_without_edges", "libIncomplete.so.1"],
                "from": "libIncomplete.so.1",
                "to": None,
                "reason": "missing_edges",
            },
        )

        deep = by_root["root_deep"]
        self.assertEqual(deep["status"], "resolved")
        self.assertEqual(deep["expanded_nodes"], 7)
        self.assertFalse(deep["limit_reached"])

        self.assertEqual(
            report["summary"],
            {"roots": 6, "resolved": 2, "blocked": 4, "limit_hit": 0},
        )
        self.assertEqual(
            report["ambiguous_provider_names"],
            [{"name": "libAmb.so.1", "ids": ["amb-a", "amb-b"]}],
        )
        self.assertNotIn(str(FIXTURE), json.dumps(report, sort_keys=True))

    def test_bounded_traversal_depth_and_node_limits(self) -> None:
        graph = load_dependency_graph(FIXTURE)
        depth_limited = analyze_dependency_graph(graph, max_depth=3)
        by_root = {row["root"]: row for row in depth_limited["roots"]}
        deep = by_root["root_deep"]
        self.assertEqual(deep["status"], "blocked")
        self.assertTrue(deep["limit_reached"])
        self.assertEqual(deep["first_unresolved_edge"]["reason"], "traversal_limit")
        self.assertEqual(deep["first_unresolved_edge"]["from"], "libD3.so.1")
        self.assertEqual(deep["first_unresolved_edge"]["to"], "libD4.so.1")
        self.assertEqual(len(deep["blockers"]), 1)
        self.assertEqual(depth_limited["summary"]["limit_hit"], 1)
        # Already-detected blockers remain bounded and cycles still terminate.
        self.assertEqual(by_root["root_cycle"]["first_unresolved_edge"]["reason"], "cycle")

        nodes_limited = analyze_dependency_graph(graph, max_nodes=2)
        by_root = {row["root"]: row for row in nodes_limited["roots"]}
        diamond = by_root["root_diamond"]
        self.assertEqual(diamond["status"], "blocked")
        self.assertTrue(diamond["limit_reached"])
        self.assertEqual(diamond["first_unresolved_edge"]["reason"], "traversal_limit")
        self.assertEqual(nodes_limited["summary"]["limit_hit"], 3)

    def test_shuffled_nodes_and_repeat_runs_are_deterministic(self) -> None:
        data = json.loads(FIXTURE.read_text(encoding="utf-8"))
        baseline = analyze_dependency_graph(parse_dependency_graph(data))
        rng = random.Random(2026)
        for _ in range(5):
            shuffled = json.loads(json.dumps(data))
            rng.shuffle(shuffled["nodes"])
            result = analyze_dependency_graph(parse_dependency_graph(shuffled))
            self.assertEqual(
                json.dumps(result, sort_keys=True),
                json.dumps(baseline, sort_keys=True),
            )

    def test_invalid_graph_inputs_are_rejected(self) -> None:
        baseline = json.loads(FIXTURE.read_text(encoding="utf-8"))
        mutations = [
            lambda d: d.update(schema="wrong"),
            lambda d: d.update(extra=1),
            lambda d: d.update(roots=[]),
            lambda d: d["roots"].append(d["roots"][0]),
            lambda d: d["roots"].append("root_absent"),
            lambda d: d["nodes"][0].update(name="bad name"),
            lambda d: d["nodes"][0].update(needed="not-list"),
            lambda d: d["nodes"][0]["needed"].append(d["nodes"][0]["needed"][0]),
            lambda d: d["nodes"][0].update(extra=True),
            lambda d: d["nodes"][1].update(id="root_diamond"),
            lambda d: d["nodes"].append(dict(d["nodes"][0])),
        ]
        for index, mutate in enumerate(mutations):
            with self.subTest(case=index):
                data = json.loads(json.dumps(baseline))
                mutate(data)
                with self.assertRaises(LinkageDependencyError):
                    parse_dependency_graph(data)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "duplicate.json"
            path.write_text(
                '{"schema":"entrynav-linkage-dependency/v1","schema":"x"}',
                encoding="utf-8",
            )
            with self.assertRaisesRegex(LinkageDependencyError, "duplicate JSON key"):
                load_dependency_graph(path)
        with self.assertRaises(LinkageDependencyError):
            analyze_dependency_graph({})  # type: ignore[arg-type]

    def test_cli_and_fixture_only_static_source(self) -> None:
        import subprocess
        import sys

        result = subprocess.run(
            [
                sys.executable,
                "-m",
                "tools.linkage_dependency",
                "--graph",
                str(FIXTURE),
                "--max-depth",
                "3",
            ],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=10,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        parsed = json.loads(result.stdout)
        self.assertEqual(parsed["limits"]["max_depth"], 3)
        self.assertEqual(parsed["summary"]["roots"], 6)
        source = (ROOT / "tools/linkage_dependency.py").read_text(encoding="utf-8")
        for forbidden in ("subprocess", "ctypes", "CDLL", "dlopen", "os.system", "socket"):
            self.assertNotIn(forbidden, source)


if __name__ == "__main__":
    unittest.main()
