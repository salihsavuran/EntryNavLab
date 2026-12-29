from __future__ import annotations

import unittest
from pathlib import Path

from tools.gfx_audit import (
    AUDIT_SCHEMA,
    GfxAuditError,
    describe_audit,
    outcome,
)

ROOT = Path(__file__).resolve().parents[1]
DOC = ROOT / "docs/gfx.md"


class GfxAuditTests(unittest.TestCase):
    def test_document_records_existing_checks_dependencies_and_local_inventory(self) -> None:
        doc = DOC.read_text(encoding="utf-8")
        for token in (
            "## DS-65",
            "emulator/runtime/graphics_probe.c",
            "tools/runtime_graphics.py",
            "tools/linkage_graphics.py",
            "Target ARM side",
            "Host side",
            "Actual local ARM inventory",
            "EGL, GLESv2 and\n  X11 providers are all `absent`",
            "no `EGL/egl.h`",
            "20 C library providers",
            "cpu_pixels",
            "egl_initialization",
            "shader_draw",
            "original_hmi",
            "Out of scope",
        ):
            self.assertIn(token, doc)

    def test_outcome_taxonomy_separates_required_optional_and_hmi(self) -> None:
        audit = describe_audit()
        self.assertEqual(audit["schema"], AUDIT_SCHEMA)
        self.assertEqual(
            audit["outcome_order"],
            ["cpu_pixels", "egl_initialization", "shader_draw", "original_hmi"],
        )
        cpu = outcome("cpu_pixels")
        self.assertEqual(cpu["status"], "required_lab_path")
        self.assertFalse(cpu["optional"])
        self.assertFalse(cpu["original_hmi"])
        egl = outcome("egl_initialization")
        self.assertTrue(egl["optional"])
        shader = outcome("shader_draw")
        self.assertTrue(shader["optional"])
        hmi = outcome("original_hmi")
        self.assertEqual(hmi["status"], "out_of_scope")
        self.assertTrue(hmi["original_hmi"])
        self.assertFalse(hmi["optional"])
        self.assertEqual(
            audit["local_inventory"]["egl_glesv2_x11_providers"], "absent"
        )
        self.assertIn("absent", audit["local_inventory"]["arm_headers"])
        self.assertIn("absent", audit["local_inventory"]["host_headers"])
        self.assertIn("Clang", audit["host_dependencies"]["build_and_run"])

    def test_unknown_outcome_is_rejected(self) -> None:
        for name in ("gpu_acceleration", "", None, 1):
            with self.subTest(name=name):
                with self.assertRaises(GfxAuditError):
                    outcome(name)  # type: ignore[arg-type]


if __name__ == "__main__":
    unittest.main()
