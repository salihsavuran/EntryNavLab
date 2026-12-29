from __future__ import annotations

import unittest
from pathlib import Path

from tools.display_scene import (
    SCENE_SCHEMA,
    Layer,
    Rect,
    SceneError,
    SceneModel,
    Surface,
)

ROOT = Path(__file__).resolve().parents[1]


def pixels(width: int, height: int, value: int = 10) -> bytes:
    return bytes([value, value + 1, value + 2, 255]) * (width * height)


class DisplaySceneTests(unittest.TestCase):
    def test_surface_layer_ids_bounds_and_lifecycle(self) -> None:
        scene = SceneModel()
        self.assertEqual(scene.width, 800)
        self.assertEqual(scene.height, 480)
        surface = scene.create_surface(10, 10, pixels(10, 10))
        self.assertEqual(surface, 1)
        self.assertEqual(scene.get_surface(surface).width, 10)
        with self.assertRaises(SceneError) as caught:
            scene.create_surface(10, 10, pixels(10, 10), handle=surface)
        self.assertEqual(caught.exception.code, "duplicate_id")
        with self.assertRaises(SceneError) as caught:
            scene.create_surface(801, 1, b"")
        self.assertEqual(caught.exception.code, "invalid_dimensions")
        with self.assertRaises(SceneError) as caught:
            scene.create_surface(2, 2, bytes(3))
        self.assertEqual(caught.exception.code, "invalid_pixels")
        with self.assertRaises(SceneError):
            scene.create_surface(0, 2, b"")

        crop = Rect(0, 0, 4, 4)
        dest = Rect(0, 0, 4, 4)
        layer = scene.create_layer(surface, crop, dest, z_order=2, alpha=128)
        self.assertEqual(layer, 1)
        self.assertEqual(scene.get_layer(layer).alpha, 128)
        with self.assertRaises(SceneError) as caught:
            scene.create_layer(999, crop, dest)
        self.assertEqual(caught.exception.code, "invalid_handle")
        with self.assertRaises(SceneError) as caught:
            scene.create_layer(surface, crop, dest, handle=layer)
        self.assertEqual(caught.exception.code, "duplicate_id")
        for bad_crop in (
            Rect(-1, 0, 2, 2),
            Rect(0, -1, 2, 2),
            Rect(9, 0, 2, 2),
            Rect(0, 9, 2, 2),
        ):
            with self.subTest(crop=bad_crop):
                with self.assertRaises(SceneError) as caught:
                    scene.create_layer(surface, bad_crop, dest)
                self.assertEqual(caught.exception.code, "crop_out_of_bounds")
        with self.assertRaises(SceneError):
            Rect(0, 0, 0, 2)
        with self.assertRaises(SceneError):
            Rect(0, 0, 2, -1)
        with self.assertRaises(SceneError):
            Rect(5000, 0, 2, 2)
        with self.assertRaises(SceneError):
            scene.create_layer(surface, crop, dest, alpha=256)
        with self.assertRaises(SceneError):
            scene.create_layer(surface, crop, dest, alpha=True)
        with self.assertRaises(SceneError):
            scene.create_layer(surface, crop, dest, visible=1)  # type: ignore[arg-type]
        with self.assertRaises(SceneError):
            scene.create_layer(surface, crop, dest, z_order="top")  # type: ignore[arg-type]

        # Destination may clip offscreen; crop stays within surface bounds.
        clipped = scene.create_layer(
            surface, Rect(0, 0, 4, 4), Rect(-2, -2, 8, 8), z_order=1
        )
        self.assertEqual(scene.get_layer(clipped).destination.x, -2)
        ordered = scene.ordered_layers()
        self.assertEqual([entry.handle for entry in ordered], [clipped, layer])
        self.assertEqual(
            [entry.handle for entry in scene.ordered_layers(visible_only=True)],
            [clipped, layer],
        )

        # Surface in use cannot be destroyed until its layers are destroyed.
        with self.assertRaises(SceneError) as caught:
            scene.destroy_surface(surface)
        self.assertEqual(caught.exception.code, "surface_in_use")
        scene.destroy_layer(clipped)
        scene.destroy_layer(layer)
        with self.assertRaises(SceneError) as caught:
            scene.destroy_layer(layer)
        self.assertEqual(caught.exception.code, "invalid_handle")
        scene.destroy_surface(surface)
        with self.assertRaises(SceneError) as caught:
            scene.get_surface(surface)
        self.assertEqual(caught.exception.code, "invalid_handle")

    def test_visibility_alpha_z_order_and_atomic_updates(self) -> None:
        scene = SceneModel(width=40, height=30)
        surface = scene.create_surface(10, 10, pixels(10, 10))
        first = scene.create_layer(
            surface, Rect(0, 0, 5, 5), Rect(0, 0, 5, 5), z_order=10, alpha=200
        )
        second = scene.create_layer(
            surface, Rect(0, 0, 5, 5), Rect(0, 0, 5, 5), z_order=5, alpha=50
        )
        self.assertEqual([layer.handle for layer in scene.ordered_layers()], [second, first])
        updated = scene.set_layer_visibility(first, False)
        self.assertFalse(updated.visible)
        self.assertEqual([layer.handle for layer in scene.ordered_layers(visible_only=True)], [second])
        scene.set_layer_alpha(second, 0)
        self.assertEqual(scene.get_layer(second).alpha, 0)
        scene.update_layer(first, z_order=1, visible=True, alpha=255)
        self.assertEqual([layer.handle for layer in scene.ordered_layers()], [first, second])
        with self.assertRaises(SceneError) as caught:
            scene.update_layer(first, z_order="bad")  # type: ignore[arg-type]
        self.assertEqual(caught.exception.code, "invalid_z_order")
        # Failed atomic batch leaves all earlier updates uncommitted and handles untouched.
        before_surfaces = scene.surfaces_snapshot()
        before_layers = scene.layers_snapshot()
        with self.assertRaises(SceneError) as caught:
            scene.apply_updates(
                [
                    ("update_layer", {"handle": first, "alpha": 7, "visible": False}),
                    ("create_surface", {"width": 2, "height": 2, "pixels": pixels(2, 2)}),
                    ("update_layer", {"handle": 999, "alpha": 9}),
                ]
            )
        self.assertEqual(caught.exception.code, "invalid_handle")
        self.assertEqual(scene.surfaces_snapshot(), before_surfaces)
        self.assertEqual(scene.layers_snapshot(), before_layers)
        self.assertEqual(scene.get_layer(first).alpha, 255)
        self.assertTrue(scene.get_layer(first).visible)

        result = scene.apply_updates(
            [
                ("update_layer", {"handle": first, "alpha": 33}),
                ("create_surface", {"width": 2, "height": 2, "pixels": pixels(2, 2)}),
                ("create_layer", {
                    "surface_handle": 2,
                    "crop": Rect(0, 0, 2, 2),
                    "destination": Rect(30, 25, 5, 5),
                    "z_order": 20,
                    "alpha": 77,
                }),
                ("destroy_layer", {"handle": second}),
            ]
        )
        self.assertEqual(result["applied"], 4)
        self.assertEqual(result["surface_count"], 2)
        self.assertEqual(result["layer_count"], 2)
        self.assertEqual(scene.get_layer(first).alpha, 33)
        self.assertEqual(scene.get_surface(2).width, 2)
        self.assertEqual([layer.handle for layer in scene.ordered_layers()], [first, 3])
        # Failed batch with in-use destroy does not commit a preceding creation.
        with self.assertRaises(SceneError) as caught:
            scene.apply_updates(
                [
                    ("create_surface", {"width": 1, "height": 1, "pixels": pixels(1, 1)}),
                    ("destroy_surface", {"handle": 2}),
                ]
            )
        self.assertEqual(caught.exception.code, "surface_in_use")
        self.assertEqual(len(scene.surfaces_snapshot()), 2)

    def test_snapshot_determinism_close_lifecycle_and_independence(self) -> None:
        scene = SceneModel()
        surface = scene.create_surface(3, 2, pixels(3, 2))
        layer = scene.create_layer(
            surface, Rect(0, 0, 2, 2), Rect(10, 10, 2, 2), z_order=1, alpha=100
        )
        snapshot = scene.snapshot()
        self.assertEqual(snapshot["schema"], SCENE_SCHEMA)
        self.assertEqual(snapshot["surfaces"][0]["handle"], surface)
        self.assertEqual(snapshot["layers"][0]["handle"], layer)
        self.assertEqual(snapshot["layers"][0]["crop"], [0, 0, 2, 2])
        self.assertEqual(snapshot["layers"][0]["destination"], [10, 10, 2, 2])
        self.assertNotIn("pixels", snapshot["surfaces"][0])
        self.assertEqual(snapshot, scene.snapshot())
        scene.close()
        self.assertTrue(scene.closed)
        scene.close()
        for call in (
            lambda: scene.create_surface(1, 1, pixels(1, 1)),
            lambda: scene.destroy_layer(layer),
            lambda: scene.ordered_layers(),
            lambda: scene.apply_updates([]),
            lambda: scene.snapshot(),
        ):
            with self.assertRaises(SceneError) as caught:
                call()
            self.assertEqual(caught.exception.code, "scene_closed")
        source = (ROOT / "tools/display_scene.py").read_text(encoding="utf-8")
        self.assertNotIn("import tkinter", source)
        self.assertNotIn("from tkinter", source)
        self.assertNotIn("dbus", source.lower())


if __name__ == "__main__":
    unittest.main()
