import asyncio
from contextlib import asynccontextmanager, suppress
import csv
import json
from pathlib import Path
from queue import Empty, SimpleQueue
import struct
import tempfile
import threading
import unittest
from unittest.mock import patch

import aiohttp

from finder.models import ScanOptions, ServerStatus
from finder.protocols import bedrock_status, java_status, read_java_status, try_status
from finder.scanner import HostChecked, ScanFinished, ScanSession
from finder.storage import HISTORY_LIMIT, ScanRecord, export_csv, load_records, save_record

LOOPBACK = "127.0.0.1"
MAGIC = bytes.fromhex("00 ff ff 00 fe fe fe fe fd fd fd fd 12 34 56 78")


def length_prefix(payload):
    size = len(payload)
    if size < 128:
        return bytes([size]) + payload
    return bytes([size % 128 + 128, size // 128]) + payload


@asynccontextmanager
async def java_fixture():
    requests = []
    status = {
        "version": {"name": "1.21.11", "protocol": 774},
        "players": {"online": 0, "max": 12},
        "description": {"text": "§aLocal\n", "extra": [{"text": "世界"}, " server"]},
    }
    response = length_prefix(b"\x00" + length_prefix(json.dumps(status).encode()))

    async def reply(reader, writer):
        try:
            (size,) = await reader.readexactly(1)
            requests.append(await reader.readexactly(size + 2))
            writer.write(response[:3])
            await writer.drain()
            await asyncio.sleep(0.01)
            writer.write(response[3:])
            await writer.drain()
        finally:
            writer.close()
            with suppress(OSError):
                await writer.wait_closed()

    async with await asyncio.start_server(reply, LOOPBACK, 0) as server:
        yield server.sockets[0].getsockname()[1], requests


@asynccontextmanager
async def http_fixture(status_line, payload, *, extra_headers=b"", chunked=False):
    requests = []

    async def reply(reader, writer):
        try:
            request = await reader.readuntil(b"\r\n\r\n")
            if not request.startswith(b"GET "):
                return
            requests.append(request)
            headers = b"Content-Type: application/json\r\nConnection: close\r\n" + extra_headers
            if chunked:
                headers += b"Transfer-Encoding: chunked\r\n"
                body = f"{len(payload):x}\r\n".encode() + payload + b"\r\n0\r\n\r\n"
            else:
                headers += f"Content-Length: {len(payload)}\r\n".encode()
                body = payload
            writer.write(b"HTTP/1.1 " + status_line + b"\r\n" + headers + b"\r\n" + body)
            await writer.drain()
        except (OSError, asyncio.IncompleteReadError, asyncio.LimitOverrunError):
            pass
        finally:
            writer.close()
            with suppress(OSError):
                await writer.wait_closed()

    async with await asyncio.start_server(reply, LOOPBACK, 0) as server:
        yield server.sockets[0].getsockname()[1], requests


class RakNetFixture(asyncio.DatagramProtocol):
    def __init__(self, *, invalid=False):
        self.invalid = invalid
        self.requests = []

    def connection_made(self, transport):
        self.transport = transport

    def datagram_received(self, request, sender):
        self.requests.append(request)
        if len(request) != 33 or request[0] != 1 or request[9:25] != MAGIC:
            return
        advertisement = b"MCPE;Local Bedrock;818;1.21.80;4;10;42;World;Survival;1;19132;19133;"
        timestamp = b"\0" * 8 if self.invalid else request[1:9]
        response = b"\x1c" + timestamp + (b"\0" * 8) + MAGIC + struct.pack(">H", len(advertisement))
        self.transport.sendto(response + advertisement, sender)


def options(first=LOOPBACK, last=LOOPBACK, java="25565", bedrock="19132", timeout="300", workers="1"):
    return ScanOptions.parse(first, last, java, bedrock, timeout, workers)


class ValidationTests(unittest.TestCase):
    def test_range_is_inclusive_and_disabled_port_is_optional(self):
        config = options(first="192.168.0.255", last="192.168.1.1", bedrock=None)
        self.assertEqual(config.size, 3)
        self.assertEqual(config.java_port, 25565)
        self.assertIsNone(config.bedrock_port)

    def test_invalid_settings(self):
        for fields in (
            {"first": "2001:db8::1"}, {"first": "127.0.0.2"}, {"last": "127.0.4.1"},
            {"first": "224.0.0.5", "last": "224.0.0.5"}, {"java": "0"}, {"bedrock": "65536"},
            {"java": None, "bedrock": None}, {"timeout": "199"}, {"workers": "33"},
        ):
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                options(**fields)


class ProtocolTests(unittest.IsolatedAsyncioTestCase):
    async def test_java_status_and_handshake(self):
        async with java_fixture() as (port, received):
            status = await try_status(java_status(LOOPBACK, port), 1)
        self.assertIsNotNone(status)
        self.assertEqual(status.address, f"{LOOPBACK}:{port}")
        self.assertEqual((status.edition, status.version, status.players_online, status.players_max),
                         ("Java", "1.21.11", 0, 12))
        self.assertEqual(status.motd, "Local 世界 server")
        self.assertEqual(received, [b"\x00\xff\xff\xff\xff\x0f\x09" + LOOPBACK.encode()
                                    + struct.pack(">H", port) + b"\x01\x01\x00"])

    async def test_java_rejects_invalid_frame_length(self):
        for payload in (b"\xff\xff\xff\xff\x10", b"\x81\x80\x08", b"\x04\x00\x09{}"):
            with self.subTest(payload=payload):
                reader = asyncio.StreamReader()
                reader.feed_data(payload)
                reader.feed_eof()
                with self.assertRaises(ValueError):
                    await read_java_status(reader)

    async def test_nethernet_server_status(self):
        body = b'{"name":"Local NetherNet","version":"1.26.60","protocol":2230,"players":0,"maxPlayers":10,"gameType":0}'
        async with http_fixture(b"200 OK", body, chunked=True) as (port, received):
            async with aiohttp.ClientSession() as client:
                status = await bedrock_status(client, LOOPBACK, port, 0.3)
        self.assertIsNotNone(status)
        self.assertEqual((status.edition, status.version, status.players_online, status.players_max, status.motd),
                         ("Bedrock", "1.26.60", 0, 10, "Local NetherNet"))
        self.assertTrue(received[0].startswith(b"GET /v1/join HTTP/1.1\r\n"))

    async def test_nethernet_does_not_follow_redirect(self):
        async with http_fixture(b"200 OK", b"{}") as (other_port, redirected):
            headers = f"Location: http://{LOOPBACK}:{other_port}/v1/join\r\n".encode()
            async with http_fixture(b"302 Found", b"", extra_headers=headers) as (port, requested):
                async with aiohttp.ClientSession() as client:
                    self.assertIsNone(await bedrock_status(client, LOOPBACK, port, 0.2))
        self.assertEqual(len(requested), 1)
        self.assertEqual(redirected, [])

    async def test_raknet_ping_and_pong(self):
        transport, fixture = await asyncio.get_running_loop().create_datagram_endpoint(
            RakNetFixture, local_addr=(LOOPBACK, 0)
        )
        self.addCleanup(transport.close)
        async with aiohttp.ClientSession() as client:
            status = await bedrock_status(client, LOOPBACK, transport.get_extra_info("sockname")[1], 0.3)
        self.assertIsNotNone(status)
        self.assertEqual((status.edition, status.version, status.players_online, status.players_max, status.motd),
                         ("Bedrock", "1.21.80", 4, 10, "Local Bedrock"))
        self.assertEqual(len(fixture.requests), 1)

    async def test_raknet_rejects_a_pong_with_the_wrong_nonce(self):
        transport, _ = await asyncio.get_running_loop().create_datagram_endpoint(
            lambda: RakNetFixture(invalid=True), local_addr=(LOOPBACK, 0)
        )
        self.addCleanup(transport.close)
        async with aiohttp.ClientSession() as client:
            self.assertIsNone(await bedrock_status(client, LOOPBACK, transport.get_extra_info("sockname")[1], 0.3))

    async def test_probe_timeout(self):
        self.assertIsNone(await try_status(asyncio.sleep(30), 0.02))


class SessionTests(unittest.TestCase):
    def test_pause_lets_active_check_finish_then_resumes_next_ip(self):
        started, messages = SimpleQueue(), SimpleQueue()
        release_first = threading.Event()

        async def simulated(_client, ip, _config):
            started.put(ip)
            if ip == LOOPBACK:
                await asyncio.to_thread(release_first.wait, 3)
            return ()

        with patch("finder.scanner.scan_host", simulated):
            session = ScanSession(options(last="127.0.0.2"), messages)
            self.addCleanup(session.stop)
            session.start()
            self.assertEqual(started.get(timeout=2), LOOPBACK)
            session.pause(True)
            release_first.set()
            self.assertEqual(messages.get(timeout=2), HostChecked(()))
            with self.assertRaises(Empty):
                started.get(timeout=0.08)
            session.pause(False)
            self.assertEqual(started.get(timeout=2), "127.0.0.2")
            self.assertEqual(messages.get(timeout=2), HostChecked(()))
            self.assertEqual(messages.get(timeout=2), ScanFinished("Complete"))

    def test_stop_cancels_an_in_flight_check(self):
        started, messages = threading.Event(), SimpleQueue()

        async def simulated(*_args):
            started.set()
            await asyncio.sleep(30)
            return ()

        with patch("finder.scanner.scan_host", simulated):
            session = ScanSession(options(), messages)
            self.addCleanup(session.stop)
            session.start()
            self.assertTrue(started.wait(2))
            session.stop()
            self.assertEqual(messages.get(timeout=2), ScanFinished("Stopped"))


class StorageTests(unittest.TestCase):
    def test_history_round_trip_and_limit(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "history.sqlite3"
            self.assertEqual(load_records(path), [])
            for index in range(HISTORY_LIMIT + 1):
                record = ScanRecord("2026-01-01 13:14", options(java=None), 1, index, 3, "Complete")
                save_record(path, record)
            records = load_records(path)
        self.assertEqual(len(records), HISTORY_LIMIT)
        self.assertEqual(records[0], record)
        self.assertEqual(records[-1].found, 1)

    def test_csv_preserves_unicode_and_writes_server_text_as_literals(self):
        server = ServerStatus(LOOPBACK, 25565, "Java", "1.21.11", 0, 10, 25, '= "世界, hello"')
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "servers.csv"
            export_csv(path, [server])
            with path.open(encoding="utf-8-sig", newline="") as file:
                [row] = csv.DictReader(file)
        self.assertEqual(row["Message"], "'" + server.motd)
        self.assertEqual(row["Players online"], "0")


if __name__ == "__main__":
    unittest.main()
