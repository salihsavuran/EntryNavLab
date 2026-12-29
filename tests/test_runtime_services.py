from __future__ import annotations

import json
import subprocess
import sys
import unittest
from pathlib import Path

from tools.runtime_services import (
    COMPONENT_GROUPS,
    FakeBehavior,
    FakeClock,
    FakeServiceRuntime,
    MissingService,
    PUBLIC_SERVICES,
    ServiceCycle,
    ServiceFailed,
    ServiceTimeout,
    build_readiness_plan,
    describe_model,
)

ROOT = Path(__file__).resolve().parents[1]


class ServicePrerequisiteModelTests(unittest.TestCase):
    def test_categories_are_separate_and_model_has_no_protocol_guesses(self) -> None:
        for category in ("X11/XCB", "EGL/GLES2", "LayerManager", "vMOST", "D-Bus"):
            self.assertIn(category, COMPONENT_GROUPS)
        self.assertEqual(COMPONENT_GROUPS["EGL/GLES2"]["services"], [])
        self.assertIn("libEGL.so", COMPONENT_GROUPS["EGL/GLES2"]["libraries"])
        self.assertIn("libGLESv2.so", COMPONENT_GROUPS["EGL/GLES2"]["libraries"])
        self.assertIn("X.service", COMPONENT_GROUPS["X11/XCB"]["services"])
        self.assertIn("LayerManager.service", COMPONENT_GROUPS["LayerManager"]["services"])
        self.assertEqual(
            set(COMPONENT_GROUPS["vMOST"]["services"]),
            {"vmostd.socket", "vmostd.service", "videoserver.service"},
        )
        self.assertEqual(COMPONENT_GROUPS["D-Bus"]["services"], ["dbus.service"])
        self.assertEqual(PUBLIC_SERVICES["HMI.service"].requires, ("LayerManager.service", "vmostd.socket"))
        self.assertEqual(PUBLIC_SERVICES["HMI.service"].wants, ("videoserver.service",))
        self.assertEqual(
            PUBLIC_SERVICES["HMI.service"].after,
            ("LayerManager.service", "vmostd.service", "videoserver.service"),
        )
        self.assertEqual(PUBLIC_SERVICES["HMI.service"].before, ("multi-user.target",))
        self.assertIn("DISPLAY=:0.0", PUBLIC_SERVICES["HMI.service"].public_note)
        self.assertIn("no explicit", PUBLIC_SERVICES["HMI.service"].public_note.lower().replace("unit.", "unit;"))
        model = describe_model()
        self.assertEqual(set(model["services"]), set(PUBLIC_SERVICES))
        self.assertIn("no systemd", model["scope"].lower())
        self.assertNotIn("protocol payload", json.dumps(model).lower())

    def test_readiness_order_places_prerequisites_before_dependents(self) -> None:
        plan = build_readiness_plan("HMI.service")
        positions = {name: index for index, name in enumerate(plan.order)}
        for dependency, dependent in (
            ("dbus.service", "LayerManager.service"),
            ("X.service", "LayerManager.service"),
            ("dbus.service", "videoserver.service"),
            ("vmostd.socket", "vmostd.service"),
            ("vmostd.socket", "HMI.service"),
            ("dlt.service", "vmostd.service"),
            ("vmostd.service", "videoserver.service"),
            ("vmostd.service", "HMI.service"),
            ("videoserver.service", "HMI.service"),
            ("LayerManager.service", "HMI.service"),
        ):
            with self.subTest(dependency=dependency, dependent=dependent):
                self.assertLess(positions[dependency], positions[dependent])
        self.assertEqual(plan.order[-1], "HMI.service")
        self.assertIn("LayerManager.service", plan.required_services)
        self.assertIn("vmostd.socket", plan.required_services)
        self.assertIn("videoserver.service", plan.optional_services)
        self.assertEqual(plan.skipped_missing_optional, ())
        # Deterministic repeat.
        self.assertEqual(plan, build_readiness_plan("HMI.service"))
        self.assertEqual(plan.to_dict()["order"], list(plan.order))

    def test_missing_required_and_missing_optional_services(self) -> None:
        with self.assertRaises(MissingService) as caught:
            build_readiness_plan(
                "HMI.service",
                installed=set(PUBLIC_SERVICES) - {"dbus.service"},
            )
        # Missing dbus is required through LayerManager first in this model.
        self.assertEqual(caught.exception.missing, "dbus.service")
        with self.assertRaises(MissingService):
            build_readiness_plan(
                "LayerManager.service",
                installed=set(PUBLIC_SERVICES) - {"dbus.service"},
            )
        with self.assertRaises(MissingService):
            build_readiness_plan(
                "HMI.service",
                installed=set(PUBLIC_SERVICES) - {"vmostd.socket"},
            )

        # Missing wanted services are reported as skipped, not hard failures.
        installed = set(PUBLIC_SERVICES) - {"videoserver.service", "X.service"}
        plan = build_readiness_plan("HMI.service", installed=installed)
        self.assertEqual(
            plan.skipped_missing_optional, ("X.service", "videoserver.service")
        )
        self.assertNotIn("videoserver.service", plan.order)
        self.assertNotIn("X.service", plan.order)
        self.assertEqual(plan.order[-1], "HMI.service")
        self.assertNotIn("X.service", plan.required_services)

    def test_cycle_detection_in_fake_model(self) -> None:
        from dataclasses import replace

        model = dict(PUBLIC_SERVICES)
        model["dbus.service"] = replace(
            model["dbus.service"], requires=("LayerManager.service",)
        )
        with self.assertRaises(ServiceCycle):
            build_readiness_plan("HMI.service", services=model)

    def test_fake_runtime_ordering_and_timeouts_without_sleeps(self) -> None:
        plan = build_readiness_plan("HMI.service")
        clock = FakeClock()
        behaviors = {
            "dbus.service": FakeBehavior(ready_after_ms=200),
            "LayerManager.service": FakeBehavior(ready_after_ms=300),
            "vmostd.service": FakeBehavior(ready_after_ms=100),
            "HMI.service": FakeBehavior(ready_after_ms=50),
        }
        runtime = FakeServiceRuntime(plan, clock=clock, behaviors=behaviors, tick_ms=50)
        result = runtime.bring_up(timeout_ms=1000)
        self.assertTrue(result["ready"])
        self.assertEqual(result["target"], "HMI.service")
        self.assertEqual(result["started_order"], list(plan.order))
        self.assertEqual(result["ready_order"], list(plan.order))
        self.assertEqual(result["elapsed_ms"], 650)
        self.assertEqual(runtime.failed_optional, [])
        self.assertEqual(clock.now_ms, 650)

        # A hard prerequisite exceeding timeout stops startup with a timeout.
        plan2 = build_readiness_plan("LayerManager.service")
        clock2 = FakeClock()
        runtime2 = FakeServiceRuntime(
            plan2,
            clock=clock2,
            behaviors={"dbus.service": FakeBehavior(ready_after_ms=5000)},
            tick_ms=100,
        )
        with self.assertRaises(ServiceTimeout) as timeout:
            runtime2.bring_up(timeout_ms=500)
        self.assertEqual(timeout.exception.service, "dbus.service")
        self.assertEqual(clock2.now_ms, 500)
        self.assertEqual(runtime2.started_order[-1], "dbus.service")
        self.assertGreaterEqual(len(runtime2.started_order), 1)
        self.assertNotIn("dbus.service", runtime2.ready_order)
        self.assertNotIn("LayerManager.service", runtime2.ready_order)

        # Optional service failure does not prevent HMI readiness.
        plan3 = build_readiness_plan("HMI.service")
        clock3 = FakeClock()
        runtime3 = FakeServiceRuntime(
            plan3,
            clock=clock3,
            behaviors={"videoserver.service": FakeBehavior(fail=True)},
            tick_ms=100,
        )
        result3 = runtime3.bring_up(timeout_ms=1000)
        self.assertTrue(result3["ready"])
        self.assertEqual(result3["failed_optional"], ["videoserver.service"])
        self.assertIn("videoserver.service", result3["started_order"])
        self.assertNotIn("videoserver.service", result3["ready_order"])

        # Optional timeout is also isolated to the optional list.
        plan4 = build_readiness_plan("HMI.service")
        runtime4 = FakeServiceRuntime(
            plan4,
            clock=FakeClock(),
            behaviors={"videoserver.service": FakeBehavior(ready_after_ms=5000)},
            tick_ms=100,
        )
        result4 = runtime4.bring_up(timeout_ms=400)
        self.assertTrue(result4["ready"])
        self.assertEqual(result4["failed_optional"], ["videoserver.service"])

        # A hard service failure propagates.
        plan5 = build_readiness_plan("LayerManager.service")
        runtime5 = FakeServiceRuntime(
            plan5,
            clock=FakeClock(),
            behaviors={"dbus.service": FakeBehavior(fail=True)},
        )
        with self.assertRaises(ServiceFailed):
            runtime5.bring_up(timeout_ms=1000)

    def test_cli_model(self) -> None:
        result = subprocess.run(
            [sys.executable, "-m", "tools.runtime_services", "--model"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=10,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        parsed = json.loads(result.stdout)
        self.assertIn("services", parsed)
        self.assertIn("component_groups", parsed)


if __name__ == "__main__":
    unittest.main()
