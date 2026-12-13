import tempfile
import unittest
from pathlib import Path

from PIL import Image

from finder.map_controls import area_corners
from finder.map_store import BACKGROUND, MapStore, Tile, terrain_image, terrain_order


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

    def test_new_snow_covers_stale_high_resolution_grass(self):
        old = ((0, 0, 1), Tile(Image.new("RGB", (1, 1), "green"), "old", updated=1))
        fresh = ((0, 0, 4), Tile(Image.new("RGB", (1, 1), "white"), "new", updated=2))
        self.assertIs(max([fresh, old], key=terrain_order), fresh)
        self.assertIs(max([((0, 0, 4), old[1]), old], key=terrain_order), old)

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

    def test_colored_markers_are_editable_and_scoped_to_a_world(self):
        with tempfile.TemporaryDirectory() as folder:
            store = MapStore(Path(folder) / "map.sqlite3")
            scope = ("server", "world")
            pin = {"id":"one", "name":"Mines", "color":"#6b3ccc", "x":-1, "z":24, "y":None}
            self.assertEqual(store.markers(scope, pin)[0]["name"], "Mines")
            self.assertFalse(store.markers(("server", "other")))
            self.assertEqual(store.markers(scope, pin | {"color":"#40aa33"})[0]["color"], "#40aa33")
            self.assertFalse(store.markers(scope, remove="one"))
