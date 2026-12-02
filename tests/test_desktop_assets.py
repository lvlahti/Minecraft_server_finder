from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock
from zipfile import ZipFile

from PIL import Image

from finder.clipboard import clipboard_key
from finder.item_icons import ItemIcons


class DesktopAssetsTest(unittest.TestCase):
    def test_persian_copy_and_paste_use_tk_virtual_events(self):
        entry = Mock()
        entry.winfo_class.return_value = "TEntry"
        event = SimpleNamespace(widget=entry, state=4, keycode=67, keysym="Arabic_zain", char="ز")
        self.assertEqual(clipboard_key(event), "break")
        entry.event_generate.assert_called_once_with("<<Copy>>")
        entry.event_generate.reset_mock()
        event.keycode, event.keysym, event.char = 0, "Arabic_ra", "ر"
        self.assertEqual(clipboard_key(event), "break")
        entry.event_generate.assert_called_once_with("<<Paste>>")
        event.state = 5
        self.assertIsNone(clipboard_key(event))

    def test_loads_local_export_and_client_item_texture(self):
        with TemporaryDirectory() as directory:
            game = Path(directory)
            export = game / "icon-exports-x64"
            export.mkdir()
            Image.new("RGBA", (64, 64), "#b77244").save(export / "minecraft__stone__0.png")
            png = BytesIO()
            Image.new("RGBA", (16, 16), "#663030").save(png, format="PNG")
            client = game / "versions" / "fabric-loader-0.20.1-26.3" / "fabric-loader-0.20.1-26.3.jar"
            client.parent.mkdir(parents=True)
            with ZipFile(client, "w") as jar:
                jar.writestr("assets/minecraft/textures/item/apple.png", png.getvalue())
                jar.writestr("assets/minecraft/textures/block/dirt.png", png.getvalue())
            icons = ItemIcons(game, "26.3-R0.1-SNAPSHOT")
            rendered = icons.load(("minecraft:stone", "minecraft:apple", "minecraft:dirt", "minecraft:../secret", "minecraft:missing"))
            self.assertEqual(rendered["minecraft:stone"].getpixel((0, 0)), (183, 114, 68, 255))
            self.assertEqual(rendered["minecraft:apple"].size, (32, 32))
            self.assertEqual(rendered["minecraft:apple"].getpixel((0, 0)), (102, 48, 48, 255))
            self.assertEqual(rendered["minecraft:dirt"].getpixel((0, 0)), (102, 48, 48, 255))
            self.assertIsNone(rendered["minecraft:../secret"])
            self.assertIsNone(rendered["minecraft:missing"])
