from contextlib import contextmanager
from http.client import parse_headers
import json
from pathlib import Path
import socket
from tempfile import TemporaryDirectory
from threading import Event, Thread
import unittest

import paramiko

from finder.operator_bridge import BridgeError, connect_ssh, fetch_inventory
from finder.operator_ssh import PASSWORD, SSHError, SSHHostKeyNeeded, SSHLogin

BRIDGE_KEY = "t" * 43
SSH_PASSWORD = "test-only-password"
PLAYER = "5d652f5c-7dc5-4617-8874-c268b94db709"
BRIDGE_PORT = 7676


class FixtureSSHServer(paramiko.ServerInterface):
    def __init__(self) -> None:
        self.host_key = paramiko.RSAKey.generate(2048)
        self.auth_attempts = 0
        self.destinations: list[tuple[str, int]] = []
        self.requests: list[str] = []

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
        self.requests.append(f"{method} {path}")
        if headers["Authorization"] != f"Bearer {BRIDGE_KEY}":
            channel.sendall(b"HTTP/1.1 401 Unauthorized\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
            return
        if path == f"/v1/inventory/{PLAYER}":
            data = {"uuid": PLAYER, "slots": [{"section": "Hotbar", "slot": "1", "item": "minecraft:bread", "amount": 4}]}
        else:
            data = {
                "server": "Purpur", "minecraft": "26.3", "maxPlayers": 20, "inventoryRead": True,
                "plugins": {}, "players": [{"name": "Miner", "uuid": PLAYER, "ping": 8}],
            }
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
                connect_ssh(login, BRIDGE_KEY, trust)
            self.assertEqual(stub.auth_attempts, 0)
            self.assertFalse(trust.exists())

            connection, roster = connect_ssh(login, BRIDGE_KEY, trust, first.exception)
            try:
                self.assertEqual(roster.players[0].uuid, PLAYER)
                self.assertEqual(fetch_inventory(connection, PLAYER)[0].amount, 4)
                self.assertEqual(stub.destinations, [("127.0.0.1", BRIDGE_PORT)] * 2)
                self.assertEqual(stub.requests, ["GET /v1/players", f"GET /v1/inventory/{PLAYER}"])
                self.assertNotIn(SSH_PASSWORD, trust.read_text())
                self.assertNotIn(BRIDGE_KEY, trust.read_text())
            finally:
                connection.close()

            second, _ = connect_ssh(login, BRIDGE_KEY, trust)
            second.close()
            with self.assertRaisesRegex(BridgeError, "rejected the key"):
                connect_ssh(login, "a" * 43, trust)
            self.assertEqual(stub.auth_attempts, 3)

    def test_ssh_refuses_a_changed_saved_host_key_before_signing_in(self):
        with TemporaryDirectory() as directory, ssh_bridge_fixture() as (login, stub):
            trust = Path(directory) / "known-hosts"
            saved = paramiko.HostKeys()
            saved.add(f"[{login.host}]:{login.port}", "ssh-rsa", paramiko.RSAKey.generate(2048))
            saved.save(str(trust))
            with self.assertRaisesRegex(SSHError, "key has changed"):
                connect_ssh(login, BRIDGE_KEY, trust)
            self.assertEqual(stub.auth_attempts, 0)
