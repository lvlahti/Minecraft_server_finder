import asyncio
import base64
from contextlib import asynccontextmanager
import csv
from io import BytesIO
import json
from pathlib import Path
import sys
import tempfile
from threading import Event
import time
import unittest
from unittest.mock import patch
from uuid import UUID

from aiohttp import web
from msal_extensions import FilePersistenceWithDataProtection
from PIL import Image

from finder.account import AccountError, AccountProfile, AccountService, java_profile, skin_url
from finder.images import PNG_URI, default_icon, inline_icon, server_images, skin_portrait
from finder.models import ServerStatus, WhitelistState
from finder.protocols import java_status, nethernet_status
from finder.results import ResultStore
from finder.storage import export_csv
from finder.whitelist import (
    ALLOWLIST,
    ALLOWLIST_SETTING,
    PLAYERS,
    ManagementTarget,
    cancellable_check,
    check_whitelist,
)
from test_scanner import LOOPBACK, http_fixture, java_fixture

PLAYER_ID = UUID("7067c20b-ec7a-4744-9ca8-ac2fd90fef15")
CLIENT_ID = "59c28001-8de1-4bd0-8e37-771830dd10dc"
FIXTURE_SECRET = "P" * 40


@asynccontextmanager
async def serve(app):
    runner = web.AppRunner(app, shutdown_timeout=0.1)
    await runner.setup()
    try:
        site = web.TCPSite(runner, LOOPBACK, 0)
        await site.start()
        yield runner.addresses[0][1]
    finally:
        await runner.cleanup()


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

    def test_skin_uses_active_official_texture_and_honors_dimensions(self):
        path = "/texture/" + "a" * 64
        active = {"state": "ACTIVE", "url": "http://textures.minecraft.net" + path}
        self.assertEqual(skin_url({"skins": [active]}), "https://textures.minecraft.net" + path)
        self.assertIsNone(skin_url({"skins": [{**active, "url": "https://example.invalid" + path}]}))
        self.assertIsNone(skin_portrait(png((128, 64))))
        self.assertEqual(skin_portrait(png((64, 32))).size, (64, 64))

    def test_store_and_csv_preserve_whitelist_status(self):
        raw = png()
        status = ServerStatus(LOOPBACK, 25565, "Java", "1.21.9", 0, 12, 5, "Local", raw)
        store = ResultStore()
        self.addCleanup(store.close)
        with store.writer() as db:
            store.append(db, (status,))
        self.assertEqual(store.page(1)[0].server.whitelist, WhitelistState.NOT_CHECKED)
        store.set_whitelist(1, WhitelistState.ENABLED, "The account is listed.")
        result = store.page(1)[0].server
        self.assertEqual((result.icon_png, result.whitelist, result.whitelist_reason),
                         (raw, WhitelistState.ENABLED, "The account is listed."))
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "servers.csv"
            export_csv(path, store.servers(1, None, False))
            with path.open(encoding="utf-8-sig", newline="") as file:
                [row] = csv.DictReader(file)
        self.assertEqual(row["Whitelist"], "Enabled")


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


