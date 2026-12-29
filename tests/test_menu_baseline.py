import unittest
from tools.menu_baseline import HEIGHT, ROW, xrgb


class PixelLayout(unittest.TestCase):
    def test_channels_flip_padding(self):
        pixels = bytearray(ROW * HEIGHT)
        pixels[:4] = bytes([11, 22, 33, 44])
        pixels[-4:] = bytes([55, 66, 77, 88])
        self.assertEqual(xrgb(bytes(pixels))[:4], bytes([33, 22, 11, 0]))
        stride = ROW + 16
        out = xrgb(bytes(pixels), bottom_up=True, stride=stride, filler=255)
        self.assertEqual(len(out), stride * HEIGHT)
        self.assertEqual(out[ROW-4:ROW], bytes([77, 66, 55, 255]))
        self.assertEqual(out[ROW:stride], bytes(16))
        self.assertEqual(out[-stride:][:4], bytes([33, 22, 11, 255]))

    def test_bounds(self):
        pixels = bytes(ROW * HEIGHT)
        for bad in (b"", pixels[:-1], pixels + b"x"):
            with self.assertRaises(ValueError):
                xrgb(bad)
        for stride in (ROW-4, ROW+1, 999999, True):
            with self.assertRaises(ValueError):
                xrgb(pixels, stride=stride)
        for filler in (-1, 256, False):
            with self.assertRaises(ValueError):
                xrgb(pixels, filler=filler)
