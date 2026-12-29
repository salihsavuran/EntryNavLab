from __future__ import annotations

import json
import unittest
from pathlib import Path

from tools.runtime_compat import compare_versioned_symbols

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests/fixtures/linkage/label_without_symbol.json"
DOC = ROOT / "docs/linkage.md"


class LinkageAuditTests(unittest.TestCase):
    def test_audit_document_records_evidence_bases_and_limitations(self) -> None:
        doc = DOC.read_text(encoding="utf-8")
        self.assertIn("## DS-53 · Existing runtime API evidence audit", doc)
        for token in (
            "tools/runtime_inputs.py",
            "tools/runtime_sysroot.py",
            "tools/runtime_elf.py",
            "tools/runtime_compat.py",
            "tools/runtime_report.py",
            "tools/runtime_legacy.py",
            "tools/runtime_graphics.py",
            "emulator/runtime/libanswer.c",
            "scripts/check-runtime.sh",
            "Filename / path",
            "SONAME",
            "Version labels",
            "Actual symbol binding",
            "label present, symbol absent",
            "without editing the\n  existing API",
        ):
            self.assertIn(token, doc)

    def test_label_without_symbol_regression_fixture_is_well_formed(self) -> None:
        data = json.loads(FIXTURE.read_text(encoding="utf-8"))
        self.assertEqual(data["schema"], "entrynav-linkage-fixture/v1")
        self.assertEqual(data["expected"], {"status": "missing", "reason": "symbol_missing"})
        requirement = data["requirements"][0]
        self.assertEqual(requirement["provider"], "liblabel.so.1")
        self.assertEqual(requirement["symbol"], "target_symbol")
        self.assertEqual(requirement["version"], "LIB_1.0")
        provider = data["providers"][0]
        self.assertIn("LIB_1.0", provider["provided_versions"])
        symbols = {item["name"]: item for item in provider["symbols"]}
        self.assertIn("other_symbol", symbols)
        self.assertNotIn(requirement["symbol"], symbols)
        self.assertEqual(symbols["other_symbol"]["version"], requirement["version"])
        self.assertTrue(symbols["other_symbol"]["defined"])

    def test_old_label_only_api_demonstrates_regression_gap(self) -> None:
        data = json.loads(FIXTURE.read_text(encoding="utf-8"))
        provider = data["providers"][0]
        labels = compare_versioned_symbols(
            required_versions={provider["name"]: ["LIB_1.0"]},
            provided_definitions={provider["name"]: provider["provided_versions"]},
        )
        # Label-only comparison cannot see that target_symbol is absent; this
        # is the finding the new symbol-level reader/matcher must close.
        self.assertEqual(labels["status"], "match")
        self.assertEqual(labels["missing_versions"], {})


if __name__ == "__main__":
    unittest.main()
