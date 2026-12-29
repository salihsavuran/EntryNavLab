from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tools.linkage_report import (
    build_linkage_report,
    redact_host_paths,
    render_json,
    render_markdown,
)

ROOT = Path(__file__).resolve().parents[1]


class LinkageReportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        cls.work = Path(cls._tmp.name) / "first"
        cls.report = build_linkage_report(work_directory=cls.work)

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()

    def test_report_contains_hashes_tools_predictions_and_limitations(self) -> None:
        report = self.report
        self.assertEqual(report["schema"], "entrynav-linkage-report/v1")
        self.assertIn("do not imply BMW/EntryNav compatibility", report["scope"])
        provenance = report["provenance"]
        self.assertIn(
            "emulator/runtime/linkage/link_consumer.c", provenance["source_hashes"]
        )
        self.assertIn(
            "emulator/runtime/linkage/link_library.c", provenance["source_hashes"]
        )
        self.assertTrue(all(len(value) == 64 for value in provenance["source_hashes"].values()))
        self.assertEqual(
            set(provenance["artifact_hashes"]),
            {"matching", "wrong_version", "wrong_symbol", "consumer"},
        )
        self.assertTrue(
            all(
                len(digest) == 64
                for artifacts in provenance["artifact_hashes"].values()
                for digest in artifacts.values()
            )
        )
        self.assertEqual(len(provenance["sysroot_hashes"]["loader_sha256"]), 64)
        self.assertEqual(len(provenance["sysroot_hashes"]["libc_sha256"]), 64)
        self.assertEqual(
            set(provenance["tool_versions"]),
            {"clang", "ld.lld", "qemu-arm-static", "readelf"},
        )
        self.assertEqual(provenance["pyelftools_version"], "0.32")
        self.assertTrue(all(provenance["readelf_verified"].values()))
        self.assertTrue(report["timeout_check"]["timed_out"])
        self.assertEqual(report["timeout_check"]["timeout_s"], 0.2)
        self.assertEqual(
            report["summary"],
            {
                "variants": 3,
                "consistent": 3,
                "positive_return": 1,
                "expected_failures": 2,
                "timeouts": 0,
            },
        )
        rows = {row["variant"]: row for row in report["predicted_vs_observed"]}
        self.assertEqual(rows["matching"]["observed"]["returncode"], 42)
        self.assertEqual(rows["wrong_version"]["observed"]["returncode"], 1)
        self.assertIn(
            "version `LIB_1.0' not found",
            rows["wrong_version"]["observed"]["diagnostic"],
        )
        self.assertEqual(rows["wrong_symbol"]["observed"]["returncode"], 127)
        self.assertIn(
            "undefined symbol: target_symbol, version LIB_1.0",
            rows["wrong_symbol"]["observed"]["diagnostic"],
        )
        self.assertTrue(all(row["consistent"] for row in rows.values()))
        self.assertGreaterEqual(len(report["limitations"]), 4)
        joined = " ".join(report["limitations"]).lower()
        self.assertIn("not an entrynav or bmw runtime", joined)
        self.assertIn("no bmw compatibility", joined)

    def test_report_redacts_host_paths_and_escapes_markdown(self) -> None:
        json_text = render_json(self.report)
        markdown_text = render_markdown(self.report)
        for text in (json_text, markdown_text):
            self.assertNotIn(str(self.work), text)
            self.assertNotIn(str(ROOT), text)
            self.assertNotIn("/home/", text)
            self.assertNotIn("/tmp/", text)
        self.assertIn("# EntryNavLab synthetic linkage experiment", markdown_text)
        self.assertIn("## Predicted versus observed", markdown_text)
        self.assertIn("| matching | matched | exit 42 | yes | - |", markdown_text)
        self.assertIn("version `LIB_1.0' not found", markdown_text)
        self.assertIn("undefined symbol: target_symbol", markdown_text)
        self.assertIn("## Provenance", markdown_text)
        self.assertIn("### Source hashes", markdown_text)
        self.assertIn("### Artifact hashes", markdown_text)
        self.assertIn("## Limitations", markdown_text)
        self.assertIn("&lt;temporary-tree&gt;", markdown_text)
        redacted = redact_host_paths(
            "error /home/alice/private/x /tmp/build/y /lib/libtarget.so.1",
            known_paths=(),
        )
        self.assertNotIn("/home/alice", redacted)
        self.assertNotIn("/tmp/build", redacted)
        self.assertIn("/lib/libtarget.so.1", redacted)
        self.assertIn("<redacted-path>", redacted)
        parsed = json.loads(json_text)
        self.assertEqual(parsed["schema"], "entrynav-linkage-report/v1")

    def test_report_contents_are_stable_across_two_fresh_builds(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            second = build_linkage_report(work_directory=Path(folder) / "second")
        self.assertEqual(
            render_json(self.report), render_json(second)
        )
        self.assertEqual(
            render_markdown(self.report), render_markdown(second)
        )

    def test_cli_outputs_match_report(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            work = Path(folder) / "cli-work"
            json_out = Path(folder) / "report.json"
            md_out = Path(folder) / "report.md"
            result = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "tools.linkage_report",
                    "--format",
                    "both",
                    "--json-out",
                    str(json_out),
                    "--markdown-out",
                    str(md_out),
                    "--work-directory",
                    str(work),
                ],
                cwd=ROOT,
                capture_output=True,
                text=True,
                timeout=30,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout, "")
            parsed = json.loads(json_out.read_text(encoding="utf-8"))
            self.assertEqual(parsed["summary"]["consistent"], 3)
            markdown = md_out.read_text(encoding="utf-8")
            self.assertIn("# EntryNavLab synthetic linkage experiment", markdown)
            self.assertNotIn(folder, json_out.read_text(encoding="utf-8"))
            self.assertNotIn(folder, markdown)

    def test_skip_runtime_report_marks_skipped_checks_explicitly(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            report = build_linkage_report(
                work_directory=Path(folder) / "skip-work",
                skip_runtime=True,
            )
        self.assertTrue(report["limits"]["runtime_skipped"])
        self.assertTrue(report["timeout_check"]["skipped"])
        self.assertIsNone(report["timeout_check"]["timed_out"])
        self.assertEqual(report["summary"]["skipped"], 3)
        self.assertEqual(report["summary"]["consistent"], 0)
        for row in report["predicted_vs_observed"]:
            self.assertTrue(row["observed"]["skipped"])
            self.assertEqual(row["outcome"], "skipped")
            self.assertEqual(row["observed"]["returncode"], None)
            self.assertEqual(row["observed"]["stderr"], "")
        for variant in ("matching", "wrong_version", "wrong_symbol"):
            self.assertIn(variant, {row["variant"] for row in report["predicted_vs_observed"]})
        md = render_markdown(report)
        self.assertIn("| skipped |", md)
        self.assertIn("Timeout check", md)
        self.assertIn("skipped", md)
        self.assertIn("Readelf verified: `true`", md)


if __name__ == "__main__":
    unittest.main()