class AccountStorageTests(unittest.TestCase):
    def test_app_client_id_is_required(self):
        with tempfile.TemporaryDirectory() as folder:
            service = AccountService(Path(folder))
            self.assertFalse(service.has_session)
            with self.assertRaisesRegex(AccountError, "approved by Mojang"):
                service.sign_in()

    def test_packaged_id_enables_interactive_sign_in_without_user_input(self):
        with tempfile.TemporaryDirectory() as folder:
            directory = Path(folder)
            shipped = directory / "approved-id.txt"
            shipped.write_text(CLIENT_ID, encoding="utf-8")
            (directory / "microsoft-client-id.txt").write_text(str(PLAYER_ID), encoding="utf-8")
            service = AccountService(directory, shipped)
            self.assertEqual(service.client_id, CLIENT_ID)
            profile = AccountProfile("TestPlayer", PLAYER_ID, True, time.monotonic() + 100)
            reply = {"access_token": "synthetic"}
            with patch.object(service, "_application") as application, patch.object(service, "_profile", return_value=profile) as read_profile:
                app = application.return_value
                app.acquire_token_interactive.return_value = reply
                self.assertIs(service.sign_in(), profile)
                app.acquire_token_interactive.assert_called_once_with(["XboxLive.signin"], prompt="select_account", timeout=120)
                read_profile.assert_called_once_with(reply)

    @unittest.skipUnless(sys.platform == "win32", "Windows DPAPI")
    def test_dpapi_protects_cache_and_restore_uses_silent_auth(self):
        with tempfile.TemporaryDirectory() as folder:
            directory = Path(folder)
            (directory / "microsoft-client-id.txt").write_text(CLIENT_ID, encoding="utf-8")
            service = AccountService(directory)
            # Test the real Windows encryption without sending a credential to Microsoft.
            proof = "synthetic-cache-token"
            storage = FilePersistenceWithDataProtection(str(service.cache_path))
            storage.save(proof)
            self.assertNotIn(proof.encode(), service.cache_path.read_bytes())
            self.assertEqual(storage.load(), proof)
            restored = AccountService(directory)
            self.assertTrue(restored.has_session)
            profile = AccountProfile("TestPlayer", PLAYER_ID, True, time.monotonic() + 100)
            with patch.object(restored, "_application") as application, patch.object(restored, "_profile", return_value=profile):
                application.return_value.get_accounts.return_value = [{"home_account_id": "local-fixture"}]
                application.return_value.acquire_token_silent_with_error.return_value = {"access_token": "synthetic"}
                self.assertIs(restored.refresh(), profile)
                application.return_value.acquire_token_interactive.assert_not_called()
                application.return_value.acquire_token_silent_with_error.assert_called_once()
            restored.sign_out()
            self.assertFalse(AccountService(directory).has_session)


class AccountExchangeTests(unittest.IsolatedAsyncioTestCase):
    async def test_exchange_profile_entitlement_and_approval_responses(self):
        received = []
        allow_registration = True

        async def route(request):
            received.append(request.path)
            if request.path == "/xbox-user":
                self.assertEqual((await request.json())["Properties"]["RpsTicket"], "d=fixture-ms")
                return web.json_response({"Token": "fixture-xbox"})
            if request.path == "/xsts":
                self.assertEqual((await request.json())["Properties"]["UserTokens"], ["fixture-xbox"])
                return web.json_response({"Token": "fixture-xsts", "DisplayClaims": {"xui": [{"uhs": "fixture-hash"}]}})
            if request.path == "/authentication/login_with_xbox":
                if not allow_registration:
                    return web.Response(status=403, text="synthetic sensitive provider response")
                self.assertEqual((await request.json())["identityToken"], "XBL3.0 x=fixture-hash;fixture-xsts")
                return web.json_response({"access_token": "fixture-minecraft", "expires_in": 120})
            self.assertEqual(request.headers.get("Authorization"), "Bearer fixture-minecraft")
            if request.path == "/entitlements/mcstore":
                return web.json_response({"items": [{"name": "game_minecraft"}]})
            return web.json_response({"name": "TestPlayer", "id": PLAYER_ID.hex, "skins": []})

        app = web.Application()
        app.router.add_route("*", "/{path:.*}", route)
        async with serve(app) as port:
            url = f"http://{LOOPBACK}:{port}"
            with patch.multiple("finder.account", XBOX_USER_URL=url + "/xbox-user", XBOX_XSTS_URL=url + "/xsts", MINECRAFT_API=url):
                profile = await java_profile("fixture-ms", time.monotonic() + 200)
                self.assertTrue(profile.valid)
                self.assertEqual((profile.username, profile.uuid, profile.owns_java), ("TestPlayer", PLAYER_ID, True))
                self.assertEqual(len(received), 5)
                allow_registration = False
                with self.assertRaisesRegex(AccountError, "approved by Mojang") as failure:
                    await java_profile("fixture-ms", time.monotonic() + 200)
                self.assertNotIn("synthetic sensitive", str(failure.exception))


