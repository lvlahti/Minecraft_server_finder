"""Public Minecraft server-list status probes."""

import asyncio
from contextlib import suppress
import io
import json
import re
import secrets
import socket
import struct
import time
import unicodedata
from uuid import UUID

import aiohttp

from .models import Player, PlayerList, ScanOptions, ServerStatus
from .images import inline_icon
from .usage import Traffic

MAX_STATUS_BYTES = 128 * 1024
MAX_PUBLISHED_PLAYERS = 512
RAKNET_MAGIC = bytes.fromhex("00ffff00fefefefefdfdfdfd12345678")
FORMATTING_CODE = re.compile(r"§[0-9a-fk-orx]", re.IGNORECASE)


def plain_text(value: object, limit: int) -> str:
    if not isinstance(value, str):
        return ""
    value = FORMATTING_CODE.sub("", value)
    # Keep the table and exported text on one line and discard control characters.
    value = " ".join(value.split())
    return "".join(char for char in value if unicodedata.category(char) not in {"Cc", "Cf", "Cs"})[:limit]


def chat_text(component: object, depth: int = 0) -> str:
    if depth >= 24:
        return ""
    if isinstance(component, str):
        return component
    if isinstance(component, list):
        return "".join(chat_text(item, depth + 1) for item in component)
    if isinstance(component, dict):
        text = component.get("text", component.get("fallback", component.get("translate", "")))
        return chat_text(text, depth + 1) + chat_text(component.get("extra"), depth + 1)
    return ""


def player_count(value: object) -> int | None:
    return value if type(value) is int and 0 <= value <= 2**31 - 1 else None


def published_players(sample: object, total: int | None) -> PlayerList:
    if not isinstance(sample, list):
        return PlayerList(total=total)
    players = {}
    for entry in sample:
        if not isinstance(entry, dict) or not (name := plain_text(entry.get("name"), 64)):
            continue
        identity = entry.get("id")
        try:
            player_id = UUID(identity) if isinstance(identity, str) and len(identity) <= 38 else None
        except ValueError:
            player_id = None
        if player_id is not None and not player_id.int:
            continue  # Java's anonymous profile uses the all-zero UUID.
        player = Player(name, str(player_id) if player_id else "")
        players[player] = None
        if len(players) == MAX_PUBLISHED_PLAYERS:
            break
    return PlayerList(tuple(players), total)


def varint(value: int) -> bytes:
    value &= 0xFFFFFFFF
    encoded = bytearray()
    while value > 0x7F:
        encoded.append((value & 0x7F) | 0x80)
        value >>= 7
    encoded.append(value)
    return bytes(encoded)


class VarIntReader:
    def __init__(self) -> None:
        self.value = 0
        self.shift = 0

    def add(self, byte: bytes) -> bool:
        if not byte or (self.shift == 28 and byte[0] > 0x0F):
            raise ValueError("Invalid VarInt")
        self.value |= (byte[0] & 0x7F) << self.shift
        self.shift += 7
        return byte[0] < 0x80


def read_varint(stream: io.BytesIO) -> int:
    number = VarIntReader()
    while not number.add(stream.read(1)):
        pass
    return number.value


async def read_java_status(reader: asyncio.StreamReader) -> dict:
    length = VarIntReader()
    while not length.add(await reader.readexactly(1)):
        pass
    if not 2 <= length.value <= MAX_STATUS_BYTES:
        raise ValueError("Invalid Java status packet size")

    packet = io.BytesIO(await reader.readexactly(length.value))
    if read_varint(packet) != 0:
        raise ValueError("Unexpected Java status packet ID")
    size = read_varint(packet)
    payload = packet.read()
    if size != len(payload):
        raise ValueError("Invalid Java status JSON size")
    return json_object(payload)


def json_object(payload: bytes | bytearray) -> dict:
    data = json.loads(payload.decode("utf-8"))
    if not isinstance(data, dict):
        raise ValueError("Expected a status object")
    return data


def elapsed_ms(start: float) -> int:
    return round((time.perf_counter() - start) * 1000)


async def open_java_connection(ip: str, port: int, traffic: Traffic | None):
    if traffic is None:
        return await asyncio.open_connection(ip, port)
    sock = traffic.create_socket()
    sock.setblocking(False)
    try:
        await asyncio.get_running_loop().sock_connect(sock, (ip, port))
        return await asyncio.open_connection(sock=sock)
    except BaseException:
        sock.close()
        raise


async def java_status(ip: str, port: int, traffic: Traffic | None = None, *,
                      advertised_host: str | None = None, details: bool = True) -> ServerStatus:
    address = (advertised_host or ip).encode("ascii")
    # Protocol -1 requests status regardless of the server's game version.
    handshake = b"\x00" + varint(-1) + varint(len(address)) + address + struct.pack(">HB", port, 1)
    start = time.perf_counter()
    reader, writer = await open_java_connection(ip, port, traffic)
    try:
        writer.write(varint(len(handshake)) + handshake + b"\x01\x00")
        await writer.drain()
        data = await read_java_status(reader)
        ping = elapsed_ms(start)
    finally:
        writer.close()
        with suppress(OSError):
            await writer.wait_closed()

    version = data.get("version")
    if not isinstance(version, dict) or type(version.get("protocol")) is not int:
        raise ValueError("Missing Java version information")
    if not isinstance(version.get("name"), str):
        raise ValueError("Missing Java version name")
    players = data.get("players")
    if not isinstance(players, dict):
        players = {}
    online = player_count(players.get("online"))
    return ServerStatus(
        ip, port, "Java", plain_text(version["name"], 80),
        online, player_count(players.get("max")), ping,
        plain_text(chat_text(data.get("description")), 512) if details else "",
        inline_icon(data.get("favicon")) if details else None,
        player_list=published_players(players.get("sample"), online) if details else PlayerList(total=online),
        checked_at=time.time(),
    )


