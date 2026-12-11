from concurrent.futures import ThreadPoolExecutor
import gc
from pathlib import Path
import sys
import tkinter as tk
from tkinter import font, ttk
import unittest
from unittest.mock import patch

from finder.item_icons import ItemIcons
from finder.mc_assets import (
    discover_minecraft_archives,
    load_button_sprite,
    load_dirt_tile,
    load_slot_silhouette,
    load_xp_bar_sprites,
)
from finder.minecraft import default_game_directory
from finder.operator_bridge import BridgeConnection, InventorySlot, InventorySnapshot, OperatorPlayer
from finder.operator_inventory import CELL, TRASH_BOUNDS, InventoryWindow
from finder.theme import (
    INV_BG,
    INV_SLOT_BG,
    apply_minecraft_theme,
    load_minecraft_font,
    make_checkbox_image,
    make_dirt_tile,
    make_stone_button_image,
    make_tab_image,
    make_xp_bar_image,
    make_xp_trough_image,
    refresh_mc_button,
    sanitize_minecraft_text,
)


class MinecraftThemeTests(unittest.TestCase):
    def run(self, result=None):
        outcome = super().run(result)
        gc.collect()
        return outcome

    def test_bundled_minecraft_font_and_sprites_build_cleanly(self):
        family = load_minecraft_font()
        self.assertIn(family, ("Minecraft", "Monocraft", "Consolas", "Courier New"))
        self.assertEqual(sanitize_minecraft_text("Filters…"), "Filters...")
        self.assertEqual(make_dirt_tile(scale=4).size, (64, 64))
        self.assertEqual(load_dirt_tile(scale=4).size, (64, 64))
        for state in ("normal", "active", "pressed", "disabled"):
            self.assertEqual(make_stone_button_image(state).size, (160, 34))
            self.assertGreaterEqual(load_button_sprite(state).width, 72)
        for state in ("normal", "active", "selected"):
            self.assertEqual(make_tab_image(state).size, (96, 28))
        bg, fg = load_xp_bar_sprites()
        self.assertEqual(bg.size, fg.size)
        self.assertEqual(make_xp_trough_image().size, (182, 14))
        self.assertEqual(make_xp_bar_image().size, (182, 14))
        self.assertEqual(make_checkbox_image(True).size, (16, 16))
        self.assertEqual(make_checkbox_image(False, active=True).size, (16, 16))

    def test_real_minecraft_archives_resolve_items_and_3d_blocks_when_installed(self):
        archives = discover_minecraft_archives()
        if not archives:
            self.skipTest("No local Minecraft installation found")
        icons = ItemIcons(default_game_directory(), "26.3-R0.1-SNAPSHOT")
        items = (
            "minecraft:diamond_sword",
            "minecraft:diamond_pickaxe",
            "minecraft:golden_apple",
            "minecraft:torch",
            "minecraft:grass_block",
            "minecraft:cobblestone",
            "minecraft:oak_log",
            "minecraft:crafting_table",
            "minecraft:furnace",
            "minecraft:tnt",
            "minecraft:chest",
            "minecraft:oak_stairs",
            "minecraft:ender_pearl",
            "minecraft:diamond_helmet",
            "minecraft:shield",
            "minecraft:player_head",
        )
        loaded = icons.load(items)
        for item in items:
            self.assertIsNotNone(loaded[item], f"Expected real icon for {item}")
            self.assertLessEqual(max(loaded[item].size), 32)
        self.assertIsNotNone(load_slot_silhouette("helmet"))

    def test_apply_minecraft_theme_is_idempotent_and_renders_shadowed_buttons(self):
        try:
            root = tk.Tk()
        except tk.TclError as error:
            self.skipTest(str(error))
        self.addCleanup(root.destroy)
        root.withdraw()
        family = apply_minecraft_theme(root, compact=False)
        self.assertEqual(ttk.Style(root).theme_use(), "minecraft")
        self.assertEqual(font.nametofont("TkDefaultFont", root=root).actual()["family"], family)
        if sys.platform == "win32":
            self.assertEqual(family, "Minecraft")
        button = ttk.Button(root, text="Automatic Update…")
        button.pack()
        refresh_mc_button(button)
        self.assertEqual(button.cget("text"), "Automatic Update…")
        self.assertTrue(bool(getattr(button, "_mc_btn_images", None)))
        self.assertEqual(str(button.cget("compound")), "image")
        family_compact = apply_minecraft_theme(root, compact=True)
        self.assertEqual(family_compact, family)
        self.assertEqual(ttk.Style(root).theme_use(), "minecraft")
        with patch("finder.theme.refresh_mc_button") as render:
            button.event_generate("<Map>")
            render.assert_called_once_with(button)

    def test_inventory_window_renders_minecraft_gui_and_hit_testing(self):
        try:
            root = tk.Tk()
        except tk.TclError as error:
            self.skipTest(str(error))
        self.addCleanup(root.destroy)
        root.withdraw()
        apply_minecraft_theme(root, compact=False)

        snapshot = InventorySnapshot(
            slots=(
                InventorySlot("hotbar", "0", "minecraft:diamond_sword", 1, "Diamond Sword", 0),
                InventorySlot("inventory", "0", "minecraft:cobblestone", 64, "Cobblestone", 9),
                InventorySlot("armor", "head", "minecraft:diamond_helmet", 1, "Diamond Helmet", 39),
                InventorySlot("offhand", "0", "minecraft:shield", 1, "Shield", 40),
            ),
            revision="rev-1",
        )
        player = OperatorPlayer("Steve", "f9899f26-cf5f-4980-8d81-5c0ca52842a1", 12, None)
        connection = BridgeConnection("token", None)
        with ThreadPoolExecutor(max_workers=1) as io, \
                patch.object(InventoryWindow, "poll", lambda self: None):
            viewer = InventoryWindow(
                root, io, connection, player,
                writable=True, game_directory=Path("."), version="26.3",
                exports=None, keep_exports=lambda _p: None, trash=True, clear=True,
            )
            viewer.apply_snapshot(snapshot)
            viewer.window.update_idletasks()
            self.assertEqual(viewer.hit(16 + 2, 194 + 2), 0)
            self.assertEqual(viewer.hit(16 + 2, 30 + 2), 9)
            self.assertEqual(viewer.hit(472 + 2, 30 + 2), 39)
            self.assertTrue(viewer.hit_trash(TRASH_BOUNDS[0] + 5, TRASH_BOUNDS[1] + 5))
            self.assertFalse(viewer.hit_trash(0, 0))
            self.assertEqual(INV_BG, "#C6C6C6")
            self.assertEqual(INV_SLOT_BG, "#8B8B8B")

            class Event:
                def __init__(self, x: int, y: int) -> None:
                    self.x = x
                    self.y = y

            viewer.hover(Event(16 + CELL // 2, 30 + CELL // 2))
            self.assertIn("Cobblestone", viewer.detail.get())
            self.assertIn("×64", viewer.detail.get())
            viewer.hover(Event(TRASH_BOUNDS[0] + 10, TRASH_BOUNDS[1] + 10))
            self.assertIn("delete", viewer.detail.get().lower())
            viewer.close()
