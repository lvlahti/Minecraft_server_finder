from contextlib import contextmanager
from base64 import b64encode
from http.client import parse_headers
import json
from pathlib import Path
import socket
from tempfile import TemporaryDirectory
from threading import Event, Thread
import unittest
from uuid import uuid4

import paramiko

from finder.operator_bridge import (
    BridgeError, connect_ssh, fetch_bans, fetch_inventory, fetch_roster, get_attributes, get_server_settings,
    manage_player, moderate_player, move_inventory,
)
from finder.operator_ssh import PASSWORD, SSHError, SSHHostKeyNeeded, SSHLogin

BRIDGE_PASSWORD = "fixture:نمونه"
SSH_PASSWORD = "test-only-password"
PLAYER = "5d652f5c-7dc5-4617-8874-c268b94db709"
OTHER_PLAYER = "fe916e36-9034-4475-b769-3e42940716cf"
WORLD = "55f60045-d30c-4458-8818-ea387e524b07"
BRIDGE_PORT = 7676


class FixtureSSHServer(paramiko.ServerInterface):
    def __init__(self) -> None:
        self.host_key = paramiko.RSAKey.generate(2048)
        self.auth_attempts = 0
        self.destinations: list[tuple[str, int]] = []
        self.requests: list[str] = []
        self.ping = 8
        self.online = True
        self.ban = None
        self.index = 0
        self.revision = str(uuid4())
        self.mode = "SURVIVAL"
        self.extra_player = False
        self.actions = []
        self.frozen_player = False
        self.frozen_ticks = False
        self.tick_rate = 20.0
        self.world_settings = {"uuid": WORLD, "name": "world", "pvp": True, "weather": "clear",
                               "difficulty": "NORMAL", "time": 1000, "keepInventory": False}
        self.attributes = {"minecraft:scale": 1.0, "minecraft:max_health": 20.0}

    def check_auth_password(self, username, password):
        self.auth_attempts += 1
        if username == "operator" and password == SSH_PASSWORD:
            return paramiko.AUTH_SUCCESSFUL
        return paramiko.AUTH_FAILED

    def check_channel_direct_tcpip_request(self, _channel, _origin, destination):
        self.destinations.append(destination)
        if destination == ("127.0.0.1", BRIDGE_PORT):
            return paramiko.OPEN_SUCCEEDED
        return paramiko.OPEN_FAILED_ADMINISTRATIVELY_PROHIBITED

    def respond(self, channel):
        with channel.makefile("rb") as incoming:
            method, path, _ = incoming.readline().decode("ascii").strip().split(" ")
            headers = parse_headers(incoming)
            length = int(headers.get("Content-Length", "0"))
            args = json.loads(incoming.read(length)) if length else {}
        self.requests.append(f"{method} {path}")
        expected = b64encode(f"finder:{BRIDGE_PASSWORD}".encode("utf-8")).decode("ascii")
        if headers["Authorization"] != f"Basic {expected}":
            channel.sendall(b"HTTP/1.1 401 Unauthorized\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
            return
        if path == "/v1/bans":
            data = {"bans": [self.ban] if self.ban else []}
        elif path == "/v1/settings":
            if method == "POST":
                setting = args["setting"]
                if setting == "freeze-ticks":
                    self.frozen_ticks = args["value"]
                elif setting == "tick-rate":
                    self.tick_rate = args["value"]
                else:
                    assert args["world"] == WORLD
                    field = "keepInventory" if setting == "keep-inventory" else setting
                    self.world_settings[field] = args["value"]
            data = {"tickRate": self.tick_rate, "frozen": self.frozen_ticks, "worlds": [self.world_settings]}
        elif path == f"/v1/attributes/{PLAYER}":
            data = {"uuid": PLAYER, "attributes": [
                {"key": key, "base": value, "effective": value, "default": 1.0 if key.endswith(":scale") else 20.0}
                for key, value in self.attributes.items()
            ]}
        elif path == "/v1/moderation" and method == "POST" and args["uuid"] == PLAYER:
            if args["action"] == "ban":
                self.ban = {"uuid": PLAYER, "name": "Miner", "reason": args["reason"]}
            if args["action"] == "unban":
                self.ban = None
            else:
                self.online = False
            data = {"uuid": PLAYER}
        elif path == "/v1/player-action" and method == "POST" and args["uuid"] == PLAYER:
            self.actions.append(args)
            if args["action"] == "gamemode":
                self.mode = args["mode"]
            elif args["action"] == "freeze":
                self.frozen_player = args["value"]
            elif args["action"] == "attribute":
                self.attributes[args["attribute"]] = args["value"]
            data = {"uuid": PLAYER}
        elif path.startswith(f"/v1/inventory/{PLAYER}"):
            if method == "POST":
                if args["revision"] != self.revision or args["from"] != self.index:
                    channel.sendall(b"HTTP/1.1 409 Conflict\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
                    return
                self.index = args["to"]
                self.revision = str(uuid4())
            data = {"uuid": PLAYER, "revision": self.revision, "slots": [
                {"section": "Hotbar", "slot": str(self.index + 1), "index": self.index,
                 "item": "minecraft:bread", "amount": 4}
            ]}
        else:
            data = {
                "server": "Purpur", "minecraft": "26.3", "maxPlayers": 20, "inventoryRead": True,
                "inventoryWrite": True, "moderation": True, "playerManagement": True, "plugins": {},
                "serverSettings": True,
                "worlds": [{"uuid": WORLD, "name": "world"}],
                "players": [{"name": "Miner", "uuid": PLAYER, "ping": self.ping, "mode": self.mode,
                             "frozen": self.frozen_player}] if self.online else [],
            }
            if self.extra_player:
                data["players"].append({"name": "Visitor", "uuid": OTHER_PLAYER, "ping": 22, "mode": "CREATIVE"})
        body = json.dumps({"protocol": 1, **data}).encode("ascii")
        response = (
            f"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n"
            f"Content-Length: {len(body)}\r\nConnection: close\r\n\r\n"
        ).encode("ascii")
        channel.sendall(response + body)


@contextmanager
def ssh_bridge_fixture():
    stub = FixtureSSHServer()
    finished = Event()
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen(2)
        listener.settimeout(0.15)
        login = SSHLogin("127.0.0.1", listener.getsockname()[1], "operator", BRIDGE_PORT, PASSWORD, secret=SSH_PASSWORD)

        def serve():
            while not finished.is_set():
                try:
                    sock, _ = listener.accept()
                except TimeoutError:
                    continue
                with paramiko.Transport(sock) as transport:
                    transport.add_server_key(stub.host_key)
                    try:
                        transport.start_server(server=stub)
                        while not finished.is_set() and transport.is_active():
                            channel = transport.accept(0.1)
                            if channel is not None:
                                with channel:
                                    channel.settimeout(3)
                                    stub.respond(channel)
                    except (EOFError, OSError, paramiko.SSHException):
                        pass

        thread = Thread(target=serve, daemon=True)
        thread.start()
        try:
            yield login, stub
        finally:
            finished.set()
            thread.join(timeout=4)


class OperatorSSHTest(unittest.TestCase):
    def test_verified_ssh_routes_only_to_the_local_bridge_and_reuses_host_key(self):
        with TemporaryDirectory() as directory, ssh_bridge_fixture() as (login, stub):
            trust = Path(directory) / "known-hosts"
            with self.assertRaises(SSHHostKeyNeeded) as first:
                connect_ssh(login, BRIDGE_PASSWORD, trust)
            self.assertEqual(stub.auth_attempts, 0)
            self.assertFalse(trust.exists())

            connection, roster = connect_ssh(login, BRIDGE_PASSWORD, trust, first.exception)
            try:
                self.assertEqual(roster.players[0].uuid, PLAYER)
                self.assertEqual(fetch_inventory(connection, PLAYER).slots[0].amount, 4)
                self.assertEqual(stub.destinations, [("127.0.0.1", BRIDGE_PORT)] * 2)
                self.assertEqual(stub.requests, ["GET /v1/players", f"GET /v1/inventory/{PLAYER}"])
                self.assertNotIn(SSH_PASSWORD, trust.read_text())
                self.assertNotIn(BRIDGE_PASSWORD, trust.read_text())
            finally:
                connection.close()

            second, _ = connect_ssh(login, BRIDGE_PASSWORD, trust)
            second.close()
            with self.assertRaisesRegex(BridgeError, "rejected the operator password"):
                connect_ssh(login, "incorrect fixture password", trust)
            self.assertEqual(stub.auth_attempts, 3)

    def test_ssh_refuses_a_changed_saved_host_key_before_signing_in(self):
        with TemporaryDirectory() as directory, ssh_bridge_fixture() as (login, stub):
            trust = Path(directory) / "known-hosts"
            saved = paramiko.HostKeys()
            saved.add(f"[{login.host}]:{login.port}", "ssh-rsa", paramiko.RSAKey.generate(2048))
            saved.save(str(trust))
            with self.assertRaisesRegex(SSHError, "key has changed"):
                connect_ssh(login, BRIDGE_PASSWORD, trust)
            self.assertEqual(stub.auth_attempts, 0)

    def test_mutations_through_ssh_use_selected_uuid_and_confirm_with_reads(self):
        with TemporaryDirectory() as directory, ssh_bridge_fixture() as (login, stub):
            trust = Path(directory) / "known-hosts"
            with self.assertRaises(SSHHostKeyNeeded) as first:
                connect_ssh(login, BRIDGE_PASSWORD, trust)
            connection, roster = connect_ssh(login, BRIDGE_PASSWORD, trust, first.exception)
            try:
                self.assertTrue(roster.inventory_write and roster.moderation)
                before = fetch_inventory(connection, PLAYER)
                after = move_inventory(connection, PLAYER, before.revision, 0, 1)
                self.assertEqual((after.slots[0].index, after.slots[0].amount), (1, 4))
                with self.assertRaisesRegex(BridgeError, "inventory changed"):
                    move_inventory(connection, PLAYER, before.revision, 0, 2)
                self.assertEqual(stub.index, 1)
                moderate_player(connection, "kick", PLAYER)
                self.assertFalse(fetch_roster(connection).players)
                stub.online = True
                moderate_player(connection, "ban", PLAYER, "دلیل آزمایشی")
                self.assertEqual(fetch_bans(connection)[0].reason, "دلیل آزمایشی")
                moderate_player(connection, "unban", PLAYER)
                self.assertEqual(fetch_bans(connection), ())
            finally:
                connection.close()

    def test_player_management_uses_uuid_world_and_typed_coordinates(self):
        with TemporaryDirectory() as directory, ssh_bridge_fixture() as (login, stub):
            trust = Path(directory) / "known-hosts"
            stub.extra_player = True
            with self.assertRaises(SSHHostKeyNeeded) as first:
                connect_ssh(login, BRIDGE_PASSWORD, trust)
            connection, roster = connect_ssh(login, BRIDGE_PASSWORD, trust, first.exception)
            try:
                self.assertTrue(roster.player_management)
                self.assertEqual(roster.worlds[0].uuid, WORLD)
                manage_player(connection, "gamemode", PLAYER, {"mode": "CREATIVE"})
                self.assertEqual(fetch_roster(connection).players[0].mode, "CREATIVE")
                manage_player(connection, "teleport-player", PLAYER, {"target": OTHER_PLAYER})
                manage_player(connection, "teleport-coordinate", PLAYER, {"world": WORLD, "x": 22.5, "y": 72, "z": -1.5})
                manage_player(connection, "heal", PLAYER, {})
                self.assertEqual(stub.actions, [
                    {"action": "gamemode", "uuid": PLAYER, "mode": "CREATIVE"},
                    {"action": "teleport-player", "uuid": PLAYER, "target": OTHER_PLAYER},
                    {"action": "teleport-coordinate", "uuid": PLAYER, "world": WORLD, "x": 22.5, "y": 72, "z": -1.5},
                    {"action": "heal", "uuid": PLAYER},
                ])
            finally:
                connection.close()

    def test_server_controls_and_player_attributes_use_the_authenticated_channel(self):
        with TemporaryDirectory() as directory, ssh_bridge_fixture() as (login, stub):
            trust = Path(directory) / "known-hosts"
            with self.assertRaises(SSHHostKeyNeeded) as first:
                connect_ssh(login, BRIDGE_PASSWORD, trust)
            connection, roster = connect_ssh(login, BRIDGE_PASSWORD, trust, first.exception)
            try:
                self.assertTrue(roster.server_settings)
                self.assertEqual(get_server_settings(connection).tick_rate, 20)
                self.assertTrue(get_server_settings(connection, {"setting": "freeze-ticks", "value": True}).frozen)
                self.assertEqual(get_server_settings(connection, {"setting": "tick-rate", "value": 25.5}).tick_rate, 25.5)
                changed = get_server_settings(connection, {"setting": "pvp", "value": False, "world": WORLD})
                self.assertFalse(changed.worlds[0].pvp)
                manage_player(connection, "freeze", PLAYER, {"value": True})
                self.assertTrue(fetch_roster(connection).players[0].frozen)
                manage_player(connection, "kill", PLAYER, {})
                self.assertEqual(stub.actions[-1], {"action": "kill", "uuid": PLAYER})
                manage_player(connection, "attribute", PLAYER, {"attribute": "minecraft:scale", "value": 1.5})
                scale = next(row for row in get_attributes(connection, PLAYER) if row.key == "minecraft:scale")
                self.assertEqual((scale.base, scale.effective, scale.default), (1.5, 1.5, 1.0))
            finally:
                connection.close()
