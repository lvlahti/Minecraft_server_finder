"""Work with one operator-installed Minecraft Finder Bridge."""

import asyncio
from dataclasses import dataclass, field
import json
from pathlib import Path
import re
from uuid import UUID

import aiohttp
from PIL import Image

from .images import MAX_PNG_BYTES, load_png
from .operator_ssh import SSHBridge, SSHHostKeyNeeded, SSHLogin
from .protocols import plain_text

KEY_PATTERN = re.compile(r"[A-Za-z0-9_-]{43}")
TEXTURE_PATTERN = re.compile(r"[0-9a-f]{32,64}")
ARMOR_INDEX = {"Feet": 36, "Legs": 37, "Chest": 38, "Head": 39}


class BridgeError(ValueError):
    def __init__(self, message: str, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status


def bridge_key(value: str) -> str:
    key = value.strip()
    if not KEY_PATTERN.fullmatch(key):
        raise BridgeError("Enter the 43-character bridge key from your server setup.")
    return key


@dataclass(frozen=True, slots=True)
class BridgeConnection:
    key: str = field(repr=False)
    ssh: SSHBridge = field(repr=False)

    def close(self) -> None:
        self.ssh.close()


@dataclass(frozen=True, slots=True)
class OperatorPlayer:
    name: str
    uuid: str
    ping: int
    texture: str | None
    mode: str = ""


@dataclass(frozen=True, slots=True)
class OperatorWorld:
    uuid: str
    name: str


@dataclass(frozen=True, slots=True)
class OperatorRoster:
    server: str
    minecraft: str
    maximum: int
    inventory_read: bool
    plugins: tuple[tuple[str, str], ...]
    players: tuple[OperatorPlayer, ...]
    inventory_write: bool = False
    moderation: bool = False
    player_management: bool = False
    worlds: tuple[OperatorWorld, ...] = ()


@dataclass(frozen=True, slots=True)
class OperatorBan:
    uuid: str
    name: str
    reason: str
    expires: str


@dataclass(frozen=True, slots=True)
class InventorySlot:
    section: str
    slot: str
    item: str
    amount: int
    name: str
    index: int


@dataclass(frozen=True, slots=True)
class InventorySnapshot:
    slots: tuple[InventorySlot, ...]
    revision: str | None


async def read_body(response: aiohttp.ClientResponse, limit: int) -> bytes:
    body = bytearray()
    async for chunk in response.content.iter_chunked(16 * 1024):
        body.extend(chunk)
        if len(body) > limit:
            raise BridgeError("The response is too large.")
    return bytes(body)


def request_json(connection: BridgeConnection, path: str, limit: int, payload: dict | None = None) -> dict:
    headers = {"Authorization": f"Bearer {connection.key}", "Accept": "application/json", "Accept-Encoding": "identity"}
    method, request_body = "GET", b""
    if payload is not None:
        method = "POST"
        request_body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        headers.update({"Content-Type": "application/json", "Content-Length": str(len(request_body))})
    status, content_type, body = connection.ssh.request(method, path, headers, request_body, limit)
    if status == 401:
        raise BridgeError("The bridge rejected the key. Check the configured key hash.", status)
    if status == 403:
        raise BridgeError("This operation is disabled in the server's Bridge settings.", status)
    if status == 404 and path.startswith("/v1/inventory/"):
        raise BridgeError("The selected player has left the server.", status)
    if status == 404 and path in ("/v1/moderation", "/v1/player-action"):
        raise BridgeError("The selected player, world, or ban is no longer available.", status)
    if status == 409:
        message = "The inventory changed before your move." if path.endswith("/move") else "The server rejected that action."
        raise BridgeError(message, status)
    if status == 422:
        raise BridgeError("That item does not fit the destination slot.", status)
    if status == 400:
        raise BridgeError("The bridge rejected the request. Check the selected action.", status)
    if status == 503:
        raise BridgeError("The Minecraft server is busy. Try again shortly.", status)
    if status != 200 or content_type != "application/json":
        raise BridgeError("This address did not return a Minecraft Finder Bridge response.", status)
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
    connection = BridgeConnection(key, SSHBridge.open(login, trust_file, approval))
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
            players.append(OperatorPlayer(text_field(row["name"], 32), uid, number_field(row["ping"]), texture,
                                          plain_text(row.get("mode"), 12)))
        worlds = data.get("worlds", [])
        if not isinstance(worlds, list):
            raise ValueError
        return OperatorRoster(
            text_field(data["server"], 64),
            text_field(data["minecraft"], 64),
            number_field(data["maxPlayers"]),
            data["inventoryRead"],
            tuple((name, text_field(data["plugins"][name], 64)) for name in ("OpenInv", "AuthMe") if name in data["plugins"]),
            tuple(sorted(players, key=lambda player: player.name.casefold())),
            data.get("inventoryWrite") is True,
            data.get("moderation") is True,
            data.get("playerManagement") is True,
            tuple(OperatorWorld(str(UUID(world["uuid"])), text_field(world["name"], 80)) for world in worlds),
        )
    except (KeyError, TypeError, ValueError, AttributeError):
        raise BridgeError("The bridge returned an invalid player list.") from None


def inventory_snapshot(data: dict, player_id: str) -> InventorySnapshot:
    try:
        slots = data["slots"]
        if data["uuid"] != player_id or not isinstance(slots, list) or len(slots) > 41:
            raise ValueError
        revision = str(UUID(data["revision"])) if data.get("revision") else None
        occupied = {}
        for row in slots:
            section = row["section"]
            slot = text_field(row["slot"], 16)
            if section in ("Hotbar", "Inventory"):
                index = int(slot) - 1
                expected = range(0, 9) if section == "Hotbar" else range(9, 36)
                if index not in expected:
                    raise ValueError
            elif section == "Armor":
                index = ARMOR_INDEX[slot]
            elif section == "Off Hand":
                index = 40
            else:
                raise ValueError
            if index in occupied or ("index" in row and number_field(row["index"]) != index):
                raise ValueError
            occupied[index] = InventorySlot(section, slot, text_field(row["item"], 128),
                                            number_field(row["amount"], 1), plain_text(row.get("name"), 160), index)
        return InventorySnapshot(tuple(occupied.values()), revision)
    except (KeyError, TypeError, ValueError, AttributeError):
        raise BridgeError("The bridge returned an invalid inventory.") from None


def fetch_inventory(connection: BridgeConnection, uuid: str) -> InventorySnapshot:
    player_id = str(UUID(uuid))
    data = request_json(connection, f"/v1/inventory/{player_id}", 96 * 1024)
    return inventory_snapshot(data, player_id)


def move_inventory(connection: BridgeConnection, uuid: str, revision: str, source: int, target: int) -> InventorySnapshot:
    player_id = str(UUID(uuid))
    payload = {"revision": str(UUID(revision)), "from": source, "to": target}
    data = request_json(connection, f"/v1/inventory/{player_id}/move", 96 * 1024, payload)
    return inventory_snapshot(data, player_id)


def fetch_bans(connection: BridgeConnection) -> tuple[OperatorBan, ...]:
    data = request_json(connection, "/v1/bans", 2 * 1024 * 1024)
    try:
        if not isinstance(data["bans"], list):
            raise ValueError
        entries = {}
        for row in data["bans"]:
            player_id = str(UUID(row["uuid"]))
            entries[player_id] = OperatorBan(player_id, plain_text(row.get("name"), 32) or player_id,
                                             plain_text(row.get("reason"), 240), plain_text(row.get("expires"), 40))
        return tuple(sorted(entries.values(), key=lambda entry: entry.name.casefold()))
    except (KeyError, TypeError, ValueError, AttributeError):
        raise BridgeError("The bridge returned an invalid ban list.") from None


def moderate_player(connection: BridgeConnection, action: str, uuid: str, reason: str = "") -> None:
    send_player_action(connection, "/v1/moderation", uuid, {"action": action, "reason": plain_text(reason, 200)})


def manage_player(connection: BridgeConnection, action: str, uuid: str, options: dict) -> None:
    send_player_action(connection, "/v1/player-action", uuid, {"action": action, **options})


def send_player_action(connection: BridgeConnection, route: str, uuid: str, options: dict) -> None:
    player_id = str(UUID(uuid))
    reply = request_json(connection, route, 2048, {**options, "uuid": player_id})
    if reply.get("uuid") != player_id:
        raise BridgeError("The bridge returned an invalid player action response.")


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
