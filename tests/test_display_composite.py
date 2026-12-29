from __future__ import annotations

import hashlib
import tempfile
import unittest
from pathlib import Path

from tools.display_arm import (
    build_display_probe,
    run_built_display_probe,
    validate_display_stdout,
)
from tools.display_composite import (
    COMPOSITE_SCHEMA,
    HOST_SIDE_OPERATIONS,
    composite_scene,
    composite_summary,
    make_solid_surface,
)
from tools.display_reference import expected_display_frame
from tools.display_scene import Rect, SceneError, SceneModel
from tools.display_stream import decode_display_stream


def independent_composite(
    width: int,
    height: int,
    background: tuple[int, int, int, int],
    surfaces: dict[int, tuple[int, int, bytes]],
    layers: list[dict],
) -> bytes:
    """Straightforward independent CPU reference for test comparison."""
    canvas = [list(background) for _ in range(width * height)]
    ordered = sorted(
        [layer for layer in layers if layer["visible"] and layer["alpha"] > 0],
        key=lambda layer: (layer["z"], layer["handle"]),
    )
    for layer in ordered:
        sw, sh, pixels = surfaces[layer["surface"]]
        cx, cy, cw, ch = layer["crop"]
        dx, dy, dw, dh = layer["dest"]
        for py in range(max(dy, 0), min(dy + dh, height)):
            sy = cy + ((py - dy) * ch) // dh
            for px in range(max(dx, 0), min(dx + dw, width)):
                sx = cx + ((px - dx) * cw) // dw
                so = (sy * sw + sx) * 4
                sr, sg, sb, sa = pixels[so : so + 4]
                if sa == 0:
                    continue
                eff = (sa * layer["alpha"] + 127) // 255
                if eff == 0:
                    continue
                inv = 255 - eff
                dst = canvas[py * width + px]
                nr = (sr * eff + dst[0] * inv + 127) // 255
                ng = (sg * eff + dst[1] * inv + 127) // 255
                nb = (sb * eff + dst[2] * inv + 127) // 255
                na = (eff * 255 + dst[3] * inv + 127) // 255
                canvas[py * width + px] = [nr, ng, nb, na]
    flat = bytearray()
    for pixel in canvas:
        flat.extend(pixel)
    return bytes(flat)


def pixel_at(frame: bytes, width: int, x: int, y: int) -> list[int]:
    offset = (y * width + x) * 4
    return list(frame[offset : offset + 4])


