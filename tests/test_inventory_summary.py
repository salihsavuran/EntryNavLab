from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tools.lab_inventory import (
    REDACTED_PATH,
    InventoryError,
    SCHEMA,
    load_inventory,
    markdown_escape,
    parse_inventory,
    redact_local_paths,
    render_inventory_json,
    render_inventory_markdown,
    summarize_inventory,
)

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests/fixtures/inventory/synthetic.json"


def make_inventory(records: list[dict], schema: str = SCHEMA):
    return parse_inventory({"schema": schema, "records": records})


class InventorySummaryTests(unittest.TestCase):
    def test_summary_is_deterministic_sorted_and_no_suitability_inference(self) -> None:
        inventory = load_inventory(FIXTURE)
        first_json = render_inventory_json(inventory, label="synthetic-summary")
        second_json = render_inventory_json(inventory, label="synthetic-summary")
        self.assertEqual(first_json, second_json)
        first_md = render_inventory_markdown(inventory, label="synthetic-summary")
        second_md = render_inventory_markdown(inventory, label="synthetic-summary")
        self.assertEqual(first_md, second_md)
        summary = summarize_inventory(inventory, label="synthetic-summary")
        self.assertEqual(summary["schema"], "entrynav-lab-inventory-summary/v1")
        self.assertIs(summary["firmware_suitability_inferred"], False)
        self.assertIn("not inferred", summary["scope"])
        self.assertEqual(summary["summary"]["record_count"], 3)
        self.assertEqual(
            summary["summary"]["component_classes"], ["HWEL", "SWFL"]
        )
        self.assertEqual(
            summary["summary"]["class_counts"], {"HWEL": 1, "SWFL": 2}
        )
        self.assertEqual(
            summary["summary"]["role_counts"],
            {"boot": 1, "hmi": 1, "runtime": 1},
        )
        self.assertEqual(
            [(row["component_class"], row["id"]) for row in summary["records"]],
            [("HWEL", "0000246D"), ("SWFL", "0000225D"), ("SWFL", "0000225E")],
        )
        self.assertTrue(all("compatible" not in row for row in summary["records"]))
        self.assertNotIn("suitable", first_json.lower().replace("suitability", ""))
        self.assertIn("Firmware suitability inferred: false", first_md)

        data = json.loads(FIXTURE.read_text(encoding="utf-8"))
        data["records"].reverse()
        reordered = parse_inventory(data)
        self.assertEqual(
            render_inventory_json(reordered, label="synthetic-summary"),
            first_json,
        )
        self.assertEqual(
            render_inventory_markdown(reordered, label="synthetic-summary"),
            first_md,
        )

    def test_local_paths_are_redacted_in_json_and_markdown(self) -> None:
        inventory = make_inventory(
            [
                {
                    "component_class": "SWFL",
                    "id": "0000225D",
                    "version": "100.011.001",
                    "role": "runtime",
                    "provenance": (
                        "loaded from /home/alice/Private/expected.json and "
                        "file:///tmp/secret.bin; also C:\\Users\\Alice\\table.bin "
                        "and ~/notes/private.txt"
                    ),
                }
            ]
        )
        label = "local /home/alice/private/inventory.json"
        summary = summarize_inventory(inventory, label=label)
        rendered_json = render_inventory_json(inventory, label=label)
        rendered_md = render_inventory_markdown(inventory, label=label)
        for output in (json.dumps(summary), rendered_json, rendered_md):
            self.assertNotIn("/home/alice", output)
            self.assertNotIn("/tmp/secret", output)
            self.assertNotIn("C:\\Users", output)
            self.assertNotIn("~/notes", output)
            self.assertIn(REDACTED_PATH, output)
        self.assertEqual(redact_local_paths("no path here"), "no path here")
        self.assertEqual(
            redact_local_paths("see /var/log/local.txt."),
            "see [redacted-path].",
        )
        self.assertIn(
            "https://example.invalid",
            redact_local_paths("keep https://example.invalid ok"),
        )

    def test_markdown_escaping_and_no_filename_suitability_inference(self) -> None:
        provenance = "pipe | backslash \\ html <tag> file SWFL_0000225E_130.026.001.bin"
        inventory = make_inventory(
            [
                {
                    "component_class": "SWFL",
                    "id": "0000225E",
                    "version": "130.026.001",
                    "role": "hmi",
                    "provenance": provenance,
                }
            ]
        )
        summary = summarize_inventory(inventory, label="label | with\nbreak")
        self.assertFalse(summary["firmware_suitability_inferred"])
        self.assertEqual(summary["records"][0]["provenance"], provenance)
        self.assertNotIn("suitable", summary["records"][0])
        md = render_inventory_markdown(inventory, label="label | with\nbreak")
        self.assertIn("label \\| with break", md)
        self.assertIn("pipe \\| backslash \\\\ html &lt;tag&gt;", md)
        self.assertNotIn("backslash \\ html", md)
        self.assertNotIn("<tag>", md)
        self.assertIn("SWFL_0000225E_130.026.001.bin", md)
        self.assertIn("Firmware suitability inferred: false", md)
        self.assertEqual(markdown_escape("a|b\\c\n<d>"), "a\\|b\\\\c &lt;d&gt;")

    def test_unknown_personal_fields_rejected_by_summary_cli(self) -> None:
        data = json.loads(FIXTURE.read_text(encoding="utf-8"))
        data["records"][0]["email"] = "person@example.invalid"
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "personal.json"
            path.write_text(json.dumps(data), encoding="utf-8")
            for fmt in ("validate", "json", "markdown"):
                result = subprocess.run(
                    [
                        sys.executable,
                        "-m",
                        "tools.lab_inventory",
                        "--format",
                        fmt,
                        str(path),
                    ],
                    cwd=ROOT,
                    capture_output=True,
                    text=True,
                    timeout=10,
                )
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(result.stdout, "")
                self.assertIn("unknown", result.stderr.lower())
        with self.assertRaises(InventoryError):
            summarize_inventory({"schema": SCHEMA}, label="x")  # type: ignore[arg-type]
        with self.assertRaises(InventoryError):
            summarize_inventory(load_inventory(FIXTURE), label=" ")

    def test_cli_json_markdown_outputs_match_functions(self) -> None:
        inventory = load_inventory(FIXTURE)
        for fmt, expected in (
            ("json", render_inventory_json(inventory, label="cli-label")),
            ("markdown", render_inventory_markdown(inventory, label="cli-label")),
        ):
            result = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "tools.lab_inventory",
                    "--format",
                    fmt,
                    "--label",
                    "cli-label",
                    str(FIXTURE),
                ],
                cwd=ROOT,
                capture_output=True,
                text=True,
                timeout=10,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout, expected)


if __name__ == "__main__":
    unittest.main()