async def raknet_status(ip: str, port: int, traffic: Traffic | None = None) -> ServerStatus:
    nonce = struct.pack(">Q", time.monotonic_ns() // 1_000_000)
    request = b"\x01" + nonce + RAKNET_MAGIC + secrets.token_bytes(8)
    loop = asyncio.get_running_loop()
    socket_factory = traffic.create_socket if traffic is not None else socket.socket
    with socket_factory(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.setblocking(False)
        sock.connect((ip, port))
        start = time.perf_counter()
        await loop.sock_sendall(sock, request)
        response = await loop.sock_recv(sock, 65535)
        ping = elapsed_ms(start)

    if len(response) < 35 or response[:9] != b"\x1c" + nonce or response[17:33] != RAKNET_MAGIC:
        raise ValueError("Invalid RakNet pong")
    if int.from_bytes(response[33:35], "big") != len(response) - 35:
        raise ValueError("Invalid RakNet status size")
    parts = response[35:].decode("utf-8").split(";")
    if len(parts) < 6 or parts[0] != "MCPE" or not parts[2].isascii() or not parts[2].isdecimal():
        raise ValueError("Missing Bedrock status information")
    name = plain_text(parts[1], 512)
    if not name and len(parts) > 7:
        name = plain_text(parts[7], 512)
    online = player_count(int(parts[4]))
    return ServerStatus(
        ip, port, "Bedrock", plain_text(parts[3], 80),
        online, player_count(int(parts[5])), ping, name, player_list=PlayerList(total=online), checked_at=time.time(),
    )


async def nethernet_status(client: aiohttp.ClientSession, ip: str, port: int, scheme: str) -> ServerStatus:
    start = time.perf_counter()
    async with client.get(f"{scheme}://{ip}:{port}/v1/join", allow_redirects=False) as response:
        if not 200 <= response.status < 300:
            raise ValueError("Not a NetherNet status response")
        payload = bytearray()
        async for chunk in response.content.iter_chunked(8192):
            if len(payload) + len(chunk) > MAX_STATUS_BYTES:
                raise ValueError("NetherNet status response too large")
            payload.extend(chunk)
        ping = elapsed_ms(start)

    data = json_object(payload)
    online = player_count(data.get("players"))
    maximum = player_count(data.get("maxPlayers"))
    name, version = data.get("name"), data.get("version")
    if (type(data.get("protocol")) is not int or not isinstance(name, str)
            or not isinstance(version, str) or online is None or maximum is None):
        raise ValueError("Missing NetherNet status information")
    icon = inline_icon(data.get("favicon")) or inline_icon(data.get("icon"))
    return ServerStatus(ip, port, "Bedrock", plain_text(version, 80), online, maximum, ping,
                        plain_text(name, 512), icon, player_list=PlayerList(total=online), checked_at=time.time())


async def try_status(probe, timeout: float) -> ServerStatus | None:
    try:
        async with asyncio.timeout(timeout):
            return await probe
    except (OSError, aiohttp.ClientError, asyncio.IncompleteReadError, ValueError, RecursionError):
        return None


async def try_nethernet(client: aiohttp.ClientSession, ip: str, port: int, timeout: float) -> ServerStatus | None:
    for scheme in ("http", "https"):
        status = await try_status(nethernet_status(client, ip, port, scheme), timeout)
        if status is not None:
            return status
    return None


async def bedrock_status(
    client: aiohttp.ClientSession, ip: str, port: int, timeout: float, traffic: Traffic | None = None,
) -> ServerStatus | None:
    result = None
    async with asyncio.TaskGroup() as group:
        probes = (
            group.create_task(try_nethernet(client, ip, port, timeout)),
            group.create_task(try_status(raknet_status(ip, port, traffic), timeout)),
        )
        for completed in asyncio.as_completed(probes):
            result = await completed
            if result is not None:
                for probe in probes:
                    if not probe.done():
                        probe.cancel()
                break
    return result


async def probe_server(
    client: aiohttp.ClientSession, ip: str, port: int, edition: str, timeout: float, traffic: Traffic,
) -> ServerStatus | None:
    if edition == "Java":
        return await try_status(java_status(ip, port, traffic), timeout)
    if edition == "Bedrock":
        return await bedrock_status(client, ip, port, timeout, traffic)
    return None


async def scan_host(client: aiohttp.ClientSession, ip: str, options: ScanOptions, traffic: Traffic) -> tuple[ServerStatus, ...]:
    timeout = options.timeout_ms / 1000
    tasks: list[asyncio.Task] = []
    async with asyncio.TaskGroup() as group:
        if options.java_port is not None:
            tasks.append(group.create_task(probe_server(client, ip, options.java_port, "Java", timeout, traffic)))
        if options.bedrock_port is not None:
            tasks.append(group.create_task(probe_server(client, ip, options.bedrock_port, "Bedrock", timeout, traffic)))
    return tuple(status for task in tasks if (status := task.result()) is not None)
