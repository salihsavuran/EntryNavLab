from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from tools.gfx_frame import encode_rgba_frame
from tools.gfx_scene import (
    BACKGROUND_RGBA,
    MARKER_RGBA,
    SCENE_HEIGHT,
    SCENE_PAYLOAD,
    SCENE_RECTS,
    SCENE_STRIDE,
    SCENE_TIMESTAMPS_MS,
    SCENE_WIDTH,
    SceneError,
    background_pixel,
    clip_rectangle,
    draw_rectangle,
    marker_position_for_timestamp,
    render_scene,
    run_scene_experiment,
    verify_scene_frames,
)


class GfxSceneTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        cls.result = run_scene_experiment(
            work_directory=Path(cls._tmp.name) / "scene"
        )

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()

    def test_three_qemu_frames_match_independent_positions_and_background(self) -> None:
        result = self.result
        self.assertEqual(result["schema"], "entrynav-gfx-scene/v1")
        self.assertEqual(result["status"], "passed")
        self.assertIsNone(result["error_code"])
        verification = result["verification"]
        self.assertTrue(verification["ok"])
        self.assertEqual(verification["expected_frame_count"], 3)
        self.assertEqual(verification["actual_frame_count"], 3)
        self.assertEqual(verification["dimensions"], {"width": 16, "height": 12})
        self.assertEqual(verification["stride"], 64)
        self.assertEqual(
            [frame["timestamp_ms"] for frame in verification["frames"]],
            list(SCENE_TIMESTAMPS_MS),
        )
        self.assertEqual(
            [frame["marker_position"] for frame in verification["frames"]],
            [[2, 4], [6, 4], [10, 4]],
        )
        for index, frame in enumerate(verification["frames"]):
            self.assertTrue(frame["ok"])
            self.assertEqual(frame["frame"]["frame_index"], index)
            self.assertEqual(frame["frame"]["width"], SCENE_WIDTH)
            self.assertEqual(frame["frame"]["height"], SCENE_HEIGHT)
            self.assertEqual(frame["frame"]["origin_x"], 0)
            self.assertEqual(frame["frame"]["origin_y"], 0)
            self.assertEqual(frame["frame"]["stride"], SCENE_STRIDE)
            self.assertEqual(frame["frame"]["pixel_count"], 192)
            self.assertEqual(frame["marker_pixel"], list(MARKER_RGBA))
            self.assertTrue(frame["untouched_background_ok"])
            self.assertTrue(
                all(
                    check["matches_background"]
                    and check["actual"] == list(BACKGROUND_RGBA)
                    for check in frame["background_checks"]
                )
            )
            self.assertEqual(frame["verification"]["mismatch_count"], 0)
            self.assertEqual(frame["verification"]["verified_pixel_count"], 192)
            expected = render_scene(frame["timestamp_ms"])
            self.assertEqual(
                frame["expected_sha256"], hashlib.sha256(expected).hexdigest()
            )
            self.assertEqual(frame["frame_sha256"], frame["expected_sha256"])
        self.assertEqual(result["run"]["returncode"], 0)
        self.assertFalse(result["run"]["timed_out"])
        self.assertEqual(
            result["run"]["stdout_length"], 3 * (36 + SCENE_PAYLOAD)
        )
        self.assertNotIn(
            self._tmp.name, json.dumps(result, sort_keys=True)
        )

    def test_clipping_offscreen_and_zero_area_shapes(self) -> None:
        self.assertEqual(clip_rectangle(-3, -2, 7, 5), (0, 0, 4, 3))
        self.assertEqual(clip_rectangle(12, 9, 8, 6), (12, 9, 16, 12))
        self.assertIsNone(clip_rectangle(5, 5, 0, 4))
        self.assertIsNone(clip_rectangle(6, 6, 3, 0))
        self.assertIsNone(clip_rectangle(6, 6, -1, 4))
        self.assertIsNone(clip_rectangle(6, 6, 3, -2))
        self.assertIsNone(clip_rectangle(20, 20, 4, 4))
        self.assertIsNone(clip_rectangle(-5, 0, 5, 4))
        self.assertIsNone(clip_rectangle(0, -5, 4, 5))
        self.assertEqual(clip_rectangle(-2, 9, 3, 5), (0, 9, 1, 12))

        background = bytes(BACKGROUND_RGBA)
        ignored = [
            shape
            for shape in SCENE_RECTS
            if shape[0] in {"zero_width", "zero_height", "fully_offscreen"}
        ]
        self.assertEqual(len(ignored), 3)
        for _name, x, y, width, height, rgba in ignored:
            framebuffer = bytearray(background * (SCENE_WIDTH * SCENE_HEIGHT))
            changed = draw_rectangle(
                framebuffer,
                SCENE_WIDTH,
                SCENE_HEIGHT,
                x,
                y,
                width,
                height,
                rgba,
            )
            self.assertEqual(changed, 0)
            self.assertEqual(framebuffer, bytearray(background * 192))

        # A clipped upper-left rectangle changes only its in-bounds intersection.
        partial = bytearray(background * (SCENE_WIDTH * SCENE_HEIGHT))
        changed = draw_rectangle(
            partial, SCENE_WIDTH, SCENE_HEIGHT, -3, -2, 7, 5, (180, 80, 40, 255)
        )
        self.assertEqual(changed, 4 * 3)
        self.assertEqual(background_pixel(bytes(partial), 0, 0), (180, 80, 40, 255))
        self.assertEqual(background_pixel(bytes(partial), 3, 2), (180, 80, 40, 255))
        self.assertEqual(background_pixel(bytes(partial), 4, 2), BACKGROUND_RGBA)
        self.assertEqual(background_pixel(bytes(partial), 3, 3), BACKGROUND_RGBA)
        self.assertEqual(background_pixel(bytes(partial), 0, 11), BACKGROUND_RGBA)

        with self.assertRaises(SceneError):
            clip_rectangle(True, 0, 1, 1)  # type: ignore[arg-type]
        with self.assertRaises(SceneError):
            draw_rectangle(partial, 16, 12, 0, 0, 1, 1, (1, 2, 3, 256))
        with self.assertRaises(SceneError):
            marker_position_for_timestamp(-1)

    def test_marker_moves_and_previous_position_becomes_background(self) -> None:
        frame0 = render_scene(0)
        frame1 = render_scene(100)
        frame2 = render_scene(200)
        self.assertEqual(len(frame0), SCENE_PAYLOAD)
        for frame, position in (
            (frame0, (2, 4)),
            (frame1, (6, 4)),
            (frame2, (10, 4)),
        ):
            for dx in (0, 1):
                for dy in (0, 1):
                    self.assertEqual(
                        background_pixel(frame, position[0] + dx, position[1] + dy),
                        MARKER_RGBA,
                    )
        # The previous 2x2 marker location is restored to background.
        for dx in (0, 1):
            for dy in (0, 1):
                self.assertEqual(
                    background_pixel(frame1, 2 + dx, 4 + dy), BACKGROUND_RGBA
                )
                self.assertEqual(
                    background_pixel(frame2, 6 + dx, 4 + dy), BACKGROUND_RGBA
                )
        for x, y in ((8, 0), (15, 3), (0, 11), (8, 6)):
            self.assertEqual(background_pixel(frame2, x, y), BACKGROUND_RGBA)

    def test_scene_verification_rejects_missing_extra_and_corrupted_frames(self) -> None:
        encoded = [
            encode_rgba_frame(
                SCENE_WIDTH,
                SCENE_HEIGHT,
                render_scene(timestamp_ms),
                frame_index=index,
            )
            for index, timestamp_ms in enumerate(SCENE_TIMESTAMPS_MS)
        ]
        from tools.gfx_frame import decode_stream

        frames = list(decode_stream(b"".join(encoded)))
        self.assertTrue(verify_scene_frames(frames)["ok"])
        missing = verify_scene_frames(frames[:2])
        self.assertFalse(missing["ok"])
        self.assertFalse(missing["frames"][2]["ok"])
        extra = verify_scene_frames(frames + [frames[0]])
        self.assertFalse(extra["ok"])
        corrupted_bytes = bytearray(encoded[1])
        corrupted_bytes[-1] ^= 0xFF
        corrupted_frames = list(
            decode_stream(encoded[0] + bytes(corrupted_bytes) + encoded[2])
        )
        corrupted = verify_scene_frames(corrupted_frames)
        self.assertFalse(corrupted["ok"])
        self.assertEqual(corrupted["frames"][1]["error_code"], "scene_mismatch")
        self.assertFalse(corrupted["frames"][1]["verification"]["ok"])


if __name__ == "__main__":
    unittest.main()
