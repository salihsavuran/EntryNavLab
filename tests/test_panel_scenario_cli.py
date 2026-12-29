from __future__ import annotations

import io
import tempfile
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from unittest import mock

from emulator import panel
from emulator.panel import ScenarioFileError, load_scenario_path, main

FIXTURE = Path("tests/fixtures/scenario_idle_acceleration_stop.json")


class PanelScenarioCliTests(unittest.TestCase):
    def test_load_scenario_path_validates_regular_local_json(self) -> None:
        events = load_scenario_path(FIXTURE)
        self.assertEqual(len(events), 7)
        self.assertEqual(events[0].t_ms, 0)

        with tempfile.TemporaryDirectory() as folder:
            tmp = Path(folder)
            missing = tmp / "missing.json"
            directory = tmp / "directory"
            directory.mkdir()
            malformed = tmp / "malformed.json"
            malformed.write_text("[", encoding="utf-8")
            bad_schema = tmp / "bad-schema.json"
            bad_schema.write_text('{"t_ms": 0}', encoding="utf-8")
            binary = tmp / "binary.json"
            binary.write_bytes(b"\xff\xfe")
            link = tmp / "link.json"
            link.symlink_to(FIXTURE.resolve())
            for path in (missing, directory, malformed, bad_schema, binary, link):
                with self.subTest(path=path.name):
                    with self.assertRaises(ScenarioFileError):
                        load_scenario_path(path)
        for raw in ("", "https://example.invalid/scenario.json", "a\x00b"):
            with self.assertRaises(ScenarioFileError):
                load_scenario_path(raw)

    def test_invalid_scenario_never_launches_guest_or_tk(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            bad = Path(folder) / "bad.json"
            bad.write_text("[]", encoding="utf-8")
            stderr = io.StringIO()
            with mock.patch.object(panel, "Guest", side_effect=AssertionError("guest launched")), \
                 mock.patch.object(panel, "display", side_effect=AssertionError("Tk launched")), \
                 redirect_stderr(stderr):
                rc = main(["--scenario", str(bad)])
                rc_check = main(["--check", "--scenario", str(bad)])
                rc_missing = main(["--scenario", str(Path(folder) / "missing.json")])
            self.assertNotEqual(rc, 0)
            self.assertNotEqual(rc_check, 0)
            self.assertNotEqual(rc_missing, 0)
            self.assertIn("error:", stderr.getvalue())

    def test_valid_scenario_passes_events_and_keeps_existing_modes(self) -> None:
        calls = []

        def fake_display(smoke=False, scenario_events=(), preview_smoke=False):
            calls.append((smoke, scenario_events, preview_smoke))

        with mock.patch.object(panel, "display", fake_display), \
             mock.patch.object(panel, "Guest", side_effect=AssertionError("guest launched")):
            self.assertEqual(main(["--scenario", str(FIXTURE)]), 0)
            self.assertEqual(main(["--smoke", "--scenario", str(FIXTURE)]), 0)
            self.assertEqual(main([]), 0)
        self.assertEqual(calls[0][0], False)
        self.assertEqual(len(calls[0][1]), 7)
        self.assertEqual(calls[0][2], False)
        self.assertEqual(calls[1][0], True)
        self.assertEqual(len(calls[1][1]), 7)
        self.assertEqual(calls[1][2], False)
        self.assertEqual(calls[2], (False, (), False))
        with mock.patch.object(panel, "Guest", side_effect=AssertionError("guest launched")):
            stderr = io.StringIO()
            with redirect_stderr(stderr):
                rc = main(["--unknown"])
        self.assertEqual(rc, 2)
        self.assertIn("unsupported argument", stderr.getvalue())

    def test_check_mode_still_runs_check_and_help_works(self) -> None:
        with mock.patch.object(panel, "check") as check, \
             mock.patch.object(panel, "display", side_effect=AssertionError("Tk launched")):
            self.assertEqual(main(["--check", "--scenario", str(FIXTURE)]), 0)
            check.assert_called_once_with()
        buf = io.StringIO()
        from contextlib import redirect_stdout

        with redirect_stdout(buf):
            self.assertEqual(main(["--help"]), 0)
        self.assertIn("--scenario PATH", buf.getvalue())


if __name__ == "__main__":
    unittest.main()
