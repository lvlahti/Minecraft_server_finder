from concurrent.futures import ThreadPoolExecutor
import gc
from pathlib import Path
import time
import tkinter as tk
from tkinter import ttk
import unittest
from unittest.mock import patch

from finder.operator_actions import duration_dialog
from finder.operator_bridge import BatchResult, BridgeConnection, BridgeError, OperatorPlayer, PlayerAttribute, give_item_options
from finder.operator_give_item import GiveItemDialog, discover_minecraft_items
from finder.operator_players_table import PLAYER_ACTIONS, OnlinePlayersTable, _JAIL_BTN_BG
from finder.operator_settings import AttributeWindow, attribute_icon_item
from finder.operator_tools import NamedLocation, WorldPoint
from finder.theme import apply_minecraft_theme


class OperatorUIFeatureTests(unittest.TestCase):
    def run(self, result=None):
        # The suite creates and closes multiple Tk interpreters. Dispose of stale
        # widget cycles on this thread before a worker starts the next fixture.
        outcome = super().run(result)
        gc.collect()
        return outcome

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

    def test_online_players_table_keeps_rows_during_ping_updates(self):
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

        self.assertEqual(len(PLAYER_ACTIONS), 9)
        self.assertIn("effects", table._all_action_buttons)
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

        from dataclasses import replace
        original_row = table._row_frames[steve.uuid]
        table.set_players((replace(steve, ping=31), alex), {}, states)
        self.assertIs(table._row_frames[steve.uuid], original_row)
        self.assertEqual(table._value_labels[steve.uuid, "ping"].cget("text"), "31")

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

    @staticmethod
    def _pump(root: tk.Tk, condition, *, timeout: float = 2.0) -> None:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            root.update()
            if condition():
                return
            time.sleep(0.01)

    def test_attribute_window_reset_and_reset_all_single_and_fallback(self):
        try:
            root = tk.Tk()
        except tk.TclError as error:
            self.skipTest(str(error))
        self.addCleanup(root.destroy)
        root.withdraw()
        apply_minecraft_theme(root, False)

        steve = OperatorPlayer("Steve", "f9899f26-cf5f-4980-8d81-5c0ca52842a1", 12, None)
        state = {
            "minecraft:max_health": PlayerAttribute("minecraft:max_health", 60.0, 60.0, 20.0),
            "minecraft:movement_speed": PlayerAttribute("minecraft:movement_speed", 0.5, 0.5, 0.1),
        }
        calls = []

        def fake_get(_conn, _uuid):
            return tuple(state.values())

        def fake_manage(_conn, action, _uuid, options):
            calls.append((action, dict(options)))
            if action == "attribute":
                key = options["attribute"]
                cur = state[key]
                new_base = cur.default if options.get("reset") else options["value"]
                state[key] = PlayerAttribute(key, new_base, new_base, cur.default)
            elif action == "attribute-reset-all":
                for key, cur in list(state.items()):
                    state[key] = PlayerAttribute(key, cur.default, cur.default, cur.default)

        with ThreadPoolExecutor(max_workers=1) as io, \
                patch("finder.operator_settings.get_attributes", side_effect=fake_get), \
                patch("finder.operator_settings.manage_player", side_effect=fake_manage):
            win = AttributeWindow(root, io, BridgeConnection("token", None), steve)
            self._pump(root, lambda: bool(win.rows))

            # Single attribute Reset
            win.table.selection_set("minecraft:max_health")
            win.select()
            win.apply(reset=True)
            self._pump(root, lambda: not win.busy and state["minecraft:max_health"].base == 20.0)
            self.assertEqual(calls[0], ("attribute", {"attribute": "minecraft:max_health", "reset": True, "value": 20.0}))
            self.assertEqual(win.value.get(), "20")
            self.assertEqual(win.table.item("minecraft:max_health", "values")[0], "20")

            # Reset All via attribute-reset-all
            with patch("finder.operator_settings.messagebox.askyesno", return_value=True):
                win.reset_all()
            self._pump(root, lambda: not win.busy and state["minecraft:movement_speed"].base == 0.1)
            self.assertEqual(calls[-1], ("attribute-reset-all", {}))
            self.assertEqual(win.table.item("minecraft:movement_speed", "values")[0], "0.1")

            # Fallback to per-attribute reset when server returns HTTP 400 on attribute-reset-all
            state["minecraft:movement_speed"] = PlayerAttribute("minecraft:movement_speed", 0.8, 0.8, 0.1)
            win.refresh()
            self._pump(root, lambda: not win.busy and state["minecraft:movement_speed"].base == 0.8)

            def legacy_manage(_conn, action, _uuid, options):
                if action == "attribute-reset-all":
                    raise BridgeError("legacy bridge", 400)
                fake_manage(_conn, action, _uuid, options)

            with patch("finder.operator_settings.manage_player", side_effect=legacy_manage), \
                    patch("finder.operator_settings.messagebox.askyesno", return_value=True):
                win.reset_all()
                self._pump(root, lambda: not win.busy and state["minecraft:movement_speed"].base == 0.1)
            self.assertEqual(win.table.item("minecraft:movement_speed", "values")[0], "0.1")
            win.close()

    def test_attribute_window_bulk_reset_all_refreshes_table(self):
        try:
            root = tk.Tk()
        except tk.TclError as error:
            self.skipTest(str(error))
        self.addCleanup(root.destroy)
        root.withdraw()
        apply_minecraft_theme(root, False)

        steve = OperatorPlayer("Steve", "f9899f26-cf5f-4980-8d81-5c0ca52842a1", 12, None)
        state = [PlayerAttribute("minecraft:scale", 3.0, 3.0, 1.0)]
        batch_calls = []

        def fake_bulk(_conn, action, options, players=None):
            batch_calls.append((action, dict(options), players))
            state[0] = PlayerAttribute("minecraft:scale", 1.0, 1.0, 1.0)
            return BatchResult(1, 0)

        with ThreadPoolExecutor(max_workers=1) as io, \
                patch("finder.operator_settings.get_attributes", side_effect=lambda *_a: tuple(state)), \
                patch("finder.operator_settings.manage_online_players", side_effect=fake_bulk), \
                patch("finder.operator_settings.confirm_reset", return_value=True):
            win = AttributeWindow(root, io, BridgeConnection("token", None), None, targets=(steve,))
            self._pump(root, lambda: bool(win.rows))
            win.reset_all()
            self._pump(root, lambda: not win.busy and state[0].base == 1.0)
            self.assertEqual(batch_calls, [("attribute-reset-all", {}, (steve.uuid,))])
            self.assertEqual(win.table.item("minecraft:scale", "values")[0], "1")
            win.close()

    def test_jail_dialog_shows_unjail_and_table_highlights_jailed_player(self):
        try:
            root = tk.Tk()
        except tk.TclError as error:
            self.skipTest(str(error))
        self.addCleanup(root.destroy)
        root.withdraw()
        apply_minecraft_theme(root, False)

        from PIL import Image, ImageTk
        fallback = ImageTk.PhotoImage(Image.new("RGBA", (20, 20), "#4E4E4E"), master=root)
        table = OnlinePlayersTable(
            root, Path("."), fallback,
            on_action=lambda _a, _t: None,
            on_select=lambda _p: None,
            on_role=lambda _p: None,
            on_menu=lambda _e, _p: None,
        )
        jailed_steve = OperatorPlayer("Steve", "f9899f26-cf5f-4980-8d81-5c0ca52842a1", 12, None, jailed=True)
        table.set_players((jailed_steve,), {}, {key: True for key, *_ in PLAYER_ACTIONS})
        jail_btn = table._row_action_buttons[jailed_steve.uuid]["jail"]
        self.assertEqual(jail_btn.cget("background"), _JAIL_BTN_BG)
        self.assertIn("Jailed", table._tooltip_for("jail", jailed_steve))

        unjailed = []
        jails = (NamedLocation("cell1", WorldPoint("11111111-1111-1111-1111-111111111111", "world", 0.0, 64.0, 0.0)),)
        dlg = duration_dialog(
            root, "Jail", "Steve", lambda _opts: True, jails,
            jailed_info="Currently jailed in cell1 (4m 30s).",
            on_unjail=lambda: unjailed.append("ok") or True,
        )
        self.assertIsNotNone(dlg.unjail_button)
        dlg.unjail_button.invoke()
        self.assertEqual(unjailed, ["ok"])
        self.assertFalse(dlg.window.winfo_exists())
