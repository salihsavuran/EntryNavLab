import unittest
from tools.surface_verify import FRAME, split_capture


class SurfaceCapture(unittest.TestCase):
    def test_exact_five_frames_in_sequence(self):
        frames = [bytes([index]) * FRAME for index in range(5)]
        self.assertEqual(split_capture(b"".join(frames)), frames)

    def test_reject_incomplete_or_excess(self):
        for size in (0, 5 * FRAME - 1, 5 * FRAME + 1):
            with self.assertRaises(ValueError):
                split_capture(bytes(size))
