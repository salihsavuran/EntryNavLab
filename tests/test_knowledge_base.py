from __future__ import annotations

import json
import shutil
import tempfile
import unittest
from pathlib import Path

from tools.knowledge_base import (
    ROOT_DEFAULT,
    dedupe_report,
    generate_tables,
    load_data,
    validate_all,
    validate_schema,
)

class KnowledgeBaseTests(unittest.TestCase):
    def test_public_knowledge_base_validates(self):
        errors = validate_all(ROOT_DEFAULT)
        self.assertEqual(errors, [])
        data = load_data(ROOT_DEFAULT)
        self.assertEqual(len(data["findings"]), 27)
        self.assertGreaterEqual(len(data["conflicts"]), 9)
        self.assertTrue(all(len(c["positions"]) >= 2 for c in data["conflicts"]))
        self.assertTrue(all(f["privacy"] == "public" for f in data["findings"]))
        self.assertTrue(all(f["limitations"] for f in data["findings"]))
        ids = [f["id"] for f in data["findings"]]
        self.assertEqual(ids, sorted(ids))

    def test_generated_tables_are_current_and_deterministic(self):
        expected = generate_tables(ROOT_DEFAULT)
        self.assertEqual((ROOT_DEFAULT / "tables.md").read_text(), expected)
        self.assertEqual(generate_tables(ROOT_DEFAULT), expected)
        for heading in ("## Findings", "## Hardware-Varianten", "## Abhängigkeitsmatrix",
                        "## Schnittstellen", "## Konflikte", "## Forschungsfragen"):
            self.assertIn(heading, expected)

    def test_dedupe_clean_and_detects_duplicates(self):
        report = dedupe_report(ROOT_DEFAULT)
        self.assertTrue(report["ok"], report)
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "knowledge"
            shutil.copytree(ROOT_DEFAULT, root)
            lines = (root / "findings.jsonl").read_text().splitlines()
            first = json.loads(lines[0])
            duplicate = dict(first)
            duplicate["id"] = "FW-999"
            with (root / "findings.jsonl").open("a") as fh:
                fh.write(json.dumps(duplicate) + "\n")
            rep = dedupe_report(root)
            self.assertFalse(rep["ok"])
            self.assertTrue(any("FW-001" in x["ids"] and "FW-999" in x["ids"] for x in rep["duplicate_findings"]))

    def test_validation_rejects_schema_privacy_and_reference_errors(self):
        schema = json.loads((ROOT_DEFAULT / "schemas/finding.schema.json").read_text())
        bad = {
            "id": "FW-999", "title": "x", "area": "x", "evidence": "MAYBE",
            "version_scope": {"scope": "target"}, "claim": "short", "observation": "short",
            "sources": [], "limitations": [], "privacy": "public",
        }
        errors = validate_schema(bad, schema)
        self.assertTrue(errors)
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "knowledge"
            shutil.copytree(ROOT_DEFAULT, root)
            rows = [json.loads(x) for x in (root / "findings.jsonl").read_text().splitlines() if x.strip()]
            rows[0]["sources"] = ["S-999"]
            rows[0]["version_scope"] = {"scope": "target"}
            rows[0]["observation"] += " /home/someuser/private"
            (root / "findings.jsonl").write_text("\n".join(json.dumps(r) for r in rows) + "\n")
            errors = validate_all(root)
            self.assertTrue(any("unknown source S-999" in e for e in errors), errors)
            self.assertTrue(any("empty version mapping" in e for e in errors), errors)
            self.assertTrue(any("private home path" in e for e in errors), errors)

    def test_conflict_preserves_both_claims(self):
        data = load_data(ROOT_DEFAULT)
        c = next(c for c in data["conflicts"] if c["conflict_id"] == "C-008")
        self.assertEqual(c["status"], "resolved_by_new_evidence")
        self.assertEqual({p["finding_id"] for p in c["positions"]}, {"FW-018", "FW-021"})
        c9 = next(c for c in data["conflicts"] if c["conflict_id"] == "C-009")
        self.assertIn("FW-014", {p["finding_id"] for p in c9["positions"]})
        self.assertIn("FW-022", {p["finding_id"] for p in c9["positions"]})

    def test_interface_specification_has_methods_and_signals(self):
        data = load_data(ROOT_DEFAULT)
        iface = data["interfaces"]
        svc = next(s for s in iface["services"] if s["id"] == "svc.ceconn.devinfo")
        self.assertEqual(len(svc["methods"]), 10)
        self.assertNotIn("Info_GetCaps", [m["name"] for m in svc["methods"]])
        diag = next(s for s in iface["services"] if s["id"] == "svc.ceconn.diag")
        self.assertEqual(len(diag["methods"]), 5)
        self.assertTrue(any(s["name"] == "Diag_USBTestStart" for s in diag["methods"]))


if __name__ == "__main__":
    unittest.main()
