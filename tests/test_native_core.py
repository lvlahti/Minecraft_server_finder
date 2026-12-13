import random
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from PIL import Image
from finder import native_core
from finder.operator_map import OperatorMap
from finder.map_store import terrain_image


@unittest.skipIf(native_core.core is None, "Build native core first")
class NativeMapTest(unittest.TestCase):
    def test_pixels(self):
        for size in [(1, 1), (192, 192), (384, 256)]:
            data = b"\x24\x2b\x31" + random.Random(42).randbytes((size[0]*size[1]-1)*3)
            expected = terrain_image(Image.frombytes("RGB", size, data))
            result = native_core.surface(data, size)
            self.assertEqual(result.tobytes(), expected.tobytes())
        self.assertIsNone(native_core.surface(b"abc", (192, 192)))
        self.assertFalse(native_core.core.surface_rgba(None, 3, None, 4))

    def test_visible(self):
        panel = object.__new__(OperatorMap)
        for w,h in [(1280,720),(1920,1080),(3840,2160),(1365,767)]:
            panel.canvas = SimpleNamespace(winfo_width=lambda: w, winfo_height=lambda: h)
            for panel.center in [(0,0),(-191.25,76.5),(29999984,-29999984),(-178.5,-23.5)]:
                for panel.scale in (.03125,.25,1,2,16):
                    for margin in (0,1):
                        with patch.object(native_core, "core", None):
                            expected = panel.visible_tiles(margin=margin)
                        actual = native_core.visible(panel.center,panel.scale,w,h,None,margin)
                        self.assertEqual(actual, expected)
