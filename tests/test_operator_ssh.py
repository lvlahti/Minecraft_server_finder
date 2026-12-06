from contextlib import contextmanager
from base64 import b64encode
from http.client import parse_headers
import json
from pathlib import Path
import socket
from tempfile import TemporaryDirectory
from threading import Event, Thread
import unittest
from unittest.mock import patch
from uuid import uuid4

import paramiko

from finder.operator_bridge import (
    BridgeError, authme_account, connect_ssh, fetch_bans, fetch_inventory, fetch_offline, fetch_offline_inventory,
    fetch_roster, get_attributes, get_server_settings, manage_online_players, manage_player, moderate_player,
    move_inventory, request_json, trash_inventory,
)
from finder.operator_ssh import PASSWORD, SSHError, SSHHostKeyNeeded, SSHLogin
from finder.player_status import fetch_status

BRIDGE_PASSWORD = "fixture:نمونه"
SSH_PASSWORD = "test-only-password"
PLAYER = "5d652f5c-7dc5-4617-8874-c268b94db709"
OTHER_PLAYER = "fe916e36-9034-4475-b769-3e42940716cf"
OFFLINE_PLAYER = "f087fc9a-7463-4fe8-b43d-c4645dcaa3d4"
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
        self.group_actions = []
        self.account_actions = []
        self.registered = True
        self.logged_in = True
        self.item_present = True
        self.frozen_player = False
        self.frozen_ticks = False
        self.tick_rate = 20.0
        self.whitelist_enabled = False
        self.whitelisted = {}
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
        elif path == "/v1/offline" and method == "POST":
            rows = [{"name": "Returning", "uuid": OFFLINE_PLAYER}]
            if not self.online:
                rows.insert(0, {"name": "Miner", "uuid": PLAYER})
            query = args["query"].lower()
            rows = [row for row in rows if query in row["name"].lower() or query in row["uuid"]]
            data = {"total": len(rows), "offset": 0, "players": rows}
        elif path == f"/v1/offline-inventory/{OFFLINE_PLAYER}" and method == "GET":
            data = {"uuid": OFFLINE_PLAYER, "slots": [
                {"section": "Hotbar", "slot": "1", "index": 0, "item": "minecraft:bread", "amount": 2}
            ]}
        elif path == "/v1/player-status" and method == "POST":
            action = args["action"]
            if action == "capabilities":
                data = {"protocol": 2, "status": "ready", "metrics": ["kill"], "auditAllowed": False}
            else:
                assert args["player"] == PLAYER
                data = {"protocol": 2, "uuid": PLAYER, "name": "Miner"}
                if action == "live":
                    data.update(online=True, health=20, world="world")
                else:
                    assert action == "summary"
                    data.update(found=True, stats={"kill": 3})
        elif path == "/v1/authme" and method == "POST":
            player, action = args["uuid"], args["action"]
            assert (player, args["name"]) in ((PLAYER, "Miner"), (OFFLINE_PLAYER, "Returning"))
            data = {"uuid": player}
            if action == "status":
                online = player == PLAYER and self.online
                data.update(registered=self.registered, online=online, loggedIn=online and self.logged_in)
            else:
                self.account_actions.append((action, player))
                if action == "unregister":
                    self.registered = False
                if action == "logout":
                    self.logged_in = False
                if action == "set-password":
                    assert args["password"] == "fixture-player-password"
                data["submitted"] = True
        elif path == "/v1/player-batch" and method == "POST":
            self.group_actions.append(args)
            online = {PLAYER} if self.online else set()
            if self.extra_player:
                online.add(OTHER_PLAYER)
            applied = len(online.intersection(args["players"]))
            data = {"applied": applied, "skipped": len(args["players"]) - applied}
        elif path == "/v1/settings":
            if method == "POST":
                setting = args["setting"]
                if setting == "freeze-ticks":
                    self.frozen_ticks = args["value"]
                elif setting == "tick-rate":
                    self.tick_rate = args["value"]
                elif setting == "whitelist-enabled":
                    self.whitelist_enabled = args["value"]
                elif setting == "whitelist-add":
                    self.whitelisted[OFFLINE_PLAYER] = {"uuid": OFFLINE_PLAYER, "name": args["value"]}
                elif setting == "whitelist-remove":
                    self.whitelisted.pop(args["value"])
                else:
                    assert args["world"] == WORLD
                    field = "keepInventory" if setting == "keep-inventory" else setting
                    self.world_settings[field] = args["value"]
            data = {"tickRate": self.tick_rate, "frozen": self.frozen_ticks, "worlds": [self.world_settings],
                    "whitelistEnabled": self.whitelist_enabled, "whitelistedPlayers": list(self.whitelisted.values())}
        elif path == f"/v1/attributes/{PLAYER}":
            data = {"uuid": PLAYER, "attributes": [
                {"key": key, "base": value, "effective": value, "default": 1.0 if key.endswith(":scale") else 20.0}
                for key, value in self.attributes.items()
            ]}
        elif path == "/v1/moderation" and method == "POST" and args["uuid"] in (PLAYER, OFFLINE_PLAYER):
            player = args["uuid"]
            if args["action"] == "ban":
                self.ban = {"uuid": player, "name": "Miner" if player == PLAYER else "Returning", "reason": args["reason"]}
            if args["action"] == "unban":
                self.ban = None
            elif player == PLAYER:
                self.online = False
            data = {"uuid": player}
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
                if not self.item_present or args["revision"] != self.revision or args["from"] != self.index:
                    channel.sendall(b"HTTP/1.1 409 Conflict\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
                    return
                if path.endswith("/trash"):
                    self.item_present = False
                else:
                    self.index = args["to"]
                self.revision = str(uuid4())
            data = {"uuid": PLAYER, "revision": self.revision, "slots": [
                {"section": "Hotbar", "slot": str(self.index + 1), "index": self.index,
                 "item": "minecraft:bread", "amount": 4}
            ] if self.item_present else []}
        else:
            data = {
                "server": "Purpur", "minecraft": "26.3", "maxPlayers": 20, "inventoryRead": True,
                "inventoryWrite": True, "moderation": True, "playerManagement": True,
                "plugins": {"OpenInv": "5.3.5", "AuthMe": "6.0.1"},
                "serverSettings": True,
                "offlinePlayers": True, "offlineInventory": True, "inventoryTrash": True,
                "bulkActions": True, "authMeAdmin": True,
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
    def test_offline_and_authme_actions_target_server_profiles(self):
        with TemporaryDirectory() as directory, ssh_bridge_fixture() as (login, stub):
            trust = Path(directory) / "known-hosts"
            with self.assertRaises(SSHHostKeyNeeded) as first:
                connect_ssh(login, BRIDGE_PASSWORD, trust)
            connection, roster = connect_ssh(login, BRIDGE_PASSWORD, trust, first.exception)
            try:
                self.assertTrue(roster.offline_players and roster.offline_inventory and roster.authme_admin)
                page = fetch_offline(connection, 40, "turn")
                self.assertEqual((page.offset, page.total), (0, 1))
                player = page.players[0]
                self.assertEqual(player.uuid, OFFLINE_PLAYER)
                inventory = fetch_offline_inventory(connection, player.uuid)
                self.assertIsNone(inventory.revision)
                self.assertEqual(inventory.slots[0].amount, 2)
                moderate_player(connection, "ban", player.uuid)
                self.assertEqual(fetch_bans(connection)[0].uuid, OFFLINE_PLAYER)
                moderate_player(connection, "unban", player.uuid)
                self.assertTrue(authme_account(connection, "status", player).registered)
                self.assertFalse(authme_account(connection, "status", player).online)
                self.assertIsNone(authme_account(connection, "set-password", player, "fixture-player-password"))
                self.assertIsNone(authme_account(connection, "unregister", player))
                self.assertFalse(authme_account(connection, "status", player).registered)
                self.assertEqual(stub.account_actions, [("set-password", OFFLINE_PLAYER), ("unregister", OFFLINE_PLAYER)])
            finally:
                connection.close()

    def test_trash_checks_revision_and_batch_uses_all_online_players(self):
        with TemporaryDirectory() as directory, ssh_bridge_fixture() as (login, stub):
            trust = Path(directory) / "known-hosts"
            stub.extra_player = True
            with self.assertRaises(SSHHostKeyNeeded) as first:
                connect_ssh(login, BRIDGE_PASSWORD, trust)
            connection, roster = connect_ssh(login, BRIDGE_PASSWORD, trust, first.exception)
            try:
                self.assertTrue(roster.inventory_trash and roster.bulk_actions)
                original = fetch_inventory(connection, PLAYER)
                moved = move_inventory(connection, PLAYER, original.revision, 0, 1)
                with self.assertRaisesRegex(BridgeError, "inventory changed"):
                    trash_inventory(connection, PLAYER, original.revision, 0)
                self.assertTrue(stub.item_present)
                deleted = trash_inventory(connection, PLAYER, moved.revision, 1)
                self.assertEqual(deleted.slots, ())
                self.assertNotEqual(moved.revision, deleted.revision)
                result = manage_online_players(connection, "heal", {})
                self.assertEqual((result.applied, result.skipped), (2, 0))
                self.assertEqual(stub.group_actions[-1]["players"], [PLAYER, OTHER_PLAYER])
                result = manage_online_players(connection, "teleport-player", {"target": OTHER_PLAYER})
                self.assertEqual((result.applied, result.skipped), (1, 0))
                self.assertEqual(stub.group_actions[-1]["players"], [PLAYER])
            finally:
                connection.close()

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

    def test_key_rotation_updates_only_the_verified_server(self):
        with TemporaryDirectory() as directory, ssh_bridge_fixture() as (login, stub):
            trust = Path(directory) / "known-hosts"
            saved = paramiko.HostKeys()
            older = paramiko.RSAKey.generate(2048)
            saved.add(login.host_key_name, "ssh-rsa", older)
            saved.add("unrelated.example", "ssh-rsa", older)
            saved.save(str(trust))
            with self.assertRaises(SSHHostKeyNeeded) as failure:
                connect_ssh(login, BRIDGE_PASSWORD, trust)
            self.assertEqual(failure.exception.previous, older)
            self.assertEqual(stub.auth_attempts, 0)
            connection, _ = connect_ssh(login, BRIDGE_PASSWORD, trust, failure.exception)
            connection.close()
            updated = paramiko.HostKeys(str(trust))
            self.assertTrue(updated.check(login.host_key_name, stub.host_key))
            self.assertTrue(updated.check("unrelated.example", older))

    def test_stale_openssh_key_can_be_replaced_in_finder_without_editing_openssh(self):
        with TemporaryDirectory() as directory, ssh_bridge_fixture() as (login, stub):
            store = Path(directory)
            trust = store / "finder-known-hosts"
            system = store / "openssh-known-hosts"
            old = paramiko.HostKeys()
            old.add(login.host_key_name, "ssh-rsa", paramiko.RSAKey.generate(2048))
            old.save(str(system))
            original = system.read_bytes()
            load_system = paramiko.SSHClient.load_system_host_keys
            with patch.object(paramiko.SSHClient, "load_system_host_keys", lambda client: load_system(client, str(system))):
                with self.assertRaises(SSHHostKeyNeeded) as failure:
                    connect_ssh(login, BRIDGE_PASSWORD, trust)
                self.assertEqual(stub.auth_attempts, 0)
                connection, _ = connect_ssh(login, BRIDGE_PASSWORD, trust, failure.exception)
                connection.close()
                connection, _ = connect_ssh(login, BRIDGE_PASSWORD, trust)
                connection.close()
            self.assertEqual(system.read_bytes(), original)
            self.assertEqual(stub.auth_attempts, 2)

    def test_server_cannot_receive_credentials_if_the_key_changes_after_approval(self):
        with TemporaryDirectory() as directory, ssh_bridge_fixture() as (login, stub):
            trust = Path(directory) / "known-hosts"
            with self.assertRaises(SSHHostKeyNeeded) as first:
                connect_ssh(login, BRIDGE_PASSWORD, trust)
            stub.host_key = paramiko.RSAKey.generate(2048)
            with self.assertRaisesRegex(SSHError, "changed during verification"):
                connect_ssh(login, BRIDGE_PASSWORD, trust, first.exception)
            self.assertEqual(stub.auth_attempts, 0)
            self.assertFalse(trust.exists())

    def test_whitelist_switch_and_members_use_the_authenticated_channel(self):
        with TemporaryDirectory() as directory, ssh_bridge_fixture() as (login, _stub):
            trust = Path(directory) / "known-hosts"
            with self.assertRaises(SSHHostKeyNeeded) as first:
                connect_ssh(login, BRIDGE_PASSWORD, trust)
            connection, _ = connect_ssh(login, BRIDGE_PASSWORD, trust, first.exception)
            try:
                self.assertFalse(get_server_settings(connection).whitelist_enabled)
                added = get_server_settings(connection, {"setting": "whitelist-add", "value": "Returning"})
                self.assertEqual((added.whitelisted[0].name, added.whitelisted[0].uuid), ("Returning", OFFLINE_PLAYER))
                self.assertTrue(get_server_settings(connection, {"setting": "whitelist-enabled", "value": True}).whitelist_enabled)
                removed = get_server_settings(connection, {"setting": "whitelist-remove", "value": OFFLINE_PLAYER})
                self.assertEqual(removed.whitelisted, ())
                self.assertFalse(get_server_settings(connection, {"setting": "whitelist-enabled", "value": False}).whitelist_enabled)
            finally:
                connection.close()

    def test_player_status_protocol_is_scoped_to_its_authenticated_endpoint(self):
        with TemporaryDirectory() as directory, ssh_bridge_fixture() as (login, _stub):
            trust = Path(directory) / "known-hosts"
            with self.assertRaises(SSHHostKeyNeeded) as first:
                connect_ssh(login, BRIDGE_PASSWORD, trust)
            connection, _ = connect_ssh(login, BRIDGE_PASSWORD, trust, first.exception)
            try:
                capabilities = {"action": "capabilities"}
                self.assertEqual(fetch_status(connection, capabilities)["status"], "ready")
                live = fetch_status(connection, {"action": "live", "player": PLAYER})
                self.assertEqual((live["online"], live["health"]), (True, 20))
                summary = fetch_status(connection, {"action": "summary", "player": PLAYER})
                self.assertEqual(summary["stats"], {"kill": 3})
                with self.assertRaisesRegex(BridgeError, "unsupported protocol"):
                    request_json(connection, "/v1/player-status", 4096, capabilities)
                self.assertFalse(get_server_settings(connection).whitelist_enabled)
            finally:
                connection.close()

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
