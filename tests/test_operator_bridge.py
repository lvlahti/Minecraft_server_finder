from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
import json
from threading import Thread
import unittest

from PIL import Image

from finder.operator_bridge import BridgeConnection, BridgeError, fetch_inventory, fetch_roster, skin_head

KEY = "k" * 43
PLAYER = "5d652f5c-7dc5-4617-8874-c268b94db709"


@contextmanager
def bridge_fixture(routes):
    seen = []

    class FixtureHandler(BaseHTTPRequestHandler):
        def do_GET(self):
            seen.append((self.path, self.headers.get("Authorization")))
            status, payload, headers = routes[self.path]
            data = json.dumps(payload).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            for name, value in headers.items():
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, _format, *_args):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), FixtureHandler) as server:
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02})
        thread.start()
        try:
            yield BridgeConnection.parse(f"http://127.0.0.1:{server.server_port}", KEY), seen
        finally:
            server.shutdown()
            thread.join()


class OperatorBridgeTest(unittest.TestCase):
    def test_connection_uses_only_verified_https_or_an_exact_loopback_url(self):
        connection = BridgeConnection.parse("https://bridge.example.test:8443/", KEY)
        self.assertNotIn(KEY, repr(connection))
        for address in (
            "http://bridge.example.test", "http://localhost:8765", "http://127.0.0.2:8765",
            "https://user@bridge.example.test", "https://bridge.example.test/player",
            "https://bridge.example.test/?key=x", "https://bridge.example.test:0",
        ):
            with self.subTest(address=address), self.assertRaises(BridgeError):
                BridgeConnection.parse(address, KEY)

    def test_roster_keeps_server_uuids_and_drops_arbitrary_skin_urls(self):
        data = {
            "protocol": 1, "server": "Paper", "minecraft": "1.21.11", "maxPlayers": 20, "inventoryRead": True,
            "plugins": {"OpenInv": "5.3.0"},
            "players": [{"name": "Miner", "uuid": PLAYER, "ping": 32, "texture": "https://example.test/avatar.png"}],
        }
        with bridge_fixture({"/v1/players": (200, data, {})}) as (connection, seen):
            roster = fetch_roster(connection)
            self.assertTrue(roster.inventory_read)
            self.assertEqual(roster.plugins, (("OpenInv", "5.3.0"),))
            self.assertEqual(roster.players[0].uuid, PLAYER)
            self.assertIsNone(roster.players[0].texture)
            self.assertEqual(seen, [("/v1/players", f"Bearer {KEY}")])

    def test_authentication_key_is_never_forwarded_to_a_redirect(self):
        with bridge_fixture({"/another-server": (200, {}, {})}) as (other, redirected):
            url = str(other.base.with_path("/another-server"))
            with bridge_fixture({"/v1/players": (307, {}, {"Location": url})}) as (connection, original):
                with self.assertRaisesRegex(BridgeError, "did not return"):
                    fetch_roster(connection)
            self.assertEqual(original, [("/v1/players", f"Bearer {KEY}")])
            self.assertEqual(redirected, [])

    def test_inventory_request_uses_the_selected_uuid_and_preserves_item_counts(self):
        data = {
            "protocol": 1, "uuid": PLAYER, "slots": [
                {"section": "Hotbar", "slot": "1", "item": "minecraft:bread", "amount": 4, "name": "\u00a7bFood"},
            ],
        }
        path = f"/v1/inventory/{PLAYER}"
        with bridge_fixture({path: (200, data, {})}) as (connection, seen):
            item, = fetch_inventory(connection, PLAYER)
            self.assertEqual((item.section, item.item, item.amount, item.name), ("Hotbar", "minecraft:bread", 4, "Food"))
            self.assertEqual(seen, [(path, f"Bearer {KEY}")])
        data["uuid"] = "fe916e36-9034-4475-b769-3e42940716cf"
        with bridge_fixture({path: (200, data, {})}) as (connection, _):
            with self.assertRaisesRegex(BridgeError, "invalid inventory"):
                fetch_inventory(connection, PLAYER)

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
