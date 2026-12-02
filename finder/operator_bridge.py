"""Read-only connections to an operator-installed Minecraft Finder Bridge."""

import asyncio
from dataclasses import dataclass, field
import json
from pathlib import Path
import re
from uuid import UUID

import aiohttp
from PIL import Image
from yarl import URL

from .images import MAX_PNG_BYTES, load_png
from .operator_ssh import SSHBridge, SSHHostKeyNeeded, SSHLogin
from .protocols import plain_text

KEY_PATTERN = re.compile(r"[A-Za-z0-9_-]{43}")
TEXTURE_PATTERN = re.compile(r"[0-9a-f]{32,64}")
INVENTORY_AREAS = ("Hotbar", "Inventory", "Armor", "Off Hand")


class BridgeError(ValueError):
    pass


def bridge_key(value: str) -> str:
    key = value.strip()
    if not KEY_PATTERN.fullmatch(key):
        raise BridgeError("Enter the 43-character bridge key from your server setup.")
    return key


@dataclass(frozen=True, slots=True)
class BridgeConnection:
    base: URL
    key: str = field(repr=False)
    ssh: SSHBridge | None = field(default=None, repr=False)

    @classmethod
    def parse(cls, address: str, key: str) -> "BridgeConnection":
        address = address.strip()
        try:
            url = URL(address)
            if (not url.host or url.user is not None or url.password is not None or url.raw_path not in ("", "/")
                    or "?" in address or "#" in address or any(ord(char) <= 32 for char in address)
                    or not 1 <= (url.port or 0) <= 65535):
                raise ValueError
        except (ValueError, UnicodeError):
            raise BridgeError("Enter the bridge's base URL, including its port if needed.") from None
        if url.scheme != "https" and not (url.scheme == "http" and url.raw_host == "127.0.0.1"):
            raise BridgeError("Use HTTPS or the local address http://127.0.0.1:8765.")
        return cls(url, bridge_key(key))

    def close(self) -> None:
        if self.ssh is not None:
            self.ssh.close()


@dataclass(frozen=True, slots=True)
class OperatorPlayer:
    name: str
    uuid: str
    ping: int
    texture: str | None


@dataclass(frozen=True, slots=True)
class OperatorRoster:
    server: str
    minecraft: str
    maximum: int
    inventory_read: bool
    plugins: tuple[tuple[str, str], ...]
    players: tuple[OperatorPlayer, ...]


@dataclass(frozen=True, slots=True)
class InventorySlot:
    section: str
    slot: str
    item: str
    amount: int
    name: str


async def read_body(response: aiohttp.ClientResponse, limit: int) -> bytes:
    body = bytearray()
    async for chunk in response.content.iter_chunked(16 * 1024):
        body.extend(chunk)
        if len(body) > limit:
            raise BridgeError("The response is too large.")
    return bytes(body)


async def request_http(url: URL, headers: dict[str, str], limit: int) -> tuple[int, str, bytes]:
    timeout = aiohttp.ClientTimeout(total=8)
    try:
        async with aiohttp.ClientSession(timeout=timeout, auto_decompress=False) as session:
            async with session.get(url, headers=headers, allow_redirects=False) as response:
                body = await read_body(response, limit) if response.status == 200 else b""
                return response.status, response.content_type, body
    except aiohttp.ClientSSLError:
        raise BridgeError("The HTTPS certificate is invalid for this address.") from None
    except TimeoutError:
        raise BridgeError("The bridge did not respond in time.") from None
    except (OSError, aiohttp.ClientError):
        raise BridgeError("Could not reach the bridge. Check the address and whether the bridge is running.") from None


def request_json(connection: BridgeConnection, path: str, limit: int) -> dict:
    headers = {"Authorization": f"Bearer {connection.key}", "Accept": "application/json", "Accept-Encoding": "identity"}
    if connection.ssh is not None:
        status, content_type, body = connection.ssh.get(path, headers, limit)
    else:
        status, content_type, body = asyncio.run(request_http(connection.base.with_path(path), headers, limit))
    if status == 401:
        raise BridgeError("The bridge rejected the key. Check the configured key hash.")
    if status == 403:
        raise BridgeError("The operator has disabled inventory access.")
    if status == 404 and path.startswith("/v1/inventory/"):
        raise BridgeError("The selected player has left the server.")
    if status == 503:
        raise BridgeError("The Minecraft server is busy. Try again shortly.")
    if status != 200 or content_type != "application/json":
        raise BridgeError("This address did not return a Minecraft Finder Bridge response.")
    if len(body) > limit:
        raise BridgeError("The response is too large.")
    try:
        data = json.loads(body)
    except (ValueError, RecursionError):
        raise BridgeError("The bridge returned invalid data.") from None
    if not isinstance(data, dict) or type(data.get("protocol")) is not int or data["protocol"] != 1:
        raise BridgeError("The bridge uses an unsupported protocol version.")
    return data


