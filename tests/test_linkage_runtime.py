from __future__ import annotations

import hashlib
import tempfile
import unittest
from pathlib import Path

from tools.linkage_runtime import (
    LinkageRuntimeError,
    run_runtime_experiment,
    run_timeout_experiment,
)

ROOT = Path(__file__).resolve().parents[1]
SYSROOT = ROOT / ".lab/guest/sysroot"
LOADER = SYSROOT / "lib/ld-linux.so.3"
LIBC = SYSROOT / "lib/arm-linux-gnueabihf/libc.so.6"


class LinkageRuntimeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        cls.work = Path(cls._tmp.name) / "runtime"
        cls.sysroot_before = {
            "loader": hashlib.sha256(LOADER.read_bytes()).hexdigest(),
            "libc": hashlib.sha256(LIBC.read_bytes()).hexdigest(),
        }
        cls.result = run_runtime_experiment(
            work_directory=cls.work, timeout_s=10.0
        )
        cls.sysroot_after = {
            "loader": hashlib.sha256(LOADER.read_bytes()).hexdigest(),
            "libc": hashlib.sha256(LIBC.read_bytes()).hexdigest(),
        }

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()

    def by_variant(self, variant: str) -> dict:
        return next(
            row for row in self.result["variants"] if row["variant"] == variant
        )

    def test_predictions_and_observed_qemu_results_match(self) -> None:
        self.assertEqual(self.result["schema"], "entrynav-linkage-runtime/v1")
        self.assertEqual(
            self.result["summary"],
            {
                "variants": 3,
                "consistent": 3,
                "positive_return": 1,
                "expected_failures": 2,
                "timeouts": 0,
            },
        )
        matching = self.by_variant("matching")
        self.assertEqual(matching["predicted"]["status"], "matched")
        self.assertEqual(matching["outcome"], "positive_return")
        self.assertEqual(matching["observed"]["returncode"], 42)
        self.assertEqual(matching["observed"]["stdout"], "")
        self.assertEqual(matching["observed"]["stderr"], "")
        self.assertTrue(matching["consistent"])
        self.assertTrue(matching["observed"]["isolated_tree"])
        self.assertTrue(matching["observed"]["immediate_binding"])

        wrong_version = self.by_variant("wrong_version")
        self.assertEqual(wrong_version["predicted"]["status"], "missing")
        self.assertEqual(wrong_version["predicted"]["reason"], "version_missing")
        self.assertEqual(wrong_version["outcome"], "expected_failure")
        self.assertEqual(wrong_version["observed"]["returncode"], 1)
        self.assertIn("libtarget.so.1", wrong_version["observed"]["stderr"])
        self.assertIn("version `LIB_1.0' not found", wrong_version["observed"]["stderr"])
        self.assertIn("required by", wrong_version["observed"]["stderr"])
        self.assertTrue(wrong_version["consistent"])
        self.assertTrue(wrong_version["diagnostic_matches"])

        wrong_symbol = self.by_variant("wrong_symbol")
        self.assertEqual(wrong_symbol["predicted"]["status"], "missing")
        self.assertEqual(wrong_symbol["predicted"]["reason"], "symbol_missing")
        self.assertEqual(wrong_symbol["outcome"], "expected_failure")
        self.assertEqual(wrong_symbol["observed"]["returncode"], 127)
        self.assertIn("symbol lookup error", wrong_symbol["observed"]["stderr"])
        self.assertIn(
            "undefined symbol: target_symbol, version LIB_1.0",
            wrong_symbol["observed"]["stderr"],
        )
        self.assertTrue(wrong_symbol["consistent"])
        self.assertTrue(wrong_symbol["diagnostic_matches"])

        # Sanitized diagnostics never expose the temporary build/tree path.
        for row in self.result["variants"]:
            self.assertNotIn(str(self.work), str(row))
            self.assertNotIn(str(self.work), row["observed"]["stderr"])
            self.assertEqual(len(row["artifact"]["provider_sha256"]), 64)
            self.assertEqual(len(row["artifact"]["consumer_sha256"]), 64)
        self.assertEqual(
            self.by_variant("matching")["artifact"]["consumer_sha256"],
            self.by_variant("wrong_version")["artifact"]["consumer_sha256"],
        )
        self.assertNotEqual(
            self.by_variant("matching")["artifact"]["provider_sha256"],
            self.by_variant("wrong_version")["artifact"]["provider_sha256"],
        )
        self.assertNotEqual(
            self.by_variant("matching")["artifact"]["provider_sha256"],
            self.by_variant("wrong_symbol")["artifact"]["provider_sha256"],
        )

    def test_each_variant_has_a_fresh_isolated_tree_and_sysroot_unchanged(self) -> None:
        self.assertEqual(self.sysroot_before, self.sysroot_after)
        for variant in ("matching", "wrong_version", "wrong_symbol"):
            tree = self.work / "trees" / variant
            self.assertTrue((tree / "lib/ld-linux.so.3").is_file())
            self.assertTrue((tree / "lib/libtarget.so.1").is_file())
            self.assertTrue((tree / "lib/arm-linux-gnueabihf/libc.so.6").is_file())
            self.assertTrue((tree / "lib/libc.so.6").is_symlink())
            self.assertTrue((tree / "bin/consumer").is_file())
            self.assertTrue(tree.is_relative_to(self.work))
        provider_hashes = {
            variant: hashlib.sha256(
                (self.work / "trees" / variant / "lib/libtarget.so.1").read_bytes()
            ).hexdigest()
            for variant in ("matching", "wrong_version", "wrong_symbol")
        }
        self.assertEqual(len(set(provider_hashes.values())), 3)

    def test_timeout_is_bounded_for_original_synthetic_loop_probe(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            result = run_timeout_experiment(
                work_directory=Path(folder) / "timeout",
                timeout_s=0.2,
            )
            self.assertEqual(result["schema"], "entrynav-linkage-timeout/v1")
            self.assertTrue(result["timed_out"])
            self.assertIsNone(result["returncode"])
            self.assertEqual(result["timeout_s"], 0.2)
            self.assertGreaterEqual(result["elapsed_s"], 0.1)
            self.assertLess(result["elapsed_s"], 5.0)
            self.assertNotIn(folder, result["stdout"])
            self.assertNotIn(folder, result["stderr"])
        with self.assertRaises(LinkageRuntimeError):
            run_timeout_experiment(work_directory=".", timeout_s=0)
        with self.assertRaises(LinkageRuntimeError):
            run_runtime_experiment(timeout_s=0)

    def test_runner_only_executes_fixed_original_probes(self) -> None:
        source = Path("tools/linkage_runtime.py").read_text(encoding="utf-8")
        self.assertIn("build_probe_matrix", source)
        self.assertIn("build_timeout_probe", source)
        self.assertIn("LD_BIND_NOW=1", source)
        self.assertIn("timeout=timeout_s", source)
        self.assertNotIn("shell=True", source)
        self.assertNotIn("sys.argv", source)
        self.assertNotIn("input execution", source)
        for row in self.result["variants"]:
            self.assertEqual(row["variant"], row["variant"].lower())
            self.assertIn(row["variant"], {"matching", "wrong_version", "wrong_symbol"})


if __name__ == "__main__":
    unittest.main()
