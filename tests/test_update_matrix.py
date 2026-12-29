from pathlib import Path
import unittest

from tools.update_matrix import (
    UPDATES, build_catalog, evidence_tokens, inspect_update, parse_config,
)

FIRMWARE = Path("firmware/local")
ALL_PRESENT = all((FIRMWARE / f"{name}.bin").is_file() for name in UPDATES)


class UpdateMatrix(unittest.TestCase):
    def test_guard(self):
        with self.assertRaises(ValueError):
            inspect_update("UPD07041", b"not the approved sample")

    def test_config_and_tokens(self):
        config = parse_config(b"# comment\nKDZ_PORT_PATH=/usb1\nMTP=YES\nOTHER=x\n")
        self.assertEqual(config, {"KDZ_PORT_PATH": "/usb1", "MTP": "YES"})
        self.assertEqual(evidence_tokens(b"libEGL.so and carplay"), ["libEGL.so", "CarPlay"])
        self.assertEqual(evidence_tokens(b"integral granular"), [])

    @unittest.skipUnless(ALL_PRESENT, "private reviewed update samples absent")
    def test_catalog(self):
        catalog = build_catalog(FIRMWARE)
        summary = catalog["summary"]
        self.assertEqual(summary["updates"], 4)
        self.assertEqual(summary["packages_total"], 24)
        self.assertEqual(summary["packages_unique"], 23)
        self.assertEqual(summary["payload_file_entries"], 258)
        self.assertEqual(summary["payload_files_unique"], 154)
        self.assertEqual(summary["elf_entries"], 161)
        self.assertEqual(summary["elf_unique"], 92)
        self.assertEqual(summary["needed_names_union"], 103)
        self.assertEqual(summary["interpreter_count_unique"], 26)
        self.assertEqual((summary["cortex_a9"], summary["cpu_7a"]), (66, 26))
        for update in catalog["updates"]:
            self.assertTrue(update["readme"]["matches_pinned"])
            self.assertTrue(all(p["xml_hash_matches"] for p in update["packages"]))
            self.assertTrue(update["swip"]["vin_wildcard"])
            self.assertEqual(update["swip"]["release_status"], "released")
        dup = catalog["duplicates"]["packages"]
        self.assertEqual(len(dup), 1)
        self.assertIn("fb33bade228ec11c", next(iter(dup)))
        by_name = {u["name"]: u for u in catalog["updates"]}
        target = "100.011.001"
        accepted = [
            (u["name"], p["id"], p["version"])
            for u in catalog["updates"] for p in u["packages"]
            if any(alt["id"] == "00002466" and alt["min"] <= target <= alt["max"]
                   for group in p["dependencies"] for alt in group)
        ]
        self.assertEqual(accepted, [
            ("UPD07032", "00001E44", "110.005.011"),
            ("UPD07032", "00001E45", "110.005.011"),
            ("UPD07032", "0000244D", "110.005.011"),
            ("UPD07032", "00002450", "130.017.021"),
            ("UPD07032", "00002452", "110.005.010"),
        ])
        self.assertEqual(by_name["UPD07052"]["subsystems"]["TV"]["version"], "130.027.051")


if __name__ == "__main__":
    unittest.main()
