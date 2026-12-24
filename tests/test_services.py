"""Run only the lab shell state machine. No emulator or data files required."""
import subprocess
import unittest
from pathlib import Path

from simulation.vehicle.model import drive


class Services(unittest.TestCase):
    def run_keys(self, keys):
        services = Path("emulator/guest/services.sh")
        script = """
        set -eu
        . "$1"
        shift
        ignition=1 volume=5
        power_service
        for key in "$@"; do
            controller "$key"
            echo "$ignition $speed $rpm $phone $play $volume $position"
        done
        """
        result = subprocess.run(["sh", "-c", script, "test", str(services), *keys],
                                check=True, capture_output=True, text=True, timeout=5)
        return [tuple(map(int, row.split())) for row in result.stdout.splitlines()]

    def test_vehicle_replay(self):
        rows = self.run_keys(["back", "power", "left", "left", "enter", "enter"])
        self.assertEqual([rows[i][:3] for i in (0, 1, 5)],
                         [(int(s.ignition), s.speed_kmh, s.rpm) for s in drive()])

    def test_media_clock_and_power(self):
        keys = "power right right enter enter back left left enter enter".split()
        rows = self.run_keys(keys + ["tick"] * 180 + ["power", "tick"])
        self.assertEqual(rows[-4][3:], (1, 1, 5, 179))
        self.assertEqual(rows[-3][3:], (1, 1, 5, 0))
        self.assertEqual(rows[-1], (0, 0, 0, 0, 0, 5, 0))
