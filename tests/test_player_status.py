import unittest

from finder.player_status import category_view, coordinates, display_counter, minecraft_items


class PlayerStatusTest(unittest.TestCase):
    def test_summary_distinguishes_zero_disabled_provider_and_unavailable(self):
        reply = {
            "stats": {"villagertrade": 0, "maxbalance": 1250},
            "disabledMetrics": ["emeraldspent"],
            "externalProviderMetrics": ["moneyearned", "moneyspent", "transactions", "maxbalance"],
        }
        caps = {"metrics": ["villagertrade", "emeraldspent", "moneyearned", "moneyspent", "transactions", "maxbalance"]}
        values = dict(category_view("Economy & Trading", reply, caps))
        self.assertEqual(values["Villager Trades"], "0")
        self.assertEqual(values["Emeralds Spent"], "Disabled")
        self.assertEqual(values["Emeralds Earned"], "Not Supported")
        self.assertEqual(values["Money Spent"], "Not Connected")
        self.assertEqual(values["Maximum Balance"], "12.50 currency units")

    def test_formats_detail_units_and_maps_existing_minecraft_artwork(self):
        self.assertEqual(display_counter("walk_cm", 1250), "12.50 blocks")
        self.assertEqual(display_counter("damagedealt", 45125), "45.12 HP")
        self.assertEqual(coordinates({"x": 4.5, "y": 64, "z": -1}), "4.5, 64, -1")
        self.assertEqual(minecraft_items("mobkill", ["zombie"]), ("minecraft:zombie_spawn_egg",))
