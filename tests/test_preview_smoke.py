from __future__ import annotations

import inspect
import io
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

from emulator import panel
from emulator.panel import PREVIEW_SMOKE_TIMEOUT_MS, main

FIXTURE = Path("tests/fixtures/scenario_idle_acceleration_stop.json")


class PreviewSmokePathTests(unittest.TestCase):
    def test_cli_requires_scenario_and_dispatches_preview_smoke(self) -> None:
        calls = []

        def fake_display(smoke=False, scenario_events=(), preview_smoke=False):
            calls.append((smoke, scenario_events, preview_smoke))

        with mock.patch.object(panel, "display", fake_display), \
             mock.patch.object(panel, "Guest", side_effect=AssertionError("guest launched")):
            self.assertEqual(
                main(["--scenario", str(FIXTURE), "--preview-smoke"]), 0
            )
        self.assertEqual(calls[0][0], False)
        self.assertEqual(len(calls[0][1]), 7)
        self.assertTrue(calls[0][2])

        with mock.patch.object(panel, "display", side_effect=AssertionError("display launched")), \
             mock.patch.object(panel, "Guest", side_effect=AssertionError("guest launched")):
            stderr = io.StringIO()
            with redirect_stderr(stderr):
                self.assertEqual(main(["--preview-smoke"]), 2)
                self.assertEqual(
                    main(["--scenario", str(FIXTURE), "--preview-smoke", "--check"]),
                    2,
                )
                self.assertEqual(
                    main(["--scenario", str(FIXTURE), "--preview-smoke", "--smoke"]),
                    2,
                )
            self.assertIn("--preview-smoke requires --scenario", stderr.getvalue())
            self.assertIn("cannot be combined", stderr.getvalue())

        buf = io.StringIO()
        with redirect_stdout(buf):
            self.assertEqual(main(["--help"]), 0)
        self.assertIn("--preview-smoke", buf.getvalue())

    def test_display_contains_automated_tk_preview_smoke_and_timeout(self) -> None:
        self.assertGreaterEqual(PREVIEW_SMOKE_TIMEOUT_MS, 15000)
        source = inspect.getsource(panel.display)
        for token in (
            "PREVIEW-SMOKE initial=ok",
            "PREVIEW-SMOKE play=ok",
            "PREVIEW-SMOKE timeline=ok",
            "PREVIEW-SMOKE manual-guest=ok",
            "PREVIEW-SMOKE restart-seek=ok",
            "PREVIEW-SMOKE rate2x=ok",
            "PREVIEW-SMOKE passed",
            "preview_smoke_timeout",
            "root.after(PREVIEW_SMOKE_TIMEOUT_MS, preview_smoke_timeout)",
            'preview_buttons["play"].invoke()',
            'preview_buttons["pause"].invoke()',
            'preview_buttons["restart"].invoke()',
            'buttons["left"].invoke()',
            "seek_scale.set(1000)",
            'rate_buttons["2x"].invoke()',
            "strip_labels[key].cget(\"text\")",
            "assert preview_smoke_labels() == paused_labels",
            "Preview smoke failed or timed out",
        ):
            self.assertIn(token, source)
        # Smoke asserts visible label transitions and guest isolation without
        # running actual Tk/QEMU here.
        self.assertIn("Speed: 20 km/h", source)
        self.assertIn("Speed: 50 km/h", source)
        self.assertIn("RPM: 2400 rpm", source)
        self.assertIn("State(6, 0, 0, 0, 5, 1, 0, 800, 0)", source)

    def test_preview_smoke_display_requires_scenario_without_tk(self) -> None:
        with self.assertRaises(ValueError):
            panel.display(preview_smoke=True)


if __name__ == "__main__":
    unittest.main()
