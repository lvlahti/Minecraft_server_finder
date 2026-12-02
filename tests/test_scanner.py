import asyncio
from contextlib import asynccontextmanager, suppress
import csv
from dataclasses import replace
import json
from pathlib import Path
from queue import Empty, SimpleQueue
import struct
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

import aiohttp

from finder.models import ScanOptions, ServerStatus
from finder.protocols import bedrock_status, java_status, read_java_status, try_status
from finder.results import PAGE_SIZE, ResultStore
from finder.scanner import ScanSession
from finder.storage import HISTORY_LIMIT, ScanRecord, export_csv, load_records, save_record
from finder.usage import working_set_bytes

LOOPBACK = "127.0.0.1"
MAGIC = bytes.fromhex("00 ff ff 00 fe fe fe fe fd fd fd fd 12 34 56 78")


def length_prefix(payload):
    size = len(payload)
    if size < 128:
        return bytes([size]) + payload
    return bytes([size % 128 + 128, size // 128]) + payload


@asynccontextmanager
async def java_fixture(favicon=None, *, players_sample=None):
    requests = []
    status = {
        "version": {"name": "1.21.11", "protocol": 774},
        "players": {"online": 0, "max": 12},
        "description": {"text": "§aLocal\n", "extra": [{"text": "世界"}, " server"]},
    }
    if favicon is not None:
        status["favicon"] = favicon
    if players_sample is not None:
        status["players"].update(online=3, sample=players_sample)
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
        self.reply_size = 0

    def connection_made(self, transport):
        self.transport = transport

    def datagram_received(self, request, sender):
        self.requests.append(request)
        if len(request) != 33 or request[0] != 1 or request[9:25] != MAGIC:
            return
        advertisement = b"MCPE;Local Bedrock;818;1.21.80;4;10;42;World;Survival;1;19132;19133;"
        timestamp = b"\0" * 8 if self.invalid else request[1:9]
        response = b"\x1c" + timestamp + (b"\0" * 8) + MAGIC + struct.pack(">H", len(advertisement))
        self.reply_size = len(response) + len(advertisement)
        self.transport.sendto(response + advertisement, sender)


def options(first=LOOPBACK, last=LOOPBACK, java="25565", bedrock="19132", timeout="300", workers="1"):
    return ScanOptions.parse(first, last, java, bedrock, timeout, workers)


class ValidationTests(unittest.TestCase):
    def test_custom_port_applies_to_selected_editions(self):
        for java, bedrock, expected in (
            ("25565", "19132", (30123, 30123)),
            ("unused", None, (30123, None)),
            (None, "unused", (None, 30123)),
        ):
            with self.subTest(java=java, bedrock=bedrock):
                config = ScanOptions.parse(LOOPBACK, LOOPBACK, java, bedrock, "1000", "1", custom_port="30123")
                self.assertEqual((config.java_port, config.bedrock_port), expected)

    def test_custom_port_requires_a_valid_port_and_an_edition(self):
        for port in ("", "0", "65536", "abc"):
            with self.subTest(port=port), self.assertRaisesRegex(ValueError, "Custom port"):
                ScanOptions.parse(LOOPBACK, LOOPBACK, "25565", None, "1000", "1", custom_port=port)
        with self.assertRaisesRegex(ValueError, "Select Java Edition, Bedrock Edition, or both"):
            ScanOptions.parse(LOOPBACK, LOOPBACK, None, None, "1000", "1", custom_port="30123")

    def test_range_is_inclusive_and_disabled_port_is_optional(self):
        config = options(first="192.168.0.255", last="192.168.1.1", bedrock=None)
        self.assertEqual(config.size, 3)
        self.assertEqual(config.java_port, 25565)
        self.assertIsNone(config.bedrock_port)

    def test_large_local_cidr_and_range(self):
        cidr = options(first="10.7.0.15/12", last="unused", workers="128", timeout="10000")
        endpoints = options(first="10.0.0.0", last="10.15.255.255")
        self.assertEqual((cidr.first, cidr.last, cidr.size), (endpoints.first, endpoints.last, 1_048_576))
        self.assertEqual((cidr.workers, cidr.timeout_ms), (128, 10_000))

    def test_public_and_mixed_range_limits(self):
        self.assertEqual(options(first="203.0.112.0/22").size, 1024)
        for cidr in ("203.0.112.0/21", "192.168.0.0/15", "172.0.0.0/8"):
            with self.subTest(cidr=cidr), self.assertRaisesRegex(ValueError, "Public ranges"):
                options(first=cidr)

    def test_invalid_settings(self):
        for fields in (
            {"first": "2001:db8::1"}, {"first": "127.0.0.2"}, {"first": "127.0.0.1/33"},
            {"first": "0.0.0.0/0"}, {"first": "10.0.0.0/255.0.0.0"},
            {"first": "224.0.0.5", "last": "224.0.0.5"}, {"java": "0"}, {"bedrock": "65536"},
            {"java": None, "bedrock": None}, {"timeout": "0"}, {"timeout": "120001"}, {"workers": "129"},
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

    async def test_session_counts_real_status_socket_bytes(self):
        store = ResultStore()
        self.addCleanup(store.close)
        body = b'{"name":"Metered Bedrock","version":"1.26.60","protocol":2230,"players":1,"maxPlayers":10}'
        async with java_fixture() as (java_port, java_requests), http_fixture(b"200 OK", body) as (bedrock_port, bedrock_requests):
            config = options(java=str(java_port), bedrock=str(bedrock_port), timeout="1000")
            session = ScanSession(config, store)
            self.addCleanup(session.stop)
            session.start()
            async with asyncio.timeout(4):
                while (progress := session.progress()).outcome is None:
                    await asyncio.sleep(0.01)
        self.assertEqual((progress.outcome, progress.checked, progress.found), ("Complete", 1, 2))
        tcp_bytes = 1 + len(java_requests[0]) + len(bedrock_requests[0])
        self.assertIn(progress.sent, (tcp_bytes, tcp_bytes + 33))
        self.assertGreater(progress.received, len(body))
        self.assertEqual({row.server.edition for row in store.page(progress.found)}, {"Java", "Bedrock"})

    async def test_session_counts_raknet_datagram_bytes(self):
        store = ResultStore()
        self.addCleanup(store.close)
        transport, fixture = await asyncio.get_running_loop().create_datagram_endpoint(
            RakNetFixture, local_addr=(LOOPBACK, 0)
        )
        self.addCleanup(transport.close)
        port = transport.get_extra_info("sockname")[1]
        session = ScanSession(options(java=None, bedrock=str(port), timeout="1000"), store)
        self.addCleanup(session.stop)
        session.start()
        async with asyncio.timeout(4):
            while (progress := session.progress()).outcome is None:
                await asyncio.sleep(0.01)
        self.assertEqual((progress.outcome, progress.found), ("Complete", 1))
        self.assertEqual((progress.sent, progress.received), (len(fixture.requests[0]), fixture.reply_size))


class SessionTests(unittest.TestCase):
    def make_session(self, config):
        store = ResultStore()
        self.addCleanup(store.close)
        session = ScanSession(config, store)
        self.addCleanup(session.stop)
        return session

    def wait_for(self, session, condition):
        deadline = time.monotonic() + 4
        while not condition(progress := session.progress()):
            self.assertLess(time.monotonic(), deadline, f"Last scan progress {progress!r}")
            time.sleep(0.01)
        return progress

    def test_pause_lets_active_check_finish_then_resumes_next_ip(self):
        started = SimpleQueue()
        release_first = threading.Event()

        async def simulated(_client, ip, _config, _traffic):
            started.put(ip)
            if ip == LOOPBACK:
                await asyncio.to_thread(release_first.wait, 3)
            return ()

        with patch("finder.scanner.scan_host", simulated):
            session = self.make_session(options(last="127.0.0.2"))
            session.start()
            self.assertEqual(started.get(timeout=2), LOOPBACK)
            session.pause(True)
            release_first.set()
            self.wait_for(session, lambda progress: progress.checked == 1)
            with self.assertRaises(Empty):
                started.get(timeout=0.08)
            session.pause(False)
            self.assertEqual(started.get(timeout=2), "127.0.0.2")
            progress = self.wait_for(session, lambda progress: progress.outcome is not None)
            self.assertEqual((progress.checked, progress.outcome), (2, "Complete"))

    def test_stop_cancels_an_in_flight_check(self):
        started = threading.Event()

        async def simulated(*_args):
            started.set()
            await asyncio.sleep(30)
            return ()

        with patch("finder.scanner.scan_host", simulated):
            session = self.make_session(options())
            session.start()
            self.assertTrue(started.wait(2))
            session.stop()
            progress = self.wait_for(session, lambda progress: progress.outcome is not None)
            self.assertEqual(progress.outcome, "Stopped")

    def test_large_range_finishes_with_constant_progress_state(self):
        config = options(first="10.2.0.0/18", bedrock=None, workers="64")

        async def simulated(*_args):
            return ()

        with patch("finder.scanner.scan_host", simulated):
            session = self.make_session(config)
            session.start()
            progress = self.wait_for(session, lambda progress: progress.outcome is not None)
        self.assertEqual((progress.checked, progress.found, progress.outcome), (config.size, 0, "Complete"))

    def test_refresh_probes_saved_endpoints_across_pages_and_keeps_unreachable_rows(self):
        store = ResultStore()
        self.addCleanup(store.close)
        original = tuple(
            ServerStatus(LOOPBACK, 26000 + index, "Java" if index % 2 == 0 else "Bedrock", "old", 1, 4, 2, "Original")
            for index in range(PAGE_SIZE + 2)
        )
        with store.writer() as db:
            store.append(db, original)
        endpoints = {(row.ip, row.port, row.edition): row for row in original}
        called = []

        async def simulated(client, ip, port, edition, timeout, traffic):
            endpoint = (ip, port, edition)
            called.append(endpoint)
            self.assertEqual(timeout, 0.3)
            status = endpoints[endpoint]
            return None if status is original[-1] else replace(status, version="new", players_online=3, motd="Updated")

        session = ScanSession(options(last="127.0.0.50"), store, refresh_count=len(original))
        with patch("finder.scanner.probe_server", simulated), patch("finder.scanner.scan_host") as scan:
            session.start()
            progress = self.wait_for(session, lambda value: value.outcome is not None)
            scan.assert_not_called()
        self.assertEqual((progress.outcome, progress.checked, progress.found),
                         ("Complete", len(original), len(original) - 1))
        self.assertEqual(called, list(endpoints))
        rows = list(store.servers(len(original), None, False))
        self.assertEqual((rows[0].version, rows[0].players_online, rows[0].motd), ("new", 3, "Updated"))
        self.assertIsInstance(rows[-1].checked_at, float)
        self.assertEqual(rows[-1], replace(original[-1], responding=False, checked_at=rows[-1].checked_at))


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
                reader = csv.DictReader(file)
                self.assertEqual(reader.fieldnames, [
                    "Address", "Edition", "Version", "Players online", "Player limit", "Ping (ms)", "Message",
                ])
                [row] = reader
        self.assertEqual(row["Message"], "'" + server.motd)
        self.assertEqual(row["Players online"], "0")

    def test_all_results_can_be_read_with_stable_bounded_pages(self):
        store = ResultStore()
        self.addCleanup(store.close)
        count = PAGE_SIZE * 2 + 7
        statuses = tuple(ServerStatus(LOOPBACK, 30000 + index, "Java", "1.21.11", index % 3, 10, index, "Test")
                         for index in range(count))
        with store.writer() as db:
            store.append(db, statuses)
            first = store.page(count, sort="players")
            store.append(db, (ServerStatus(LOOPBACK, 25565, "Java", "1.21.11", 0, 10, 0, "Later"),))
        second = store.page(count, sort="players", after=first[-1].key)
        previous = store.page(count, sort="players", reverse=True, after=second[0].key)
        self.assertEqual(len(first), PAGE_SIZE)
        self.assertEqual(first, previous[::-1])
        self.assertEqual(list(store.servers(count, "players", False)), sorted(statuses, key=lambda s: s.players_online))

    def test_cancelled_export_preserves_existing_file(self):
        cancel = threading.Event()
        cancel.set()
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "servers.csv"
            path.write_text("previous results", encoding="utf-8")
            with self.assertRaises(InterruptedError):
                export_csv(path, [], cancel)
            self.assertEqual(path.read_text(encoding="utf-8"), "previous results")

    @unittest.skipUnless(sys.platform == "win32", "Windows working set")
    def test_working_set_is_reported_by_windows(self):
        self.assertGreater(working_set_bytes(), 0)


if __name__ == "__main__":
    unittest.main()
