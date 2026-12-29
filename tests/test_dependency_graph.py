from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from tools.lab_dependencies import (
    GRAPH_REPORT_SCHEMA,
    InventoryError,
    analyze_dependency_graph,
    load_dependency_graph,
    parse_dependency_graph,
)

ROOT = Path(__file__).resolve().parents[1]
OK_GRAPH = ROOT / "tests/fixtures/dependencies/graph_ok.json"
ISSUE_GRAPH = ROOT / "tests/fixtures/dependencies/graph_issues.json"


class DependencyGraphTests(unittest.TestCase):
    def baseline(self) -> dict:
        return json.loads(OK_GRAPH.read_text(encoding="utf-8"))

    def test_clean_synthetic_graph_has_no_issues(self) -> None:
        graph = load_dependency_graph(OK_GRAPH)
        report = analyze_dependency_graph(graph)
        self.assertEqual(report["schema"], GRAPH_REPORT_SCHEMA)
        self.assertEqual(report["status"], "ok")
        self.assertTrue(report["loader"]["matches_interpreter"])
        self.assertEqual(
            report["loader"]["interpreter_provider_paths"],
            ["synthetic/loader/ld-lab.so.1"],
        )
        self.assertEqual(report["missing_providers"], [])
        self.assertEqual(report["missing_version_requirements"], [])
        self.assertEqual(report["ambiguous_providers"], [])
        self.assertEqual(report["cycles"], [])
        self.assertEqual(
            report["summary"],
            {
                "provider_count": 2,
                "missing_providers": 0,
                "missing_version_requirements": 0,
                "ambiguous_providers": 0,
                "cycles": 0,
            },
        )
        self.assertEqual(report, analyze_dependency_graph(load_dependency_graph(OK_GRAPH)))

    def test_issue_fixture_reports_missing_versions_ambiguity_and_cycles(self) -> None:
        report = analyze_dependency_graph(load_dependency_graph(ISSUE_GRAPH))
        self.assertEqual(report["status"], "issues")
        self.assertEqual(
            report["missing_providers"],
            [
                {"soname": "libghost.so.9", "required_by": ["synthetic/lib/libversion.so.1"]},
                {"soname": "libmissing.so.1", "required_by": ["synthetic/bin/app"]},
            ],
        )
        self.assertEqual(
            report["missing_version_requirements"],
            [
                {
                    "required_by": "synthetic/bin/app",
                    "soname": "libversion.so.1",
                    "missing_versions": ["V_2.0"],
                    "available_versions": ["V_1.0"],
                }
            ],
        )
        self.assertEqual(
            report["ambiguous_providers"],
            [
                {
                    "soname": "libamb.so.1",
                    "providers": [
                        "synthetic/lib/libamb-a.so.1",
                        "synthetic/lib/libamb-b.so.1",
                    ],
                }
            ],
        )
        self.assertEqual(
            report["cycles"],
            [["libcycle-a.so.1", "libcycle-b.so.1", "libcycle-a.so.1"]],
        )
        self.assertEqual(
            report["summary"],
            {
                "provider_count": 5,
                "missing_providers": 2,
                "missing_version_requirements": 1,
                "ambiguous_providers": 1,
                "cycles": 1,
            },
        )
        self.assertEqual(report, analyze_dependency_graph(load_dependency_graph(ISSUE_GRAPH)))

    def test_self_cycle_missing_loader_interpreter_and_loader_version(self) -> None:
        data = self.baseline()
        data["root"]["interpreter"] = "ld-missing.so.1"
        data["providers"][0]["needed"][0]["versions"] = ["LD_2.0"]
        data["providers"].append(
            {
                "path": "synthetic/lib/libself.so.1",
                "soname": "libself.so.1",
                "provided_versions": ["SELF_1.0"],
                "needed": [{"soname": "libself.so.1", "versions": []}],
            }
        )
        report = analyze_dependency_graph(parse_dependency_graph(data))
        self.assertFalse(report["loader"]["matches_interpreter"])
        self.assertIn(
            {"soname": "ld-missing.so.1", "required_by": ["synthetic/bin/app"]},
            report["missing_providers"],
        )
        self.assertEqual(
            report["missing_version_requirements"],
            [
                {
                    "required_by": "synthetic/lib/libc.so.6",
                    "soname": "ld-lab.so.1",
                    "missing_versions": ["LD_2.0"],
                    "available_versions": ["LD_1.0"],
                }
            ],
        )
        self.assertIn(["libself.so.1", "libself.so.1"], report["cycles"])

        # Unreferenced duplicate SONAME providers are still reported ambiguous.
        data = self.baseline()
        data["providers"].append(
            {
                "path": "synthetic/lib/libutil-dup.so.1",
                "soname": "libutil-lab.so.1",
                "provided_versions": ["LAB_1.0"],
                "needed": [],
            }
        )
        report2 = analyze_dependency_graph(parse_dependency_graph(data))
        self.assertEqual(
            report2["ambiguous_providers"],
            [
                {
                    "soname": "libutil-lab.so.1",
                    "providers": [
                        "synthetic/lib/libutil-dup.so.1",
                        "synthetic/lib/libutil-lab.so.1",
                    ],
                }
            ],
        )

    def test_malformed_graph_schema_paths_versions_and_duplicates_rejected(self) -> None:
        mutations = [
            lambda d: d.update(schema="wrong"),
            lambda d: d.update(extra=1),
            lambda d: d["loader"].update(path="/abs/ld.so"),
            lambda d: d["loader"].update(soname="lib/ld.so"),
            lambda d: d["loader"].update(provided_versions=["bad"]),
            lambda d: d["loader"].update(provided_versions=["LD_1.0", "LD_1.0"]),
            lambda d: d["root"].update(path="../app"),
            lambda d: d["root"].update(needed="not-list"),
            lambda d: d["root"]["needed"][0].update(soname="lib/x.so"),
            lambda d: d["root"]["needed"][0].update(versions=["1.0"]),
            lambda d: d["root"]["needed"].append(
                {"soname": "libc.so.6", "versions": []}
            ),
            lambda d: d["providers"][0].update(path="synthetic/loader/ld-lab.so.1"),
            lambda d: d["providers"][0].update(extra=True),
            lambda d: d["providers"][0].update(needed=[{"soname": "libc.so.6"}]),
        ]
        for index, mutate in enumerate(mutations):
            with self.subTest(case=index):
                data = self.baseline()
                mutate(data)
                with self.assertRaises(InventoryError):
                    parse_dependency_graph(data)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "duplicate.json"
            path.write_text(
                '{"schema":"entrynav-lab-dependency-graph/v1","schema":"x"}',
                encoding="utf-8",
            )
            with self.assertRaisesRegex(InventoryError, "duplicate JSON key"):
                load_dependency_graph(path)
        with self.assertRaises(InventoryError):
            analyze_dependency_graph({})  # type: ignore[arg-type]

    def test_analysis_never_loads_or_executes_inputs(self) -> None:
        source = (ROOT / "tools/lab_dependencies.py").read_text(encoding="utf-8")
        for forbidden in ("ctypes", "CDLL", "dlopen", "subprocess", "os.system", "from os"):
            self.assertNotIn(forbidden, source)
        for fixture in (OK_GRAPH, ISSUE_GRAPH):
            graph = load_dependency_graph(fixture)
            report = analyze_dependency_graph(graph)
            self.assertIn("loader", report)


if __name__ == "__main__":
    unittest.main()
