from __future__ import annotations

import copy
import unittest
from pathlib import Path

from tools.display_research import (
    OBSERVED_NAMES,
    RESEARCH_SCHEMA,
    DisplayResearchError,
    describe_research_model,
    validate_research_model,
)

ROOT = Path(__file__).resolve().parents[1]
DOC = ROOT / "docs/display.md"


class DisplayResearchTests(unittest.TestCase):
    def test_model_separates_observed_names_unknowns_and_policy(self) -> None:
        model = describe_research_model(project_root=ROOT)
        result = validate_research_model(model, project_root=ROOT)
        self.assertEqual(result["schema"], RESEARCH_SCHEMA)
        self.assertGreaterEqual(result["observed_name_count"], 10)
        self.assertGreaterEqual(result["unknown_interface_count"], 7)
        self.assertGreaterEqual(result["open_question_count"], 5)
        self.assertGreater(result["local_source_reference_count"], 10)
        self.assertTrue(all(value is False for value in result["policy"].values()))
        names = {entry["name"] for entry in model["observed_names"]}
        for expected in (
            "LayerManagerService",
            "libLayerManagerCommands.so",
            "libLayerManagerGraphicGLESv2.so",
            "libwal2d.so",
            "libilmClient.so",
            "org.genivi.layermanagementservice",
            "/etc/lmparameters.par",
            "GENIVI gdp-hmi reference controller",
        ):
            self.assertIn(expected, names)
        for entry in model["observed_names"]:
            self.assertTrue(entry["evidence_level"] == "REPORTED")
            scope = entry["reported_scope"].lower()
            self.assertTrue(
                any(
                    token in scope
                    for token in (
                        "not verified",
                        "unknown",
                        "missing",
                        "unresolved",
                        "unverified",
                        "absent",
                        "not proven",
                        "no entrynav1",
                    )
                ),
                scope,
            )
            self.assertTrue(entry["source_files"])
            for forbidden in ("method_signatures", "dbus_methods", "wire_protocol", "api_header"):
                self.assertNotIn(forbidden, entry)
        unknown_areas = {item["area"] for item in model["unknown_interfaces"]}
        self.assertTrue(
            {"version_and_abi", "dbus_contract", "configuration_schema", "graphics_integration"}
            <= unknown_areas
        )
        self.assertEqual(len({item["id"] for item in model["unknown_interfaces"]}), len(model["unknown_interfaces"]))
        self.assertTrue(all("needed_evidence" in item for item in model["open_questions"]))

    def test_document_records_observed_vs_unknown_and_limitations(self) -> None:
        doc = DOC.read_text(encoding="utf-8")
        for token in (
            "## DS-89",
            "LayerManagerService",
            "libLayerManagerCommands.so",
            "libLayerManagerGraphicGLESv2.so",
            "libTegra2Renderer.so",
            "libwal2d.so",
            "libilmClient.so",
            "org.genivi.layermanagementservice",
            "/etc/lmparameters.par",
            "GENIVI gdp-hmi",
            "Observed names",
            "Unknown interfaces",
            "LM-UNK-01",
            "RQ-LM-01",
            "no real IPC",
            "No GENIVI/BMW code was",
            "compatibility claims",
            "not fetched/executed",
        ):
            self.assertIn(token, doc)

    def test_validator_rejects_policy_violations_fabrication_and_missing_sources(self) -> None:
        base = describe_research_model(project_root=ROOT)
        self.assertTrue(validate_research_model(base, project_root=ROOT)["ok"])
        mutations = []
        ipc = copy.deepcopy(base)
        ipc["policy"]["real_ipc_implemented"] = True
        mutations.append((ipc, "real_ipc_implemented"))
        claimed = copy.deepcopy(base)
        claimed["policy"]["bmw_compatibility_claimed"] = True
        mutations.append((claimed, "bmw_compatibility_claimed"))
        empty_unknown = copy.deepcopy(base)
        empty_unknown["unknown_interfaces"] = []
        mutations.append((empty_unknown, "unknown_interfaces"))
        duplicate = copy.deepcopy(base)
        duplicate["observed_names"].append(copy.deepcopy(duplicate["observed_names"][0]))
        mutations.append((duplicate, "duplicate observed name"))
        missing_source = copy.deepcopy(base)
        missing_source["observed_names"][0]["source_files"].append("docs/does-not-exist.md")
        mutations.append((missing_source, "missing local source file"))
        fabricated = copy.deepcopy(base)
        fabricated["observed_names"][0]["dbus_methods"] = ["FakeCall()"]
        mutations.append((fabricated, "fabricated interface field"))
        bad_schema = copy.deepcopy(base)
        bad_schema["schema"] = "other"
        mutations.append((bad_schema, "unsupported research schema"))
        for model, expected in mutations:
            with self.subTest(expected=expected):
                with self.assertRaises(DisplayResearchError) as caught:
                    validate_research_model(model, project_root=ROOT)
                self.assertIn(expected, str(caught.exception))
        self.assertTrue(OBSERVED_NAMES)


if __name__ == "__main__":
    unittest.main()
