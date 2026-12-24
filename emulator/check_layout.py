"""Run with the system Python used for the desktop panel."""
import unittest
from id4 import MENU, SIZE, render
from panel import State


class Layout(unittest.TestCase):
    def test_frames(self):
        for slot in range(7):
            for page in (0, 1):
                state = State(slot, page, 1, 1, 5, 1, 30, 1800, 27)
                frame = render(state, clock="17:56")
                self.assertEqual(frame.size, (800,480))
                y = 150 if page and slot == 6 else 96 if page else 96+slot*48
                red, green, blue = frame.getpixel((670,y))
                self.assertGreater(red, green+80)
                self.assertGreater(red, blue+80)

    def test_mod(self):
        state = State(0,0,0,0,5,1,0,800,0)
        self.assertEqual(render(state, labels=["Fahrdaten", *MENU[1:]],
                                guides=True).getpixel((256,10)), (68,251,211))
        with self.assertRaises(ValueError):
            render(state, labels=["W"*50, *MENU[1:]])
        self.assertEqual(render(state._replace(ignition=0)).size, SIZE)


if __name__ == "__main__":
    unittest.main()
