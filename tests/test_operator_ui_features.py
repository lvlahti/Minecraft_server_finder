from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import tkinter as tk
from tkinter import ttk
import unittest
from unittest.mock import patch

from finder.operator_bridge import BridgeConnection, OperatorPlayer, PlayerAttribute, give_item_options
from finder.operator_give_item import GiveItemDialog, discover_minecraft_items
from finder.operator_players_table import PLAYER_ACTIONS, OnlinePlayersTable
from finder.operator_settings import AttributeWindow, attribute_icon_item
from finder.theme import apply_minecraft_theme


class OperatorUIFeatureTests(unittest.TestCase):
    def test_give_item_options_allows_unlimited_enchantments_and_validates(self):
        payload = give_item_options("minecraft:diamond_sword", 1, {"minecraft:sharpness": 100, "minecraft:unbreaking": 255})
        self.assertEqual(payload, {
            "item": "minecraft:diamond_sword",
            "amount": 1,
            "enchantments": {"minecraft:sharpness": 100, "minecraft:unbreaking": 255},
        })
        with self.assertRaises(ValueError):
            give_item_options("minecraft:diamond_sword", 0, {})
        with self.assertRaises(ValueError):
            give_item_options("minecraft:diamond_sword", 1, {"minecraft:sharpness": 99999})
        with self.assertRaises(ValueError):
            give_item_options("invalid", 1, {})

    def test_give_item_dialog_searches_items_and_adds_unlimited_enchants(self):
        try:
            root = tk.Tk()
        except tk.TclError as error:
            self.skipTest(str(error))
        self.addCleanup(root.destroy)
        root.withdraw()
        apply_minecraft_theme(root, False)

        submitted = []
        with ThreadPoolExecutor(max_workers=1) as io:
            dialog = GiveItemDialog(
                root, io, "Steve", Path("."), "26.3", None,
                lambda payload: submitted.append(payload) or True,
            )
            dialog.item_search.set("netherite_sword")
            self.assertIn("minecraft:netherite_sword", dialog.filtered)
            dialog.item_table.selection_set("minecraft:netherite_sword")
            dialog.on_item_select()
            dialog.amount.set("2")
            dialog.enchant_choice.set("Sharpness (minecraft:sharpness)")
            dialog.enchant_level.set("100")
            dialog.add_enchantment()
            self.assertEqual(dialog.enchantments, {"minecraft:sharpness": 100})
            dialog.submit()
            self.assertEqual(submitted, [{
                "item": "minecraft:netherite_sword",
                "amount": 2,
                "enchantments": {"minecraft:sharpness": 100},
            }])
            self.assertTrue(dialog.closed)

    def test_online_players_table_renders_all_row_subset_selection_and_8_actions(self):
        try:
            root = tk.Tk()
        except tk.TclError as error:
            self.skipTest(str(error))
        self.addCleanup(root.destroy)
        root.withdraw()
        apply_minecraft_theme(root, False)

        from PIL import Image, ImageTk
        fallback = ImageTk.PhotoImage(Image.new("RGBA", (20, 20), "#4E4E4E"), master=root)
        triggered = []
        table = OnlinePlayersTable(
            root, Path("."), fallback,
            on_action=lambda action, target: triggered.append((action, target)),
            on_select=lambda _p: None,
            on_role=lambda _p: None,
            on_menu=lambda _e, _p: None,
        )
        table.pack(fill="both", expand=True)
        steve = OperatorPlayer("Steve", "f9899f26-cf5f-4980-8d81-5c0ca52842a1", 12, None, mode="CREATIVE", op=True)
        alex = OperatorPlayer("Alex", "8667ba71-b85a-4004-af54-457a9734eed7", 24, None, mode="SURVIVAL", op=False)
        states = {key: True for key, *_ in PLAYER_ACTIONS}
        table.set_players((steve, alex), {}, states)
        root.update_idletasks()

        self.assertEqual(len(PLAYER_ACTIONS), 8)
        self.assertEqual(table._all_name_label.cget("text"), "All")
        self.assertIsNone(table.bulk_target())

        # Check Alex only -> "All" becomes "Selected (1)"
        table._toggle_player_checked(alex.uuid)
        self.assertEqual(table._all_name_label.cget("text"), "Selected (1)")
        self.assertEqual(table.bulk_target(), (alex,))

        # Toggle All -> selects both -> unselects both
        table._toggle_all_checked()
        self.assertEqual(table.bulk_target(), (steve, alex))
        table._toggle_all_checked()
        self.assertIsNone(table.bulk_target())
        self.assertEqual(table._all_name_label.cget("text"), "All")

        # Trigger give_item icon button on Steve and on All
        table.on_action("give_item", steve)
        table.on_action("ban", table.bulk_target())
        self.assertEqual(triggered, [("give_item", steve), ("ban", None)])

    def test_attribute_window_maps_icons_and_displays_tree_with_names(self):
        self.assertEqual(attribute_icon_item("minecraft:generic.max_health"), "minecraft:golden_apple")
        self.assertEqual(attribute_icon_item("minecraft:attack_damage"), "minecraft:diamond_sword")
        self.assertEqual(attribute_icon_item("minecraft:movement_speed"), "minecraft:sugar")
        self.assertEqual(attribute_icon_item("minecraft:armor"), "minecraft:iron_chestplate")

        try:
            root = tk.Tk()
        except tk.TclError as error:
            self.skipTest(str(error))
        self.addCleanup(root.destroy)
        root.withdraw()
        apply_minecraft_theme(root, False)

        steve = OperatorPlayer("Steve", "f9899f26-cf5f-4980-8d81-5c0ca52842a1", 12, None)
        sample_attrs = (
            PlayerAttribute("minecraft:max_health", 20.0, 20.0, 20.0),
            PlayerAttribute("minecraft:attack_damage", 1.0, 1.0, 1.0),
            PlayerAttribute("minecraft:movement_speed", 0.1, 0.1, 0.1),
        )
        with ThreadPoolExecutor(max_workers=1) as io, \
                patch("finder.operator_settings.get_attributes", return_value=sample_attrs):
            win = AttributeWindow(root, io, BridgeConnection("token", None), steve)
            # Wait briefly for background read
            for _ in range(40):
                root.update()
                if win.rows:
                    break
            self.assertIn("minecraft:max_health", win.rows)
            self.assertEqual(win.table.item("minecraft:max_health", "text"), "minecraft:max_health")
            win.close()

    def test_catalog_discovers_items(self):
        items = discover_minecraft_items(Path("."))
        self.assertIn("minecraft:diamond_sword", items)
