from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from elftools.common.exceptions import ELFError
from simulation.vehicle.model import State
from tools.inspect_image import inspect


class Lab(unittest.TestCase):
    def test_guests(self) -> None:
        for name, machine in [("arm", "EM_ARM"), ("aarch64", "EM_AARCH64")]:
            data = inspect(Path(".lab") / name)
            self.assertEqual(data["machine"], machine)
            self.assertEqual(data["needed"], [])

    def test_native(self) -> None:
        self.assertIn("interpreter", inspect(Path(sys.executable).resolve()))

    def test_inputs(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            p = Path(folder) / "sample"
            p.write_bytes(b"abc")
            self.assertEqual(inspect(p)["sha256"], "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad")
            p.write_bytes(b"hsqs")
            self.assertEqual(inspect(p)["magic_hint"], "SquashFS")
            p.write_bytes(b"\x7fELF")
            with self.assertRaises(ELFError):
                inspect(p)

    def test_model(self) -> None:
        with self.assertRaises(ValueError):
            State(True, -1, 0)

    def test_mod(self) -> None:
        output = subprocess.check_output([sys.executable, "-m", "mods.hello-world.main"], text=True)
        self.assertEqual(len(output.splitlines()), 3)
        self.assertIn("30 km/h | 1800 rpm", output)

    def test_update_guard(self) -> None:
        from tools.update import inventory
        with self.assertRaises(ValueError):
            inventory(b"not the approved sample")
