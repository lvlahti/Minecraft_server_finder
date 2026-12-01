import asyncio
from pathlib import Path
import struct
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from dns.name import from_text

from finder.inspection import endpoint_status, java_destination, java_query_players, read_auth_mode
from finder.models import AuthMode, Endpoint, Player, PlayerList
from finder.protocols import published_players
from finder.results import ResultStore
from test_scanner import LOOPBACK, java_fixture

UUID = "525054a6-8886-4765-a239-4673a846aefd"
PLAYER_SAMPLE = [
    {"name": "Alpha", "id": UUID},
    {"name": "Beta", "id": "malformed"},
    {"name": "Anonymous Player", "id": "00000000-0000-0000-0000-000000000000"},
    {"name": "Alpha", "id": UUID},
]


class AuthModeTests(unittest.TestCase):
    def test_reads_only_explicit_settings(self):
        cases = (
            (b"# header\nonline-mode=true\n", "Java", AuthMode.ONLINE),
            (b"online-mode : false\n", "Java", AuthMode.OFFLINE),
            (b"online-mode=false\n", "Bedrock", AuthMode.UNKNOWN),
            (b"online-mode=true\n", "Bedrock", AuthMode.ONLINE),
            (b"# online-mode=true\n", "Java", AuthMode.UNKNOWN),
            (b"online-mode=true \n", "Java", AuthMode.UNKNOWN),
            (b"online-mode=false\nonline-mode=true\n", "Java", AuthMode.UNKNOWN),
            (b"motd=part\\\nonline-mode=false\n", "Java", AuthMode.UNKNOWN),
            (b"online-mode=true\n\\u006fnline-mode=false\n", "Java", AuthMode.UNKNOWN),
        )
        with TemporaryDirectory() as folder:
            path = Path(folder) / "server.properties"
            self.assertEqual(read_auth_mode(path, "Java"), AuthMode.ERROR)
            for contents, edition, expected in cases:
                with self.subTest(contents=contents, edition=edition):
                    path.write_bytes(contents)
                    self.assertEqual(read_auth_mode(path, edition), expected)


class QueryFixture(asyncio.DatagramProtocol):
    def __init__(self):
        self.received = []

    def connection_made(self, transport):
        self.transport = transport

    def datagram_received(self, data, address):
        self.received.append(data)
        nonce = data[3:7]
        if data[:3] == b"\xfe\xfd\x09" and len(data) == 7:
            self.transport.sendto(b"\x09" + nonce + b"42\x00", address)
        elif data == b"\xfe\xfd\x00" + nonce + struct.pack(">i", 42) + b"\x00" * 4:
            message = b"\x00" + nonce + (
                b"splitnum\x00\x80\x00hostname\x00Local\x00numplayers\x003\x00"
                b"\x00\x01player_\x00\x00Aster\x00Birch\x00\x00"
            )
            self.transport.sendto(message, address)


class PlayerListTests(unittest.IsolatedAsyncioTestCase):
    async def test_java_status_publishes_a_sample_and_storage_retains_source(self):
        expected = PlayerList((Player("Alpha", UUID), Player("Beta")), 3)
        self.assertEqual(published_players(PLAYER_SAMPLE, 3), expected)
        async with java_fixture(players_sample=PLAYER_SAMPLE) as (port, _):
            server = await endpoint_status(Endpoint(LOOPBACK, port, "Java"), 1, details=True)
            health = await endpoint_status(Endpoint(LOOPBACK, port, "Java"), 1, details=False)
        self.assertEqual(server.player_list, expected)
        self.assertEqual(health.player_list, PlayerList(total=3))

        store = ResultStore()
        self.addCleanup(store.close)
        with store.writer() as db:
            store.append(db, (server,))
        self.assertEqual(store.page(1)[0].server.auth_mode, AuthMode.NOT_CHECKED)
        store.set_auth_mode(1, AuthMode.ONLINE)
        sample = PlayerList((Player("Aster"),), 5, "Query")
        store.set_player_list(1, sample)
        current = store.page(1)[0].server
        self.assertEqual((current.players_online, current.player_list), (3, sample))
        with store.writer() as db:
            store.update_status(db, 1, server)
        current = store.page(1)[0].server
        self.assertEqual((current.auth_mode, current.player_list), (AuthMode.ONLINE, expected))

    async def test_query_requests_the_selected_port_and_keeps_uuids_unset(self):
        loop = asyncio.get_running_loop()
        transport, fixture = await loop.create_datagram_endpoint(QueryFixture, local_addr=(LOOPBACK, 0))
        try:
            _, port = transport.get_extra_info("sockname")
            sample = await java_query_players(LOOPBACK, port, 1)
            self.assertEqual(sample, PlayerList((Player("Aster"), Player("Birch")), 3, "Query"))
            self.assertEqual(len(fixture.received), 2)
        finally:
            transport.close()


class JavaDestinationTests(unittest.TestCase):
    def test_java_default_port_supports_srv_for_saved_hostname(self):
        answer = SimpleNamespace(target=from_text("node.example.test."), port=25580, priority=0)
        with patch("finder.inspection.resolver.resolve", return_value=[answer]) as resolve:
            self.assertEqual(java_destination(Endpoint("play.example.test", 25565, "Java")),
                             ("node.example.test", 25580))
            self.assertEqual(java_destination(Endpoint("play.example.test", 25570, "Java")),
                             ("play.example.test", 25570))
        resolve.assert_called_once_with("_minecraft._tcp.play.example.test.", "SRV", lifetime=2.0)
