from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tools.gfx_frame import decode_frame, encode_rgba_frame
from tools.gfx_ppm import (
    PPM_SCHEMA,
    GfxPpmError,
    export_frame_ppm,
    export_verified_scene_preview,
    frame_to_ppm_bytes,
    parse_ppm,
    rgba_to_rgb,
    validate_ppm_against_frame,
)
from tools.gfx_scene import (
    BACKGROUND_RGBA,
    MARKER_RGBA,
    SCENE_HEIGHT,
    SCENE_WIDTH,
    background_pixel,
    render_scene,
)

ROOT = Path(__file__).resolve().parents[1]


class GfxPpmTests(unittest.TestCase):
    def test_verified_scene_preview_ppm_dimensions_rgb_and_pixels(self) -> None:
        with tempfile.TemporaryDirectory() as temp_root:
            output = Path(temp_root) / "preview.ppm"
            result = export_verified_scene_preview(
                output, frame_index=1, temp_root=temp_root
            )
            self.assertEqual(result["schema"], PPM_SCHEMA)
            self.assertEqual(result["status"], "exported")
            self.assertEqual(result["frame_index"], 1)
            self.assertEqual(result["timestamp_ms"], 100)
            self.assertEqual(result["width"], SCENE_WIDTH)
            self.assertEqual(result["height"], SCENE_HEIGHT)
            self.assertEqual(result["pixel_count"], 192)
            self.assertTrue(result["scene_verification_ok"])
            self.assertEqual(result["scene_frame_count"], 3)
            self.assertTrue(result["validation"]["ok"])
            self.assertTrue(result["validation"]["dimensions_ok"])
            self.assertTrue(result["validation"]["rgb_conversion_ok"])
            self.assertTrue(result["validation"]["pixel_content_ok"])
            self.assertEqual(result["validation"]["mismatch_count"], 0)
            self.assertEqual(result["validation"]["alpha_bytes_dropped"], 192)
            self.assertEqual(
                result["expected_sha256"],
                hashlib.sha256(render_scene(100)).hexdigest(),
            )
            data = output.read_bytes()
            self.assertTrue(data.startswith(b"P6\n16 12\n255\n"))
            self.assertEqual(len(data), len(b"P6\n16 12\n255\n") + 16 * 12 * 3)
            self.assertEqual(result["ppm_sha256"], hashlib.sha256(data).hexdigest())

            parsed = parse_ppm(data)
            self.assertEqual(parsed["width"], 16)
            self.assertEqual(parsed["height"], 12)
            self.assertEqual(parsed["maxval"], 255)
            self.assertEqual(parsed["payload_length"], 16 * 12 * 3)
            rgb = parsed["rgb"]
            reference = render_scene(100)
            # Independently reconstruct expected RGB bytes from reference RGBA.
            expected_rgb = bytearray()
            for offset in range(0, len(reference), 4):
                expected_rgb.extend(reference[offset : offset + 3])
            self.assertEqual(rgb, bytes(expected_rgb))
            self.assertEqual(rgb[((4 * 16) + 6) * 3 : ((4 * 16) + 6) * 3 + 3], bytes(MARKER_RGBA[:3]))
            self.assertEqual(rgb[(0 * 16 + 8) * 3 : (0 * 16 + 8) * 3 + 3], bytes(BACKGROUND_RGBA[:3]))
            self.assertEqual(
                background_pixel(reference, 6, 4), MARKER_RGBA
            )
            self.assertEqual(len(list(Path(temp_root).glob("entrynav-gfx-preview-*"))), 0)
            self.assertNotIn("entrynav-gfx-preview-", json.dumps(result, sort_keys=True))

    def test_explicit_path_no_overwrite_for_direct_and_scene_export(self) -> None:
        pixels = bytes([1, 2, 3, 4, 5, 6, 7, 8])
        frame = decode_frame(encode_rgba_frame(2, 1, pixels))
        with tempfile.TemporaryDirectory() as folder:
            output = Path(folder) / "existing.ppm"
            sentinel = b"do-not-overwrite"
            output.write_bytes(sentinel)
            with self.assertRaises(GfxPpmError) as caught:
                export_frame_ppm(frame, output)
            self.assertEqual(caught.exception.code, "output_exists")
            self.assertEqual(output.read_bytes(), sentinel)
            with self.assertRaises(GfxPpmError) as caught:
                export_verified_scene_preview(
                    output, frame_index=0, temp_root=folder
                )
            self.assertEqual(caught.exception.code, "output_exists")
            self.assertEqual(output.read_bytes(), sentinel)

            with self.assertRaises(GfxPpmError) as caught:
                export_frame_ppm(frame, Path(folder) / "missing" / "out.ppm")
            self.assertEqual(caught.exception.code, "output_parent_missing")
            with self.assertRaises(GfxPpmError) as caught:
                export_frame_ppm(frame, "")
            self.assertEqual(caught.exception.code, "invalid_output_path")
            with self.assertRaises(GfxPpmError) as caught:
                export_verified_scene_preview(
                    Path(folder) / "out.ppm", frame_index=3, temp_root=folder
                )
            self.assertEqual(caught.exception.code, "invalid_frame_index")
            self.assertFalse((Path(folder) / "out.ppm").exists())

    def test_rgba_to_ppm_drops_alpha_and_independent_validator_catches_changes(self) -> None:
        pixels = bytes(
            [
                10, 20, 30, 7,
                200, 100, 50, 0,
                1, 2, 3, 255,
                254, 253, 252, 128,
            ]
        )
        frame = decode_frame(encode_rgba_frame(2, 2, pixels))
        ppm = frame_to_ppm_bytes(frame)
        validation = validate_ppm_against_frame(ppm, frame)
        self.assertTrue(validation["ok"])
        self.assertEqual(validation["verified_rgb_bytes"], 12)
        self.assertEqual(validation["alpha_bytes_dropped"], 4)
        parsed = parse_ppm(ppm)
        self.assertEqual(
            parsed["rgb"], bytes([10, 20, 30, 200, 100, 50, 1, 2, 3, 254, 253, 252])
        )
        # Alpha changes do not affect RGB output.
        changed_alpha = bytearray(pixels)
        changed_alpha[3] = 99
        alpha_frame = decode_frame(encode_rgba_frame(2, 2, bytes(changed_alpha)))
        self.assertEqual(frame_to_ppm_bytes(alpha_frame), ppm)

        mutated = bytearray(ppm)
        mutated[-2] ^= 0x40
        result = validate_ppm_against_frame(bytes(mutated), frame)
        self.assertFalse(result["ok"])
        self.assertEqual(result["mismatch_count"], 1)
        self.assertEqual(result["first_mismatch"]["x"], 1)
        self.assertEqual(result["first_mismatch"]["y"], 1)

    def test_ppm_parser_and_conversion_reject_malformed_inputs(self) -> None:
        valid = b"P6\n2 1\n255\n" + bytes(6)
        self.assertEqual(parse_ppm(valid)["payload_length"], 6)
        bad_cases = [
            (b"", "truncated_header"),
            (b"P3\n2 1\n255\n" + bytes(6), "invalid_magic"),
            (b"P6\n2 1\n", "truncated_header"),
            (b"P6\n2 x\n255\n" + bytes(6), "invalid_header"),
            (b"P6\n02 1\n255\n" + bytes(6), "invalid_header"),
            (b"P6\n2 1\n65535\n" + bytes(6), "invalid_maxval"),
            (b"P6\n0 1\n255\n", "invalid_dimensions"),
            (b"P6\n2 1\n255\n" + bytes(5), "truncated_payload"),
            (b"P6\n2 1\n255\n" + bytes(7), "trailing_bytes"),
        ]
        for data, code in bad_cases:
            with self.subTest(code=code, data=data):
                with self.assertRaises(GfxPpmError) as caught:
                    parse_ppm(data)
                self.assertEqual(caught.exception.code, code)
        with self.assertRaises(GfxPpmError):
            rgba_to_rgb(bytes(3), 1, 1)
        with self.assertRaises(GfxPpmError):
            rgba_to_rgb(bytes(4), 0, 1)
        with self.assertRaises(GfxPpmError):
            frame_to_ppm_bytes("not a frame")  # type: ignore[arg-type]

    def test_cli_regenerates_preview_and_refuses_overwrite(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            output = Path(folder) / "cli-preview.ppm"
            command = [
                sys.executable,
                "-m",
                "tools.gfx_ppm",
                str(output),
                "--frame-index",
                "2",
            ]
            first = subprocess.run(
                command, cwd=ROOT, capture_output=True, text=True, timeout=30
            )
            self.assertEqual(first.returncode, 0, first.stderr)
            summary = json.loads(first.stdout)
            self.assertEqual(summary["status"], "exported")
            self.assertEqual(summary["frame_index"], 2)
            self.assertTrue(output.is_file())
            original = output.read_bytes()
            second = subprocess.run(
                command, cwd=ROOT, capture_output=True, text=True, timeout=30
            )
            self.assertEqual(second.returncode, 1)
            error = json.loads(second.stderr)
            self.assertEqual(error["error_code"], "output_exists")
            self.assertEqual(output.read_bytes(), original)


if __name__ == "__main__":
    unittest.main()
