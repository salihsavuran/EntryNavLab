from pathlib import Path
import unittest

from tools.update import inventory

SAMPLE = Path("firmware/local/UPD07041.bin")


class UpdateRuntime(unittest.TestCase):
    @unittest.skipUnless(SAMPLE.is_file(), "private reviewed sample absent")
    def test_runtime_profile(self):
        with SAMPLE.open("rb") as stream:
            report = inventory(stream.read(2775041))
        self.assertEqual(report["subsystems"], {
            "MV": {"id": "00001E44", "version": "110.005.011"},
            "TV": {"id": "00001E45", "version": "110.005.030"},
            "HV": {"id": "00002450", "version": "130.017.032"},
        })
        counts = {"18414D": 15, "18414B": 3, "18414A": 9, "18414C": 1, "15034A": 3}
        self.assertEqual(report["fis_entity_tags"], {
            f"fisdb/{key}.xml": ["T2"] * count for key, count in counts.items()
        })
        paths = [path for group in report["fis_paths"].values() for path in group]
        self.assertEqual([p for p in paths if "/hmi/" in p], ["/opt/hmi/data/ro/license.txt"])
        self.assertIn("/bin/earlystarter", paths)
        self.assertEqual(set(report["graphics_notices"]), {
            "DevIL", "FontConfig", "FreeType", "HarfBuzz", "liberation-fonts",
            "libjpeg", "libpng", "LibTIFF", "OpenGL ES",
        })
        evidence = report["hmi_evidence"]
        self.assertIn("/optmmc/hmi/bin/HmiMain3D", evidence["bin/earlystarter"]["references"])
        self.assertEqual(evidence["ceconn/lib/ceconn/logo.bmp"]["bytes"], 0)
        self.assertFalse(any(name.endswith("/HmiMain3D") for name in report["files"]))
        objects = report["elf"]
        self.assertEqual(report["ecu"], ["EntryNav"])
        self.assertEqual(len(report["files"]), 35)
        self.assertEqual(len(objects), 22)
        self.assertEqual(len({e["sha256"] for e in objects}), 22)
        self.assertTrue(all(e["little"] and e["bits"] == 32 and
                            e["machine"] == "EM_ARM" and
                            "Tag_ABI_VFP_args: VFP registers" in e["attributes"]
                            for e in objects))
        self.assertEqual(sum('Tag_CPU_name: "Cortex-A9"' in e["attributes"]
                             for e in objects), 18)
        self.assertEqual([i for e in objects for i in e["interp"]],
                         ["/lib/ld-linux.so.3"] * 4)
        needed = {n for e in objects for n in e["needed"]}
        provided = {n for e in objects for n in e["sonames"]}
        self.assertEqual((len(needed), len(needed - provided)), (59, 54))
        versions = {v for e in objects for group in e["version_needs"].values()
                    for v in group}
        self.assertTrue({"GLIBC_2.4", "GLIBCXX_3.4.14", "LIBSYSTEMD_DAEMON_31"} <= versions)

        for obj in objects:
            self.assertIn("Tag_FP_arch: VFPv3-D16", obj["attributes"])
            self.assertIn("Tag_THUMB_ISA_use: Thumb-2", obj["attributes"])
        hits = report["platform_tokens"]
        self.assertEqual(hits["bin/earlystarter"], [
            "/dev/tegra_sema", "/dev/tegra_rpc", "tegra_drv.so", "libTegra2Renderer.so"])
        self.assertEqual(hits["ceconn/etc/custom.conf"], ["tegra-ehci.0", "tegra-ehci.2"])
        self.assertEqual(hits["hmi/data/ro/license.txt"], ["TEGRA_linux-3.1.10"])
        self.assertEqual(hits["media/bin/vmostAuxInUSB"], ["TEGRA_GST_OPENMAX"])
        self.assertEqual(len(hits), 5)
        self.assertEqual(sum(map(len, hits.values())), 9)

        packages = report["packages"]
        self.assertEqual(len(packages), 5)
        self.assertEqual(len({e["package"] for e in objects}), 4)
        self.assertEqual(len(report["outer_evidence"]), 7)
        self.assertFalse(any(report["outer_evidence"].values()))
        counts = {}
        for name, package in packages.items():
            self.assertEqual(package["descriptor_id"], name.split("_")[1])
            self.assertFalse(package["hwel_word_present"])
            [(archive, payload)] = package["payloads"].items()
            counts[archive.split("_0315")[0]] = (
                len(payload["regular"]), len(payload["symlinks"]),
                sum(e["package"] == name for e in objects))
        self.assertEqual(counts, {
            "multimedia": (10, 6, 9), "connectivity": (5, 0, 3),
            "ceconn": (13, 16, 9), "hmi-license": (2, 0, 0),
            "boot_conf-kisu.tar.gz": (5, 0, 1),
        })
        self.assertEqual([e["linux_abi"] for e in objects if e["interp"]],
                         ["3.1.10"] * 4)
        self.assertEqual(report["dependencies"],
                         [["SWFL", "00002466", "110", "002", "002",
                           "110", "002", "002"]] * 5)
        index = report["dependency_index"]
        self.assertEqual(set(index), needed)
        self.assertEqual({n for n, d in index.items() if d["soname_matches"]},
                         needed & provided)
        self.assertIn("GLIBC_2.4", index["libc.so.6"]["versions"])

    def test_dependency_index_without_firmware(self):
        from tools.update import dependency_index

        def obj(path, versions):
            return dict(path=path, needed=["libc.so.6", "unknown"],
                        sonames=[], version_needs={"libc.so.6": versions})

        index = dependency_index([obj("b", ["v1"]), obj("a", ["v2", "v1"])])
        self.assertEqual(index["libc.so.6"]["versions"], ["v1", "v2"])
        self.assertEqual(index["unknown"]["consumers"], ["a", "b"])
        self.assertEqual(index["unknown"]["category"], "unclassified")
        self.assertEqual(index["unknown"]["soname_matches"], [])

    def test_platform_tokens(self):
        from tools.update import platform_tokens

        self.assertEqual(platform_tokens(b"integral integrated granular"), [])
        self.assertEqual(platform_tokens(b"TEGRA_DRV.SO\x00mpc5668g"),
                         ["tegra_drv.so", "MPC5668G"])

    @unittest.skipUnless(SAMPLE.is_file(), "private reviewed sample absent")
    def test_photographed_swfl_outside_update_range(self):
        # Manual transcription from photos 6 and 7, separate from TV/MV.
        observed = (100, 11, 1)
        with SAMPLE.open("rb") as stream:
            deps = inventory(stream.read(2775041))["dependencies"]
        self.assertEqual(len(deps), 5)
        for kind, identifier, *bounds in deps:
            self.assertEqual((kind, identifier), ("SWFL", "00002466"))
            low = tuple(map(int, bounds[:3]))
            high = tuple(map(int, bounds[3:]))
            self.assertEqual(low, high)
            self.assertLess(observed, low)
