"""Read operator-provided settings and check one selected Minecraft endpoint."""

import asyncio
from ipaddress import ip_address
from pathlib import Path
import re
import secrets
import socket
import struct

import aiohttp
from dns import resolver
from dns.exception import DNSException

from .models import AuthMode, DEFAULT_JAVA_PORT, Endpoint, Player, PlayerList, ServerStatus
from .protocols import MAX_PUBLISHED_PLAYERS, bedrock_status, java_status, plain_text, player_count, try_status

STATUS_TIMEOUT = 4.0
MAX_PROPERTIES_BYTES = 256 * 1024
ONLINE_MODE = re.compile(r"online-mode(?:[ \t]*[=:][ \t]*|[ \t]+)(.*)")
QUERY_HEADER = b"splitnum\x00\x80\x00"
QUERY_PLAYERS = b"\x00\x01player_\x00\x00"


def read_auth_mode(path: Path, edition: str) -> AuthMode:
    try:
        with path.open("rb") as stream:
            data = stream.read(MAX_PROPERTIES_BYTES + 1)
    except OSError:
        return AuthMode.ERROR
    if len(data) > MAX_PROPERTIES_BYTES:
        return AuthMode.ERROR

    values = set()
    continued = False
    for raw in data.removeprefix(b"\xef\xbb\xbf").decode("latin-1").splitlines():
        line = raw.lstrip()
        if not continued and line and line[0] not in "#!":
            # Escaped property names may override the plain setting.
            if "\\" in re.split(r"[\s=:]", line, maxsplit=1)[0]:
                return AuthMode.UNKNOWN
            if match := ONLINE_MODE.fullmatch(line):
                values.add(match[1].lower())
        continued = bool(line) and line[0] not in "#!" and (len(line) - len(line.rstrip("\\"))) % 2 == 1
    if values == {"true"}:
        return AuthMode.ONLINE
    if values == {"false"} and edition == "Java":
        return AuthMode.OFFLINE
    return AuthMode.UNKNOWN


def java_destination(endpoint: Endpoint) -> tuple[str, int]:
    host, port = endpoint.host, endpoint.port
    if port != DEFAULT_JAVA_PORT:
        return host, port
    try:
        ip_address(host)
    except ValueError:
        try:
            records = resolver.resolve(f"_minecraft._tcp.{host.rstrip('.')}.", "SRV", lifetime=2.0)
            record = min(records, key=lambda answer: answer.priority)
            if record.target.to_text() != "." and 1 <= record.port <= 65535:
                return record.target.to_text(omit_final_dot=True), record.port
        except (DNSException, OSError, ValueError):
            pass
    return host, port


async def endpoint_status(endpoint: Endpoint, timeout: float, *, details: bool) -> ServerStatus | None:
    if endpoint.edition == "Java":
        host, port = await asyncio.to_thread(java_destination, endpoint)
        return await try_status(java_status(host, port, advertised_host=endpoint.host, details=details), timeout)
    async with aiohttp.ClientSession(
        connector=aiohttp.TCPConnector(force_close=True, family=socket.AF_INET, limit=1),
        cookie_jar=aiohttp.DummyCookieJar(), auto_decompress=False,
        headers={"Accept": "application/json", "Accept-Encoding": "identity"},
    ) as client:
        return await bedrock_status(client, endpoint.host, endpoint.port, timeout)


def check_status(endpoint: Endpoint, *, details: bool = True) -> ServerStatus | None:
    return asyncio.run(endpoint_status(endpoint, STATUS_TIMEOUT, details=details),
                       loop_factory=asyncio.SelectorEventLoop)


def parse_query_players(payload: bytes) -> PlayerList:
    if not payload.startswith(QUERY_HEADER):
        raise ValueError("Unsupported Query response.")
    fields, separator, names = payload[len(QUERY_HEADER):].partition(QUERY_PLAYERS)
    if not separator or not names.endswith(b"\x00"):
        raise ValueError("Missing Query player section.")
    pairs = fields.split(b"\x00")
    total = None
    for key, value in zip(pairs[::2], pairs[1::2]):
        if key == b"numplayers" and value.isdigit() and len(value) <= 10:
            total = player_count(int(value))
    players = {}
    for value in names.split(b"\x00"):
        if name := plain_text(value.decode("utf-8", errors="replace"), 64):
            players[Player(name)] = None
            if len(players) == MAX_PUBLISHED_PLAYERS:
                break
    return PlayerList(tuple(players), total, "Query")


async def java_query_players(host: str, port: int, timeout: float) -> PlayerList:
    nonce = secrets.randbits(32) & 0x0F0F0F0F
    session = struct.pack(">I", nonce)
    event_loop = asyncio.get_running_loop()
    async with asyncio.timeout(timeout):
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.setblocking(False)
            await event_loop.sock_connect(sock, (host, port))
            await event_loop.sock_sendall(sock, b"\xfe\xfd\x09" + session)
            challenge = await event_loop.sock_recv(sock, 65535)
            if not challenge.startswith(b"\x09" + session) or not re.fullmatch(rb"-?[0-9]{1,10}\x00", challenge[5:]):
                raise ValueError("Invalid Query challenge.")
            token = struct.pack(">i", int(challenge[5:-1]))
            await event_loop.sock_sendall(sock, b"\xfe\xfd\x00" + session + token + b"\x00" * 4)
            response = await event_loop.sock_recv(sock, 65535)
    if not response.startswith(b"\x00" + session):
        raise ValueError("Invalid Query response.")
    return parse_query_players(response[5:])


def check_java_query(endpoint: Endpoint, port: int) -> PlayerList:
    return asyncio.run(java_query_players(endpoint.host, port, STATUS_TIMEOUT),
                       loop_factory=asyncio.SelectorEventLoop)
