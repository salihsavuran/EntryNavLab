"""Run with system Python, using temporary synthetic fixtures only."""
import tempfile
import unittest
from pathlib import Path
from PIL import Image
from resources import TARGETS, catalog, load_asset
from id4 import render
from panel import State


class ResourceTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.cache = self.root / "cache"
        self.source = self.root / "source"
        self.unit = self.source / "SWFL_00002466_100_011_001"
        self.unit.mkdir(parents=True)

    def test_roundtrip(self):
        self.assertEqual(len(TARGETS), 16)
        Image.new("RGBA", (30,30), "lime").save(self.unit / "icon.png")
        Image.new("RGB", (800,480), "blue").save(self.unit / "background.bmp")
        bg, icon = catalog(self.source, self.cache)
        self.assertTrue(icon["target_version_match"])
        assets = [load_asset(i["sha256"], self.cache) for i in (bg, icon)]
        state = State(0,0,0,0,5,1,0,800,0)
        frame = render(state, icon=assets[1], background=assets[0])
        self.assertEqual(frame.getpixel((86,259)), (0,255,0))
        self.assertEqual(frame.getpixel((0,479)), (0,0,255))
        with self.assertRaises(ValueError):
            render(state, background=assets[1])
        (self.cache / icon["sha256"]).write_bytes(b"changed")
        with self.assertRaises(ValueError):
            load_asset(icon["sha256"], self.cache)

    def test_file_lists(self):
        from manifest import MAIN, review
        (self.unit / "files.txt").write_text(
            "/opt/hmi/data/ro/license.txt\n/optmmc/hmi/data/icon.png\n"
            "/optmmc/hmi/../bin/HmiMain3D\nreference " + MAIN)
        other = self.source / "SWFL-00002466-110.002.002"
        other.mkdir()
        (other / "files.txt").write_text(MAIN)
        rows = review(self.source)["00002466"]["lists"]
        target = next(x for x in rows if x["matches"])
        self.assertEqual(set(target["paths"]), {"license", "image_candidate"})
        self.assertIn("main_application", next(x for x in rows if not x["matches"])["paths"])

    def test_exclusions(self):
        (self.unit / "logo.bmp").touch()
        (self.unit / "bad.jpg").write_bytes(b"\xff\xd8\xff\xeb\0\0")
        (self.unit / "link.png").symlink_to(self.unit / "bad.jpg")
        (self.unit / "HmiMain3D").write_bytes(b"dummy")
        other = self.source / "SWFL-00002466-110.002.002"
        other.mkdir()
        Image.new("RGB", (4,4)).save(other / "small.jpg")
        items = catalog(self.source, self.cache)
        self.assertCountEqual([i["status"] for i in items],
                              ["image","invalid","empty","hmi_filename_only"])
        self.assertFalse(next(i for i in items if i["status"]=="image")["target_version_match"])
        with self.assertRaises(ValueError):
            load_asset("../outside", self.cache)


if __name__ == "__main__":
    unittest.main()
