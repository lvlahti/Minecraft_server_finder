from io import BytesIO
from base64 import b64decode
import json
import unittest
from unittest.mock import Mock

from PIL import Image

from finder.operator_bridge import (
    BridgeConnection, BridgeError, fetch_inventory, fetch_roster, move_inventory, operator_password, skin_head,
)

PASSWORD = "fixture:نمونه"
PLAYER = "5d652f5c-7dc5-4617-8874-c268b94db709"


def bridge_fixture(payload, status=200):
    channel = Mock()
    channel.request.return_value = (status, "application/json", json.dumps(payload).encode("utf-8"))
    return BridgeConnection(PASSWORD, channel)


class OperatorBridgeTest(unittest.TestCase):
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