class WhitelistTests(unittest.IsolatedAsyncioTestCase):
    @asynccontextmanager
    async def server(self, replies):
        queries = []

        async def endpoint(request):
            if request.headers.get("Authorization") != "Bearer " + FIXTURE_SECRET:
                return web.Response(status=401)
            socket = web.WebSocketResponse()
            await socket.prepare(request)
            async for message in socket:
                call = message.json()
                queries.append(call["method"])
                reply = {"jsonrpc": "2.0", "id": call["id"]}
                if call["method"] in replies:
                    reply["result"] = replies[call["method"]]
                else:
                    reply["error"] = {"code": -32601, "message": "Method not found"}
                await socket.send_json(reply)
            return socket

        app = web.Application()
        app.router.add_get("/", endpoint)
        async with serve(app) as port:
            yield port, queries

    async def test_enabled_disabled_granted_and_unknown_are_distinct(self):
        player = {"id": str(PLAYER_ID), "name": "TestPlayer"}
        for replies, expected, reason in (
            ({ALLOWLIST_SETTING: True, ALLOWLIST: [player]}, WhitelistState.ENABLED, "account is listed"),
            ({ALLOWLIST_SETTING: False}, WhitelistState.DISABLED, "allowlist is off"),
            ({PLAYERS: [player]}, WhitelistState.ACCESS_GRANTED, "currently connected"),
            ({PLAYERS: []}, WhitelistState.UNKNOWN, "verifiable allowlist"),
        ):
            with self.subTest(state=expected):
                async with self.server(replies) as (port, queries):
                    target = ManagementTarget.parse(LOOPBACK, str(port), FIXTURE_SECRET, False)
                    result = await check_whitelist(target, PLAYER_ID)
                self.assertEqual(result.state, expected)
                self.assertIn(reason, result.reason)
                self.assertEqual(queries[0], ALLOWLIST_SETTING)
                self.assertTrue(all(query in (ALLOWLIST_SETTING, ALLOWLIST, PLAYERS) for query in queries))

    async def test_rejected_management_auth_and_plain_remote_are_safe(self):
        with self.assertRaisesRegex(ValueError, "TLS is required"):
            ManagementTarget.parse("192.0.2.8", "25585", FIXTURE_SECRET, False)
        async with self.server({}) as (port, queries):
            target = ManagementTarget.parse(LOOPBACK, str(port), "Z" * 40, False)
            result = await check_whitelist(target, PLAYER_ID)
        self.assertEqual(result.state, WhitelistState.ERROR)
        self.assertIn("rejected", result.reason)
        self.assertEqual(queries, [])

    async def test_management_refuses_redirect_before_any_secret_can_be_forwarded(self):
        forwarded = []

        async def redirect(_request):
            raise web.HTTPFound("/forwarded")

        async def observe(request):
            forwarded.append(request.headers.get("Authorization"))
            return web.Response()

        app = web.Application()
        app.router.add_get("/", redirect)
        app.router.add_get("/forwarded", observe)
        async with serve(app) as port:
            target = ManagementTarget.parse(LOOPBACK, str(port), FIXTURE_SECRET, False)
            result = await check_whitelist(target, PLAYER_ID)
        self.assertEqual(result.state, WhitelistState.ERROR)
        self.assertIn("redirected", result.reason)
        self.assertEqual(forwarded, [])

    async def test_in_flight_check_can_be_cancelled(self):
        requested = asyncio.Event()
        disconnected = asyncio.Event()

        async def endpoint(request):
            socket = web.WebSocketResponse()
            await socket.prepare(request)
            try:
                await socket.receive()
                requested.set()
                await socket.receive()
            finally:
                disconnected.set()
            return socket

        app = web.Application()
        app.router.add_get("/", endpoint)
        async with serve(app) as port:
            target = ManagementTarget.parse(LOOPBACK, str(port), FIXTURE_SECRET, False)
            cancel = Event()
            job = asyncio.create_task(cancellable_check(target, PLAYER_ID, cancel))
            await asyncio.wait_for(requested.wait(), timeout=2)
            cancel.set()
            self.assertIsNone(await asyncio.wait_for(job, timeout=2))
            await asyncio.wait_for(disconnected.wait(), timeout=2)