class DisplayCompositeTests(unittest.TestCase):
    def test_overlap_clipping_alpha_hide_show_crop_and_zero_alpha(self) -> None:
        scene = SceneModel(width=20, height=12)
        background = (10, 20, 30, 255)
        red = make_solid_surface(scene, 8, 8, (200, 40, 20, 255))
        green = make_solid_surface(scene, 4, 4, (20, 180, 60, 255))
        blue = make_solid_surface(scene, 8, 8, (40, 60, 220, 255))
        yellow = make_solid_surface(scene, 4, 4, (250, 220, 30, 255))
        white = make_solid_surface(scene, 4, 4, (255, 255, 255, 255))
        layer_a = scene.create_layer(
            red, Rect(0, 0, 4, 4), Rect(-2, -2, 8, 8), z_order=0
        )
        layer_b = scene.create_layer(
            green, Rect(1, 1, 2, 2), Rect(2, 2, 8, 8), z_order=1, alpha=128
        )
        layer_c = scene.create_layer(
            blue, Rect(0, 0, 8, 8), Rect(6, 4, 10, 6), z_order=5, visible=False
        )
        layer_d = scene.create_layer(
            yellow, Rect(0, 0, 2, 2), Rect(15, 8, 10, 10), z_order=2, alpha=64
        )
        scene.create_layer(
            white, Rect(0, 0, 4, 4), Rect(0, 0, 20, 12), z_order=9, alpha=0
        )
        layers = [
            {"handle": layer_a, "surface": red, "crop": (0, 0, 4, 4), "dest": (-7, -7, 4, 4), "z": 0, "visible": True, "alpha": 255}
        ]
        # Build explicit descriptor list matching scene for independent reference.
        descriptors = [
            {"handle": layer_a, "surface": red, "crop": (0, 0, 4, 4), "dest": (-2, -2, 8, 8), "z": 0, "visible": True, "alpha": 255},
            {"handle": layer_b, "surface": green, "crop": (1, 1, 2, 2), "dest": (2, 2, 8, 8), "z": 1, "visible": True, "alpha": 128},
            {"handle": layer_c, "surface": blue, "crop": (0, 0, 8, 8), "dest": (6, 4, 10, 6), "z": 5, "visible": False, "alpha": 255},
            {"handle": layer_d, "surface": yellow, "crop": (0, 0, 2, 2), "dest": (15, 8, 10, 10), "z": 2, "visible": True, "alpha": 64},
            {"handle": 5, "surface": white, "crop": (0, 0, 4, 4), "dest": (0, 0, 20, 12), "z": 9, "visible": True, "alpha": 0},
        ]
        surfaces = {
            red: (8, 8, bytes((200, 40, 20, 255)) * 64),
            green: (4, 4, bytes((20, 180, 60, 255)) * 16),
            blue: (8, 8, bytes((40, 60, 220, 255)) * 64),
            yellow: (4, 4, bytes((250, 220, 30, 255)) * 16),
            white: (4, 4, bytes((255, 255, 255, 255)) * 16),
        }
        actual = composite_scene(scene, background=background)
        expected = independent_composite(20, 12, background, surfaces, descriptors)
        self.assertEqual(actual, expected)
        self.assertEqual(pixel_at(actual, 20, 3, 3), [110, 110, 40, 255])
        self.assertEqual(pixel_at(actual, 20, 18, 10), [70, 70, 30, 255])
        self.assertEqual(pixel_at(actual, 20, 14, 8), [10, 20, 30, 255])
        # Hidden layer is absent; showing it changes only its region.
        hidden_before = actual
        scene.set_layer_visibility(layer_c, True)
        shown = composite_scene(scene, background=background)
        self.assertNotEqual(shown, hidden_before)
        self.assertEqual(pixel_at(shown, 20, 10, 6), [40, 60, 220, 255])
        self.assertEqual(pixel_at(shown, 20, 0, 0), pixel_at(hidden_before, 20, 0, 0))
        scene.set_layer_visibility(layer_c, False)
        self.assertEqual(composite_scene(scene, background=background), hidden_before)
        # Clipped destination touches only in-canvas region.
        self.assertEqual(pixel_at(actual, 20, 19, 11), [70, 70, 30, 255])

        # Nearest-neighbor crop/subrect mapping in a separate small scene.
        crop_scene = SceneModel(width=4, height=4)
        pixels = bytes(
            [
                c
                for y in range(4)
                for x in range(4)
                for c in ((x * 50, y * 60, (x + y) * 20, 255))
            ]
        )
        pattern = crop_scene.create_surface(4, 4, pixels)
        crop_scene.create_layer(
            pattern, Rect(1, 1, 2, 2), Rect(0, 0, 4, 4), z_order=0
        )
        cropped = composite_scene(crop_scene, background=(0, 0, 0, 0))
        for dst_y in range(4):
            for dst_x in range(4):
                src_x = 1 + (dst_x * 2) // 4
                src_y = 1 + (dst_y * 2) // 4
                self.assertEqual(
                    pixel_at(cropped, 4, dst_x, dst_y),
                    [src_x * 50, src_y * 60, (src_x + src_y) * 20, 255],
                )
        summary = composite_summary(scene, background=background)
        self.assertEqual(summary["schema"], COMPOSITE_SCHEMA)
        self.assertEqual(summary["visible_layer_handles"], [layer_a, layer_b, layer_d, 5])
        self.assertEqual(summary["hidden_layer_handles"], [layer_c])
        self.assertEqual(summary["host_side_operations"], list(HOST_SIDE_OPERATIONS))
        self.assertFalse(summary["tk_or_layermanager_used"])
        self.assertFalse(summary["original_hmi_used"])

    def test_invalid_background_and_closed_scene_rejected(self) -> None:
        scene = SceneModel(width=2, height=2)
        with self.assertRaises(SceneError) as caught:
            composite_scene(scene, background=(1, 2, 3))
        self.assertEqual(caught.exception.code, "invalid_background")
        with self.assertRaises(SceneError) as caught:
            composite_scene(scene, background=(1, 2, 3, 256))
        self.assertEqual(caught.exception.code, "invalid_background")
        scene.close()
        with self.assertRaises(SceneError) as caught:
            composite_scene(scene)
        self.assertEqual(caught.exception.code, "scene_closed")

    def test_actual_arm_rendered_base_with_overlay_composition(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            built = build_display_probe(base / "build")
            self.assertEqual(built.status, "built")
            run = run_built_display_probe(built)
            self.assertEqual(run["returncode"], 0)
            verification = validate_display_stdout(run["stdout"])
            self.assertTrue(verification["ok"])
            records = decode_display_stream(run["stdout"])
            arm_frame = records[0].pixels
            self.assertEqual(
                hashlib.sha256(arm_frame).hexdigest(),
                hashlib.sha256(expected_display_frame(0)).hexdigest(),
            )
        scene = SceneModel()
        base_surface = scene.create_surface(800, 480, arm_frame)
        base_layer = scene.create_layer(
            base_surface,
            Rect(0, 0, 800, 480),
            Rect(0, 0, 800, 480),
            z_order=0,
        )
        overlay_yellow_surface = make_solid_surface(scene, 100, 80, (255, 200, 0, 128))
        overlay_blue_surface = make_solid_surface(scene, 120, 70, (30, 120, 240, 200))
        hidden_surface = make_solid_surface(scene, 80, 60, (240, 240, 240, 255))
        overlay_yellow = scene.create_layer(
            overlay_yellow_surface,
            Rect(10, 5, 60, 40),
            Rect(-20, 400, 140, 100),
            z_order=10,
            alpha=255,
        )
        overlay_blue = scene.create_layer(
            overlay_blue_surface,
            Rect(0, 0, 120, 70),
            Rect(740, 20, 120, 80),
            z_order=11,
            alpha=180,
        )
        hidden = scene.create_layer(
            hidden_surface,
            Rect(0, 0, 80, 60),
            Rect(300, 200, 80, 60),
            z_order=20,
            visible=False,
        )
        actual = composite_scene(scene)
        surfaces = {
            base_surface: (800, 480, arm_frame),
            overlay_yellow_surface: (100, 80, bytes((255, 200, 0, 128)) * 8000),
            overlay_blue_surface: (120, 70, bytes((30, 120, 240, 200)) * 8400),
            hidden_surface: (80, 60, bytes((240, 240, 240, 255)) * 4800),
        }
        descriptors = [
            {"handle": base_layer, "surface": base_surface, "crop": (0, 0, 800, 480), "dest": (0, 0, 800, 480), "z": 0, "visible": True, "alpha": 255},
            {"handle": overlay_yellow, "surface": overlay_yellow_surface, "crop": (10, 5, 60, 40), "dest": (-20, 400, 140, 100), "z": 10, "visible": True, "alpha": 255},
            {"handle": overlay_blue, "surface": overlay_blue_surface, "crop": (0, 0, 120, 70), "dest": (740, 20, 120, 80), "z": 11, "visible": True, "alpha": 180},
            {"handle": hidden, "surface": hidden_surface, "crop": (0, 0, 80, 60), "dest": (300, 200, 80, 60), "z": 20, "visible": False, "alpha": 255},
        ]
        expected = independent_composite(800, 480, (0, 0, 0, 255), surfaces, descriptors)
        self.assertEqual(actual, expected)
        # Untouched ARM corners survive; clipped overlay only modifies its intersection.
        self.assertEqual(pixel_at(actual, 800, 0, 0), [255, 0, 0, 255])
        self.assertEqual(pixel_at(actual, 800, 799, 0), [0, 255, 0, 255])
        self.assertEqual(pixel_at(actual, 800, 799, 479), [255, 255, 0, 255])
        self.assertEqual(
            pixel_at(actual, 800, 200, 300),
            pixel_at(arm_frame, 800, 200, 300),
        )
        # Hidden layer has no effect until shown, then changes only its region.
        self.assertEqual(pixel_at(actual, 800, 320, 220), pixel_at(arm_frame, 800, 320, 220))
        scene.set_layer_visibility(hidden, True)
        shown = composite_scene(scene)
        self.assertNotEqual(shown, actual)
        self.assertEqual(pixel_at(shown, 800, 320, 220), [240, 240, 240, 255])
        self.assertEqual(pixel_at(shown, 800, 0, 0), [255, 0, 0, 255])
        scene.set_layer_visibility(hidden, False)
        self.assertEqual(composite_scene(scene), actual)
        self.assertEqual(composite_scene(scene), actual)
        summary = composite_summary(scene)
        self.assertEqual(summary["width"], 800)
        self.assertEqual(summary["height"], 480)
        self.assertEqual(summary["pixel_count"], 384000)
        self.assertEqual(summary["arm_role"], "base frame rendering only; overlay composition is host CPU")


if __name__ == "__main__":
    unittest.main()
