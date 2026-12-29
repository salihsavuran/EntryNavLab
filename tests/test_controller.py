from __future__ import annotations

import unittest

from simulation.controller.events import (
    ControllerEvent,
    ControllerState,
    apply_controller_event,
    order_controller_events,
    reduce_controller_events,
)


class ControllerEventTests(unittest.TestCase):
    def test_base_actions_validate(self) -> None:
        events = (
            ControllerEvent(0, "menu"),
            ControllerEvent(10, "rotate", "right"),
            ControllerEvent(20, "rotate", "left"),
            ControllerEvent(30, "select"),
            ControllerEvent(40, "back"),
        )
        state = reduce_controller_events(ControllerState(), events)
        self.assertTrue(state.menu_open is False)
        self.assertEqual(state.selection, 0)
        self.assertEqual(state.last_selected, 0)
        state = apply_controller_event(ControllerState(), ControllerEvent(0, "menu"))
        self.assertTrue(state.menu_open)
        state = apply_controller_event(state, ControllerEvent(10, "rotate", "left"))
        self.assertEqual(state.selection, 6)
        state = apply_controller_event(state, ControllerEvent(20, "select"))
        self.assertEqual(state.last_selected, 6)
        state = apply_controller_event(state, ControllerEvent(30, "back"))
        self.assertFalse(state.menu_open)
        state = apply_controller_event(state, ControllerEvent(40, "rotate", "right"))
        self.assertEqual(state.selection, 0)

    def test_unknown_actions_and_invalid_values_rejected(self) -> None:
        bad_events = [
            (0, "unknown"),
            (0, "rotate"),
            (0, "rotate", "up"),
            (0, "select", "x"),
            (0, "back", None, "press"),
            (-1, "menu"),
            (True, "menu"),
            (0, "menu", None, "press"),
        ]
        for args in bad_events:
            with self.subTest(args=args):
                with self.assertRaises(ValueError):
                    ControllerEvent(*args)  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            order_controller_events([("bad",)])  # type: ignore[list-item]

    def test_tie_order_preserved_stably(self) -> None:
        input_order = (
            ControllerEvent(100, "menu"),
            ControllerEvent(100, "rotate", "right"),
            ControllerEvent(50, "select"),
            ControllerEvent(100, "back"),
            ControllerEvent(150, "rotate", "left"),
        )
        ordered = order_controller_events(input_order)
        self.assertEqual(
            ordered,
            (
                ControllerEvent(50, "select"),
                ControllerEvent(100, "menu"),
                ControllerEvent(100, "rotate", "right"),
                ControllerEvent(100, "back"),
                ControllerEvent(150, "rotate", "left"),
            ),
        )
        # Repeated calls do not perturb equal-timestamp tie order.
        self.assertEqual(order_controller_events(ordered), ordered)
        # Reversing the input reverses ties but still keeps them as a tie group.
        reversed_order = order_controller_events(reversed(ordered))
        self.assertEqual(reversed_order[:2], (ControllerEvent(50, "select"), ControllerEvent(100, "back")))

    def test_reducer_is_immutable_and_validates_inputs(self) -> None:
        state = ControllerState(selection=3)
        updated = apply_controller_event(state, ControllerEvent(0, "rotate", "right"))
        self.assertEqual(state.selection, 3)
        self.assertEqual(updated.selection, 4)
        with self.assertRaises(ValueError):
            apply_controller_event(state, ("bad",))  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            apply_controller_event(("bad",), ControllerEvent(0, "menu"))  # type: ignore[arg-type]

    def test_volume_and_track_bounds(self) -> None:
        state = ControllerState(volume=5, track_index=1, track_count=3)
        state = reduce_controller_events(
            state,
            (
                ControllerEvent(0, "volume", "up"),
                ControllerEvent(1, "volume", "up"),
                ControllerEvent(2, "volume", "up"),
            ),
        )
        self.assertEqual(state.volume, 8)
        state = apply_controller_event(state, ControllerEvent(3, "track", "next"))
        self.assertEqual(state.track_index, 2)
        state = apply_controller_event(state, ControllerEvent(4, "track", "next"))
        self.assertEqual(state.track_index, 2)
        state = apply_controller_event(state, ControllerEvent(5, "volume", "up"))
        state = apply_controller_event(state, ControllerEvent(6, "volume", "up"))
        state = apply_controller_event(state, ControllerEvent(7, "volume", "up"))
        self.assertEqual(state.volume, 10)
        state = apply_controller_event(state, ControllerEvent(8, "volume", "up"))
        self.assertEqual(state.volume, 10)
        state = reduce_controller_events(
            state,
            [ControllerEvent(9 + i, "volume", "down") for i in range(12)],
        )
        self.assertEqual(state.volume, 0)
        state = apply_controller_event(state, ControllerEvent(30, "volume", "down"))
        self.assertEqual(state.volume, 0)
        state = reduce_controller_events(
            state,
            [ControllerEvent(31 + i, "track", "prev") for i in range(5)],
        )
        self.assertEqual(state.track_index, 0)
        self.assertEqual(state.held_buttons, frozenset())

    def test_steering_held_buttons_and_releases(self) -> None:
        state = ControllerState(volume=5, track_index=0, track_count=3)
        events = (
            ControllerEvent(0, "steering", "volume_up", "press"),
            ControllerEvent(1, "steering", "volume_up", "press"),  # held: ignored
            ControllerEvent(2, "steering", "volume_down", "press"),
            ControllerEvent(3, "steering", "volume_up", "release"),
            ControllerEvent(4, "steering", "volume_up", "press"),  # re-press after release
            ControllerEvent(5, "steering", "track_next", "press"),
            ControllerEvent(6, "steering", "track_next", "release"),
        )
        state = reduce_controller_events(state, events)
        self.assertEqual(state.volume, 6)
        self.assertEqual(state.track_index, 1)
        self.assertEqual(state.held_buttons, frozenset({"volume_up", "volume_down"}))
        # Releases of all held buttons clear the held set and do not alter values.
        released = reduce_controller_events(
            state,
            (
                ControllerEvent(7, "steering", "volume_up", "release"),
                ControllerEvent(8, "steering", "volume_down", "release"),
                ControllerEvent(9, "steering", "volume_down", "release"),  # idempotent
            ),
        )
        self.assertEqual(released.held_buttons, frozenset())
        self.assertEqual(released.volume, 6)
        self.assertEqual(released.track_index, 1)
        # Track button bounds through steering press/release.
        at_end = reduce_controller_events(
            released,
            (
                ControllerEvent(10, "steering", "track_next", "press"),
                ControllerEvent(11, "steering", "track_next", "release"),
                ControllerEvent(12, "steering", "track_next", "press"),
                ControllerEvent(13, "steering", "track_next", "release"),
                ControllerEvent(14, "steering", "track_next", "press"),
            ),
        )
        self.assertEqual(at_end.track_index, 2)
        self.assertEqual(at_end.held_buttons, frozenset({"track_next"}))

    def test_invalid_steering_and_feature_values_rejected(self) -> None:
        bad_events = [
            (0, "steering", "volume_up"),  # missing phase
            (0, "steering", "volume_up", "down"),
            (0, "steering", "mute", "press"),
            (0, "volume", "left"),
            (0, "track", "up"),
            (0, "volume", "up", "press"),
            (0, "track", "next", "press"),
        ]
        for args in bad_events:
            with self.subTest(args=args):
                with self.assertRaises(ValueError):
                    ControllerEvent(*args)  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            ControllerState(held_buttons=frozenset({"unknown"}))  # type: ignore[arg-type]


if __name__ == "__main__":
    unittest.main()
