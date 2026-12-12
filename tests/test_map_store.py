import tempfile
import unittest
from pathlib import Path

from PIL import Image

from finder.map_controls import area_corners
from finder.map_store import BACKGROUND, MapStore, Tile, terrain_image


class MapStoreTest(unittest.TestCase):
    def test_tiles_are_reusable_after_reopen_and_scoped_to_a_world(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "map.sqlite3"
            key = (-192, 0, 1)
            image = Image.new("RGB", (2, 1), BACKGROUND)
            image.putpixel((1, 0), (50, 80, 22))
            MapStore(path).write(("server", "world"), key, Tile(terrain_image(image), "a1b2"))
            restored, overlay = MapStore(path).read(("server", "world"), [key], True)
            self.assertEqual(restored[key].revision, "a1b2")
            self.assertEqual(restored[key].image.getpixel((0, 0))[3], 0)
            self.assertEqual(restored[key].image.getpixel((1, 0)), (50, 80, 22, 255))
            self.assertIsNone(overlay)
            self.assertFalse(MapStore(path).read(("server", "another-world"), [key])[0])

    def test_import_retains_image_and_world_alignment(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            path = root / "map.sqlite3"
            image = Image.new("RGBA", (3, 2), (29, 173, 50, 120))
            image.save(root / "export.png")
            MapStore(path).import_overlay(("server", "world"), root / "export.png", -129, 17, 0.5)
            _, overlay = MapStore(path).read(("server", "world"), (), True)
            self.assertEqual((overlay.x, overlay.z, overlay.step), (-129, 17, 0.5))
            self.assertEqual(overlay.image.getpixel((0, 0)), (29, 173, 50, 120))

    def test_rectangle_coordinates_are_inclusive_regardless_of_drag_direction(self):
        corners, width, length = area_corners((8, 10), (-2, 3))
        self.assertEqual(corners, ((-2, 3), (8, 3), (8, 10), (-2, 10)))
        self.assertEqual((width, length), (11, 8))
        self.assertEqual(area_corners((0, 0), (0, 0))[1:], (1, 1))

    def test_xaero_link_reloads_changed_exports_and_preserves_last_valid_image(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            database, source = root / "map.sqlite3", root / "export.png"
            scope = ("server", "world")
            Image.new("RGBA", (2, 2), "red").save(source)
            MapStore(database).import_overlay(scope, source, -32, 10, 1.0, linked=True)
            reopened = MapStore(database)
            self.assertIsNone(reopened.poll_xaero(scope))
            cached = reopened.read(scope, (), True)[1]
            self.assertTrue(cached.linked)
            self.assertEqual(cached.image.getpixel((0, 0)), (255, 0, 0, 255))
            source.write_bytes(b"incomplete export")
            with self.assertRaises(OSError):
                reopened.poll_xaero(scope)
            self.assertEqual(reopened.read(scope, (), True)[1].image.getpixel((0, 0)), (255, 0, 0, 255))
            Image.new("RGBA", (3, 4), "blue").save(source)
            updated = reopened.poll_xaero(scope)
            self.assertEqual((updated.x, updated.z, updated.step), (-32, 10, 1.0))
            self.assertEqual(updated.image.getpixel((0, 0)), (0, 0, 255, 255))
            self.assertIsNone(reopened.poll_xaero(scope))

    def test_colored_markers_are_editable_and_scoped_to_a_world(self):
        with tempfile.TemporaryDirectory() as folder:
            store = MapStore(Path(folder) / "map.sqlite3")
            scope = ("server", "world")
            pin = {"id":"one", "name":"Mines", "color":"#6b3ccc", "x":-1, "z":24, "y":None}
            self.assertEqual(store.markers(scope, pin)[0]["name"], "Mines")
            self.assertFalse(store.markers(("server", "other")))
            self.assertEqual(store.markers(scope, pin | {"color":"#40aa33"})[0]["color"], "#40aa33")
            self.assertFalse(store.markers(scope, remove="one"))
