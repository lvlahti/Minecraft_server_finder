import base64
from io import BytesIO
import json
import unittest

from PIL import Image

from finder.images import PNG_URI, default_icon, inline_icon, server_images
from finder.models import ServerStatus
from finder.protocols import java_status, nethernet_status
from finder.results import ResultStore
from test_scanner import LOOPBACK, http_fixture, java_fixture


def png(size=(64, 64), color=(10, 20, 30, 255)):
    buffer = BytesIO()
    Image.new("RGBA", size, color).save(buffer, format="PNG")
    return buffer.getvalue()


def data_url(value):
    return PNG_URI + base64.b64encode(value).decode("ascii")


class ImageTests(unittest.TestCase):
    def test_inline_icon_dimensions_cache_and_fallback(self):
        raw = png()
        self.assertEqual(inline_icon(data_url(raw)), raw)
        thumb, full = server_images(raw)
        self.assertEqual((thumb.size, full.size, full.getpixel((1, 1))), ((32, 32), (64, 64), (10, 20, 30, 255)))
        self.assertIs(server_images(raw)[0], thumb)
        self.assertIsNone(inline_icon(data_url(png((128, 128)))))
        self.assertIsNone(inline_icon("https://example.invalid/banner.png"))
        self.assertIsNone(inline_icon(PNG_URI + "broken"))
        self.assertIs(server_images(raw[:32] + b"corrupt")[1], default_icon())

    def test_result_store_preserves_icon(self):
        raw = png()
        status = ServerStatus(LOOPBACK, 25565, "Java", "1.21.9", 0, 12, 5, "Local", raw)
        store = ResultStore()
        self.addCleanup(store.close)
        with store.writer() as db:
            store.append(db, (status,))
        self.assertEqual(store.page(1)[0].server.icon_png, raw)


class StatusIconTests(unittest.IsolatedAsyncioTestCase):
    async def test_status_icons_are_inline_on_both_editions(self):
        import aiohttp

        raw = png()
        async with java_fixture(data_url(raw)) as (java_port, _):
            java = await java_status(LOOPBACK, java_port)
        body = json.dumps({"name": "Local", "protocol": 2230, "version": "1.26.60", "players": 0,
                           "maxPlayers": 8, "icon": data_url(raw)}).encode()
        async with http_fixture(b"200 OK", body) as (bedrock_port, _):
            async with aiohttp.ClientSession() as client:
                bedrock = await nethernet_status(client, LOOPBACK, bedrock_port, "http")
        self.assertEqual((java.icon_png, bedrock.icon_png), (raw, raw))
