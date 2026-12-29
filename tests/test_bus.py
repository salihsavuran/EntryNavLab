from __future__ import annotations

import unittest

from simulation.bus import PublishReport, SubscriberBus, SubscriberFailure


class BusTests(unittest.TestCase):
    def test_ordering_and_topic_isolation(self) -> None:
        bus = SubscriberBus()
        seen: list[tuple[str, int]] = []
        first = bus.subscribe("vehicle", lambda event: seen.append(("first", event)))
        second = bus.subscribe("vehicle", lambda event: seen.append(("second", event)))
        other = bus.subscribe("controller", lambda event: seen.append(("controller", event)))
        report = bus.publish("vehicle", 7)
        self.assertIsInstance(report, PublishReport)
        self.assertEqual(report.delivered, (first.id, second.id))
        self.assertEqual(report.failures, ())
        self.assertEqual(seen, [("first", 7), ("second", 7)])
        self.assertEqual(bus.subscriber_count("vehicle"), 2)
        self.assertEqual(bus.subscriber_count("controller"), 1)
        self.assertEqual(other.topic, "controller")

    def test_unsubscribe_stops_delivery_idempotently(self) -> None:
        bus = SubscriberBus()
        seen: list[int] = []
        first = bus.subscribe("vehicle", lambda event: seen.append(1))
        second = bus.subscribe("vehicle", lambda event: seen.append(2))
        self.assertTrue(bus.unsubscribe(first))
        self.assertFalse(bus.unsubscribe(first))
        self.assertFalse(first.active)
        report = bus.publish("vehicle", 0)
        self.assertEqual(report.delivered, (second.id,))
        self.assertEqual(seen, [2])
        self.assertTrue(bus.unsubscribe(second))
        self.assertEqual(bus.publish("vehicle", 0).delivered, ())
        self.assertEqual(bus.subscriber_count("vehicle"), 0)
        with self.assertRaises(ValueError):
            bus.unsubscribe("not-a-subscription")  # type: ignore[arg-type]

    def test_visible_failures_do_not_stop_later_subscribers(self) -> None:
        bus = SubscriberBus()
        seen: list[str] = []

        def bad(event):
            seen.append("bad-started")
            raise RuntimeError(f"boom {event}")

        def good(event):
            seen.append(f"good-{event}")

        first = bus.subscribe("vehicle", bad)
        second = bus.subscribe("vehicle", good)
        report = bus.publish("vehicle", 9)
        self.assertEqual(report.delivered, (second.id,))
        self.assertEqual(
            report.failures,
            (
                SubscriberFailure(
                    topic="vehicle",
                    subscriber_id=first.id,
                    error="RuntimeError: boom 9",
                ),
            ),
        )
        self.assertEqual(seen, ["bad-started", "good-9"])
        self.assertEqual(bus.failure_log, report.failures)
        # A later publish reports only its own failure and still delivers.
        report2 = bus.publish("vehicle", 10)
        self.assertEqual(report2.delivered, (second.id,))
        self.assertEqual(len(report2.failures), 1)
        self.assertIn("boom 10", report2.failures[0].error)
        self.assertEqual(len(bus.failure_log), 2)

    def test_unsubscribe_during_publish_is_respected(self) -> None:
        bus = SubscriberBus()
        calls: list[int] = []
        holder = {}

        def first_callback(event):
            calls.append(1)
            bus.unsubscribe(holder["second"])

        first = bus.subscribe("vehicle", first_callback)
        holder["second"] = bus.subscribe("vehicle", lambda event: calls.append(2))
        report = bus.publish("vehicle", 1)
        self.assertEqual(report.delivered, (first.id,))
        self.assertEqual(calls, [1])

    def test_invalid_subscribe_and_publish_inputs(self) -> None:
        bus = SubscriberBus()
        for topic in ("", None, 1):
            with self.assertRaises(ValueError):
                bus.subscribe(topic, lambda event: None)  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            bus.subscribe("vehicle", "not-callable")  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            bus.publish("", 1)
        with self.assertRaises(ValueError):
            bus.publish(None, 1)  # type: ignore[arg-type]


if __name__ == "__main__":
    unittest.main()
