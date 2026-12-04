from io import BytesIO
from base64 import b64decode
from datetime import datetime, timezone
import json
import unittest
from unittest.mock import Mock

from PIL import Image

from finder.moderation_text import encode_reason, normalized_reason, reason_runs
from finder.operator_actions import clock_to_ticks
from finder.operator_bridge import (
    BridgeConnection, BridgeError, OfflinePlayer, OperatorBan, clear_inventory, fetch_inventory, fetch_offline, fetch_roster,
    get_server_settings, moderate_player, move_inventory, operator_password, skin_head,
)
from finder.operator_luckperms import luck_page
from finder.operator_tools import (
    AuthMeAccount, EntityRule, archive_profile, authme_accounts, ban_timing, change_account, essentials_locations,
    jailed_players, player_details, world_entities,
)

PASSWORD = "fixture:نمونه"
PLAYER = "5d652f5c-7dc5-4617-8874-c268b94db709"


def bridge_fixture(payload, status=200):
    channel = Mock()
    channel.request.return_value = (status, "application/json", json.dumps(payload).encode("utf-8"))
    return BridgeConnection(PASSWORD, channel)


class OperatorBridgeTest(unittest.TestCase):
    def test_clock_time_maps_to_minecraft_day(self):
        self.assertEqual(clock_to_ticks(5, 20, "PM"), 11333)
        self.assertEqual(clock_to_ticks(6, 0, "AM"), 0)
        self.assertEqual(clock_to_ticks(12, 0, "PM"), 6000)
        self.assertEqual(clock_to_ticks(12, 0, "AM"), 18000)
        with self.assertRaises(ValueError):
            clock_to_ticks(5, 60, "PM")

    def test_visual_formatting_keeps_literal_ampersands(self):
        reason = encode_reason(iter([("شما به دلیل ", ""), ("تقلب", "cl"), (" بن شدید R&D", "")]))
        connection = bridge_fixture({"protocol": 1, "uuid": PLAYER})
        moderate_player(connection, "ban", PLAYER, reason)
        body = json.loads(connection.ssh.request.call_args.args[3])
        self.assertEqual(body["reason"], "شما به دلیل §c§lتقلب§r بن شدید R&D")
        self.assertEqual(body["reasonFormat"], "section")

    def test_clear_inventory_requires_the_observed_revision(self):
        observed = str(PLAYER)
        connection = bridge_fixture({"protocol": 1, "uuid": PLAYER, "revision": PLAYER, "slots": []})
        self.assertEqual(clear_inventory(connection, PLAYER, observed).slots, ())
        method, path, _, body, _ = connection.ssh.request.call_args.args
        self.assertEqual((method, path, json.loads(body)), ("POST", f"/v1/inventory/{PLAYER}/clear",
                                                          {"revision": observed}))
        with self.assertRaisesRegex(BridgeError, "inventory changed"):
            clear_inventory(bridge_fixture({}, 409), PLAYER, observed)

    def test_ignores_luckperms_player_acknowledgement_for_another_uuid(self):
        reply = {"protocol": 1, "offset": 0, "total": 0, "nodes": [], "primary": "member",
                 "name": "Miner", "uuid": "f087fc9a-7463-4fe8-b43d-c4645dcaa3d4"}
        with self.assertRaisesRegex(BridgeError, "invalid LuckPerms"):
            luck_page(bridge_fixture(reply), "set-primary", {"uuid": PLAYER, "group": "member", "expected": "default"})

    def test_reads_essentials_jailed_player(self):
        reply = {"protocol": 1, "jailed": [{"uuid": PLAYER, "name": "Miner", "jail": "cells", "remaining": "3 minutes"}]}
        player, = jailed_players(bridge_fixture(reply))
        self.assertEqual((player.uuid, player.jail, player.remaining), (PLAYER, "cells", "3 minutes"))

    def test_password_stays_out_of_connection_representation(self):
        self.assertNotIn(PASSWORD, repr(bridge_fixture({})))
        self.assertEqual(operator_password(f"  {PASSWORD} "), PASSWORD)
        for value in ("", "x" * 129, "bad\nline"):
            with self.subTest(value=value), self.assertRaises(BridgeError):
                operator_password(value)

    def test_roster_keeps_server_uuids_and_drops_arbitrary_skin_urls(self):
        data = {
            "protocol": 1, "server": "Paper", "minecraft": "1.21.11", "maxPlayers": 20, "inventoryRead": True,
            "plugins": {"OpenInv": "5.3.0"},
            "players": [{"name": "Miner", "uuid": PLAYER, "ping": 32, "texture": "https://example.test/avatar.png"}],
        }
        connection = bridge_fixture(data)
        roster = fetch_roster(connection)
        self.assertTrue(roster.inventory_read)
        self.assertFalse(roster.inventory_write)
        self.assertFalse(roster.moderation)
        self.assertEqual(roster.plugins, (("OpenInv", "5.3.0"),))
        self.assertEqual(roster.players[0].uuid, PLAYER)
        self.assertIsNone(roster.players[0].texture)
        method, path, headers, body, _ = connection.ssh.request.call_args.args
        self.assertEqual((method, path, body), ("GET", "/v1/players", b""))
        scheme, encoded = headers["Authorization"].split(" ", 1)
        self.assertEqual((scheme, b64decode(encoded).decode("utf-8")), ("Basic", f"finder:{PASSWORD}"))

    def test_authentication_key_is_never_forwarded_to_a_redirect(self):
        connection = bridge_fixture({}, status=307)
        with self.assertRaisesRegex(BridgeError, "did not return"):
            fetch_roster(connection)
        connection.ssh.request.assert_called_once()

    def test_inventory_request_uses_the_selected_uuid_and_preserves_item_counts(self):
        data = {
            "protocol": 1, "uuid": PLAYER, "slots": [
                {"section": "Hotbar", "slot": "1", "item": "minecraft:bread", "amount": 4, "name": "\u00a7bFood"},
            ],
        }
        path = f"/v1/inventory/{PLAYER}"
        connection = bridge_fixture(data)
        item, = fetch_inventory(connection, PLAYER).slots
        self.assertEqual((item.section, item.item, item.amount, item.name, item.index), ("Hotbar", "minecraft:bread", 4, "Food", 0))
        self.assertEqual(connection.ssh.request.call_args.args[:2], ("GET", path))
        data["uuid"] = "fe916e36-9034-4475-b769-3e42940716cf"
        with self.assertRaisesRegex(BridgeError, "invalid inventory"):
            fetch_inventory(bridge_fixture(data), PLAYER)

    def test_move_sends_observed_revision_and_refuses_a_stale_snapshot(self):
        revision = "fe916e36-9034-4475-b769-3e42940716cf"
        connection = bridge_fixture({}, status=409)
        with self.assertRaisesRegex(BridgeError, "inventory changed"):
            move_inventory(connection, PLAYER, revision, 3, 1)
        method, path, headers, body, _ = connection.ssh.request.call_args.args
        self.assertEqual((method, path), ("POST", f"/v1/inventory/{PLAYER}/move"))
        self.assertEqual(int(headers["Content-Length"]), len(body))
        self.assertEqual(json.loads(body), {"revision": revision, "from": 3, "to": 1})
        connection.ssh.request.assert_called_once()

    def test_skin_head_crops_the_face_and_its_overlay(self):
        texture = Image.new("RGBA", (64, 64))
        texture.paste("#d93c2f", (8, 8, 16, 16))
        texture.putpixel((40, 8), (35, 140, 76, 255))
        png = BytesIO()
        texture.save(png, format="PNG")
        head = skin_head(png.getvalue())
        self.assertIsNotNone(head)
        self.assertEqual(head.size, (20, 20))
        self.assertEqual(head.getpixel((0, 0)), (35, 140, 76, 255))
        self.assertEqual(head.getpixel((19, 19)), (217, 60, 47, 255))
        self.assertIsNone(skin_head(b"broken"))

    def test_offline_archive_keeps_the_uuid_and_does_not_guess_authme_identity(self):
        player = OfflinePlayer("Miner", PLAYER)
        connection = bridge_fixture({"protocol": 1, "uuid": PLAYER, "archived": True})
        archive_profile(connection, player, True)
        method, route, _, body, _ = connection.ssh.request.call_args.args
        self.assertEqual((method, route), ("POST", "/v1/offline-archive"))
        self.assertEqual(json.loads(body), {"action": "archive", "name": "Miner", "uuid": PLAYER})
        with self.assertRaisesRegex(BridgeError, "Multiple UUIDs"):
            archive_profile(bridge_fixture({"error": "ambiguous-profile"}, status=409), player, True)
        with self.assertRaisesRegex(BridgeError, "no unique"):
            change_account(connection, AuthMeAccount("Miner", None), "ban-account")
        connection.ssh.request.assert_called_once()

    def test_new_and_legacy_player_rows_display_optional_fields(self):
        modern = {"name": "Miner", "uuid": PLAYER, "lastLogin": "2026-12-04T14:12:00Z",
                  "role": "builder", "playTicks": 73400}
        page = fetch_offline(bridge_fixture({"protocol": 1, "offset": 0, "total": 1, "players": [modern]}), 0, "")
        details = player_details(page.players[0])
        self.assertTrue(details[0].startswith("2026-12-04"))
        self.assertEqual(details[1:], ("builder", "1h 1m"))
        self.assertEqual(player_details(OfflinePlayer("Miner", PLAYER)), ("—", "—", "—"))
        accounts = authme_accounts(bridge_fixture({"protocol": 1, "offset": 0, "total": 2,
                                                  "accounts": [modern, {"name": "Unknown"}]}), 0, "")
        self.assertEqual(accounts.accounts, (AuthMeAccount("Miner", PLAYER), AuthMeAccount("Unknown", None)))

    def test_timed_ban_sends_minutes_and_shows_remaining_time(self):
        connection = bridge_fixture({"protocol": 1, "uuid": PLAYER})
        moderate_player(connection, "ban", PLAYER, "Example reason", 90)
        payload = json.loads(connection.ssh.request.call_args.args[3])
        self.assertEqual(payload, {"uuid": PLAYER, "action": "ban", "reason": "Example reason", "minutes": 90})
        now = datetime(2026, 12, 4, 12, 0, tzinfo=timezone.utc)
        self.assertEqual(ban_timing(OperatorBan(PLAYER, "Miner", "", "2026-12-04T13:30:00Z"), now), ("Timed", "1h 30m"))
        self.assertEqual(ban_timing(OperatorBan(PLAYER, "Miner", "", ""), now), ("Permanent", "—"))

    def test_kick_and_ban_preserve_minecraft_colors_styles_and_plain_ampersands(self):
        reason = "&A&lGreen &cRed §nUnderlined&r & plain"
        expected = "§a§lGreen §cRed §nUnderlined§r & plain"
        self.assertEqual(normalized_reason(reason), expected)
        self.assertEqual(list(reason_runs(expected)), [
            ("Green ", "al"), ("Red ", "c"), ("Underlined", "cn"), (" & plain", ""),
        ])
        for action in ("kick", "ban"):
            connection = bridge_fixture({"protocol": 1, "uuid": PLAYER})
            moderate_player(connection, action, PLAYER, reason)
            payload = json.loads(connection.ssh.request.call_args.args[3])
            self.assertEqual(payload["reason"], expected)
        self.assertEqual(normalized_reason("a" * 199 + "&cRed"), "a" * 199)
        self.assertEqual(normalized_reason("😀" * 101), "😀" * 100)

    def test_delete_location_sends_the_exact_selected_essentials_name(self):
        reply = {"protocol": 1, "warps": [], "jails": [], "deleteWarps": True, "deleteJails": True}
        for operation in ("warp-delete", "jail-delete"):
            connection = bridge_fixture(reply)
            locations = essentials_locations(connection, {"action": operation, "name": "Old  Town"})
            method, route, _, body, _ = connection.ssh.request.call_args.args
            self.assertEqual((method, route), ("POST", "/v1/essentials"))
            self.assertEqual(json.loads(body), {"action": operation, "name": "Old  Town"})
            self.assertTrue(locations.delete_warps and locations.delete_jails)
        old = essentials_locations(bridge_fixture({"protocol": 1, "warps": [{"name": "Old  Town"}], "jails": []}))
        self.assertEqual(old.warps[0].name, "Old  Town")
        self.assertFalse(old.delete_warps or old.delete_jails)
        with self.assertRaisesRegex(BridgeError, "did not delete"):
            essentials_locations(bridge_fixture({"error": "location-delete-rejected"}, 409),
                                 {"action": "warp-delete", "name": "Old  Town"})

    def test_world_controls_and_essentials_keep_the_world_uuid(self):
        point = {"world": PLAYER, "worldName": "test", "x": -5.5, "y": 70, "z": 123}
        data = {"protocol": 1, "tickRate": 20, "frozen": False, "defaultGameMode": "CREATIVE", "worlds": [
            {"uuid": PLAYER, "name": "test", "pvp": True, "keepInventory": False, "time": 100,
             "difficulty": "EASY", "weather": "clear", "spawn": point}
        ]}
        settings = get_server_settings(bridge_fixture(data))
        self.assertEqual(settings.default_game_mode, "CREATIVE")
        self.assertEqual(settings.worlds[0].spawn.x, -5.5)
        locations = essentials_locations(bridge_fixture({"protocol": 1, "warps": [{"name": "market", **point}],
                                                        "jails": [{"name": "remote"}], "spawnControl": True, "spawn": point}))
        self.assertEqual(locations.warps[0].point.world, PLAYER)
        self.assertIsNone(locations.jails[0].point)
        self.assertEqual(locations.spawn, settings.worlds[0].spawn)

    def test_entity_changes_are_scoped_to_one_world_and_type(self):
        data = {"protocol": 1, "changed": 3, "skipped": 1, "entities": [
            {"type": "ZOMBIE", "category": "Hostile mobs", "enabled": False, "loaded": 1, "saved": 3}
        ]}
        connection = bridge_fixture(data)
        result = world_entities(connection, PLAYER, EntityRule("ZOMBIE", "Hostile mobs", True, 4, 0))
        payload = json.loads(connection.ssh.request.call_args.args[3])
        self.assertEqual(payload, {"action": "toggle", "world": PLAYER, "type": "ZOMBIE", "enabled": False})
        self.assertEqual((result.rows[0].saved, result.changed, result.skipped), (3, 3, 1))
