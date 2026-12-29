from __future__ import annotations

import copy
import unittest
from pathlib import Path

from tools.gfx_sysroot_plan import (
    FUTURE_SYSROOT_PLAN,
    PLAN_SCHEMA,
    GfxSysrootPlanError,
    describe_sysroot_plan,
    validate_sysroot_plan,
)

ROOT = Path(__file__).resolve().parents[1]
DOC = ROOT / "docs/gfx.md"


class GfxSysrootPlanTests(unittest.TestCase):
    def test_plan_has_separate_future_sysroot_and_required_evidence_fields(self) -> None:
        plan = describe_sysroot_plan()
        self.assertEqual(plan["schema"], PLAN_SCHEMA)
        self.assertEqual(plan["status"], "planned_not_created")
        self.assertEqual(plan["current_lab_sysroot"], ".lab/guest/sysroot")
        self.assertEqual(plan["proposed_future_sysroot"], ".lab/gfx-sysroot-future")
        self.assertTrue(plan["separation_required"])
        self.assertTrue(plan["current_sysroot_must_remain_unchanged"])
        self.assertFalse(plan["fetching_or_installing_in_lab"])
        self.assertIn("ARMv7", plan["target_platform"]["architecture"])
        self.assertIn("hard-float", plan["target_platform"]["architecture"])
        self.assertFalse((ROOT / plan["proposed_future_sysroot"]).exists())
        self.assertTrue((ROOT / plan["current_lab_sysroot"]).is_dir())
        components = [artifact["component"] for artifact in plan["artifacts"]]
        self.assertEqual(
            components,
            [
                "arm_headers",
                "link_names",
                "runtime_sonames",
                "loader_and_base_runtime",
                "mesa_software_driver",
                "transitive_dependencies",
            ],
        )
        for artifact in plan["artifacts"]:
            self.assertTrue(artifact["source_requirement"])
            self.assertTrue(artifact["provenance_requirement"])
            self.assertTrue(artifact["digest_requirement"])
            self.assertTrue(artifact["licensing_requirement"])
            self.assertIn("SHA-256", artifact["digest_requirement"])
            self.assertIn("license", artifact["licensing_requirement"].lower())
            self.assertGreaterEqual(len(artifact["accepted_evidence"]), 2)
            self.assertTrue(artifact["missing_evidence"])
        missing = " ".join(plan["global_missing_evidence"]).lower()
        for token in (
            "headers",
            "soname",
            "mesa",
            "version",
            "provenance",
            "sha-256",
            "licensing",
            "transitive",
            "tools.gfx_prereq",
        ):
            self.assertIn(token, missing)
        forbidden = " ".join(plan["forbidden_now"]).lower()
        self.assertIn("fetching", forbidden)
        self.assertIn("installing", forbidden)
        self.assertIn(".lab/guest/sysroot", forbidden)

    def test_document_contains_future_sysroot_plan_and_explicit_missing_evidence(self) -> None:
        doc = DOC.read_text(encoding="utf-8")
        for token in (
            "## DS-73",
            ".lab/gfx-sysroot-future",
            ".lab/guest/sysroot",
            "ARMv7-A EABI5 hard-float",
            "provenance",
            "SHA-256",
            "licensing",
            "Missing evidence",
            "No fetching",
            "No package installs",
            "unchanged",
            "swrast_dri.so",
            "libEGL.so.1",
            "libGLESv2.so.2",
        ):
            self.assertIn(token, doc)

    def test_plan_validator_rejects_malformed_or_unsafe_plans(self) -> None:
        valid = copy.deepcopy(FUTURE_SYSROOT_PLAN)
        self.assertTrue(validate_sysroot_plan(valid)["ok"])
        mutations = []

        missing_field = copy.deepcopy(FUTURE_SYSROOT_PLAN)
        del missing_field["artifacts"]
        mutations.append((missing_field, "missing fields"))

        not_separate = copy.deepcopy(FUTURE_SYSROOT_PLAN)
        not_separate["proposed_future_sysroot"] = ".lab/guest/sysroot"
        mutations.append((not_separate, "must differ"))

        fetch_enabled = copy.deepcopy(FUTURE_SYSROOT_PLAN)
        fetch_enabled["fetching_or_installing_in_lab"] = True
        mutations.append((fetch_enabled, "fetching/installing"))

        mutate_current = copy.deepcopy(FUTURE_SYSROOT_PLAN)
        mutate_current["current_sysroot_must_remain_unchanged"] = False
        mutations.append((mutate_current, "remain unchanged"))

        bad_arch = copy.deepcopy(FUTURE_SYSROOT_PLAN)
        bad_arch["target_platform"]["architecture"] = "x86_64"
        mutations.append((bad_arch, "ARMv7 hard-float"))

        duplicate = copy.deepcopy(FUTURE_SYSROOT_PLAN)
        duplicate["artifacts"].append(copy.deepcopy(duplicate["artifacts"][0]))
        mutations.append((duplicate, "duplicate component"))

        missing_evidence = copy.deepcopy(FUTURE_SYSROOT_PLAN)
        missing_evidence["global_missing_evidence"] = []
        mutations.append((missing_evidence, "global_missing_evidence"))

        missing_license = copy.deepcopy(FUTURE_SYSROOT_PLAN)
        missing_license["artifacts"][0]["licensing_requirement"] = ""
        mutations.append((missing_license, "licensing_requirement"))

        for plan, expected in mutations:
            with self.subTest(expected=expected):
                with self.assertRaises(GfxSysrootPlanError) as caught:
                    validate_sysroot_plan(plan)
                self.assertIn(expected, str(caught.exception))
        with self.assertRaises(GfxSysrootPlanError):
            validate_sysroot_plan("not a plan")  # type: ignore[arg-type]


if __name__ == "__main__":
    unittest.main()