def connect_ssh(login: SSHLogin, key: str, trust_file: Path,
                approval: SSHHostKeyNeeded | None = None) -> tuple[BridgeConnection, OperatorRoster]:
    key = bridge_key(key)
    url = URL.build(scheme="http", host="127.0.0.1", port=login.bridge_port)
    connection = BridgeConnection(url, key, SSHBridge.open(login, trust_file, approval))
    try:
        return connection, fetch_roster(connection)
    except BaseException:
        connection.close()
        raise


def text_field(value: object, limit: int) -> str:
    result = plain_text(value, limit)
    if not result:
        raise ValueError
    return result


def number_field(value: object, minimum: int = 0) -> int:
    if type(value) is not int or not minimum <= value <= 2**31 - 1:
        raise ValueError
    return value


def fetch_roster(connection: BridgeConnection) -> OperatorRoster:
    data = request_json(connection, "/v1/players", 2 * 1024 * 1024)
    players = []
    seen = set()
    try:
        if (type(data["inventoryRead"]) is not bool or not isinstance(data["plugins"], dict)
                or not isinstance(data["players"], list)):
            raise ValueError
        for row in data["players"]:
            if not isinstance(row, dict) or not isinstance(row["uuid"], str):
                raise ValueError
            uid = str(UUID(row["uuid"]))
            if uid in seen:
                raise ValueError
            seen.add(uid)
            texture = row.get("texture")
            if not isinstance(texture, str) or not TEXTURE_PATTERN.fullmatch(texture):
                texture = None
            players.append(OperatorPlayer(text_field(row["name"], 32), uid, number_field(row["ping"]), texture))
        return OperatorRoster(
            text_field(data["server"], 64),
            text_field(data["minecraft"], 64),
            number_field(data["maxPlayers"]),
            data["inventoryRead"],
            tuple((name, text_field(data["plugins"][name], 64)) for name in ("OpenInv", "AuthMe") if name in data["plugins"]),
            tuple(sorted(players, key=lambda player: player.name.casefold())),
        )
    except (KeyError, TypeError, ValueError):
        raise BridgeError("The bridge returned an invalid player list.") from None


def fetch_inventory(connection: BridgeConnection, uuid: str) -> tuple[InventorySlot, ...]:
    player_id = str(UUID(uuid))
    data = request_json(connection, f"/v1/inventory/{player_id}", 96 * 1024)
    try:
        slots = data["slots"]
        if data["uuid"] != player_id or not isinstance(slots, list) or len(slots) > 41:
            raise ValueError
        if any(row["section"] not in INVENTORY_AREAS for row in slots):
            raise ValueError
        return tuple(InventorySlot(
            row["section"], text_field(row["slot"], 16), text_field(row["item"], 96),
            number_field(row["amount"], 1), plain_text(row.get("name"), 160),
        ) for row in slots)
    except (KeyError, TypeError, ValueError):
        raise BridgeError("The bridge returned an invalid inventory.") from None


def skin_head(png: bytes) -> Image.Image | None:
    skin = load_png(png, ((64, 64), (64, 32)))
    if skin is None:
        return None
    head = skin.crop((8, 8, 16, 16))
    head.alpha_composite(skin.crop((40, 8, 48, 16)))
    return head.resize((20, 20), Image.Resampling.NEAREST)


def fetch_heads(textures: tuple[str, ...]) -> dict[str, Image.Image | None]:
    async def load() -> dict[str, Image.Image | None]:
        results = dict.fromkeys(texture for texture in textures if TEXTURE_PATTERN.fullmatch(texture))
        limit = asyncio.Semaphore(5)
        timeout = aiohttp.ClientTimeout(total=4)
        async with aiohttp.ClientSession(timeout=timeout, auto_decompress=False,
                                         headers={"Accept-Encoding": "identity"}) as session:
            async def download(texture: str) -> None:
                async with limit:
                    url = f"https://textures.minecraft.net/texture/{texture}"
                    try:
                        async with session.get(url, allow_redirects=False) as response:
                            if response.status == 200:
                                results[texture] = skin_head(await read_body(response, MAX_PNG_BYTES))
                    except (OSError, TimeoutError, aiohttp.ClientError, BridgeError):
                        pass

            try:
                async with asyncio.timeout(8):
                    await asyncio.gather(*(download(texture) for texture in results))
            except TimeoutError:
                pass
        return results

    return asyncio.run(load())
