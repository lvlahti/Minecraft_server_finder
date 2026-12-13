"""Work with one operator-installed Minecraft Finder Bridge."""

import asyncio
import base64
from dataclasses import dataclass, field
import json
from math import isfinite
from pathlib import Path
import re
from uuid import UUID

import aiohttp
from PIL import Image

from .images import MAX_PNG_BYTES, load_png
from .moderation_text import FormattedReason, normalized_reason
from .operator_ssh import SSHBridge, SSHError, SSHHostKeyNeeded, SSHLogin
from .protocols import plain_text

TEXTURE_PATTERN = re.compile(r"[0-9a-f]{32,64}")
ARMOR_INDEX = {"Feet": 36, "Legs": 37, "Chest": 38, "Head": 39}
OFFLINE_PAGE_SIZE = 40
BATCH_SIZE = 8


class BridgeError(ValueError):
    def __init__(self, message: str, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status


class BridgeLoginError(BridgeError):
    """The Bridge login failed after successful SSH authentication."""


ERROR_MESSAGES = {
    "map-chunk-unavailable": "This map chunk is unavailable. Select explored terrain or try again.",
    "map-no-surface": "No safe surface was found here. Choose another point or enter a Y coordinate.",
    "map-height": "The Y coordinate is outside the usable height of this world.",
    "map-border": "This destination is outside the world border.",
    "already-jailed": "The selected player is already jailed.",
    "ambiguous-profile": "Multiple UUIDs use this name. Review the Offline list and remove the old profile from that list.",
    "authme-api": "AuthMe could not complete the request. Check that AuthMe and its database are available.",
    "entity-save": "Bridge could not save the entity snapshots on the server.",
    "mob-save": "Bridge could not save the mob attribute settings on the server.",
    "mob-value": "Enter a valid base value. Health must be at least 1 and scale must be 0.0625–16.",
    "wg-world": "WorldGuard protection is unavailable in that world.",
    "wg-region": "That WorldGuard region no longer exists.",
    "wg-id": "Enter a valid WorldGuard region ID.",
    "wg-conflict": "That region ID already exists or its region is unavailable.",
    "wg-parent": "WorldGuard rejected circular inheritance.",
    "wg-member": "Enter a valid player or group identifier.",
    "wg-save": "WorldGuard could not save its region data.",
    "wg-flag-value": "WorldGuard rejected the flag value or group. Check its format.",
    "world-selection": "Enter valid coordinates and world heights. Polygon edges must not cross.",
    "we-volume": "The operation exceeds the effective WorldEdit block limit.",
    "we-input": "WorldEdit rejected the block pattern, mask, or operation parameters.",
    "we-cuboid": "Stack and Move require a rectangular selection.",
    "we-bounds": "The selection or destination is outside the world's boundaries.",
    "we-clipboard": "Copy a selection or load a schematic first.",
    "we-history": "There are no edits in this history direction.",
    "we-file": "WorldEdit could not read or write that schematic.",
    "we-file-name": "Use a simple schematic filename without folders.",
    "we-file-exists": "A schematic with the same name already exists.",
    "essentials-api": "EssentialsX could not complete the request. Check the server log.",
    "essentials-disabled": "EssentialsX support is unavailable on this server.",
    "essentials-profile": "EssentialsX could not find this UUID in its player records.",
    "essentials-spawn": "EssentialsX Spawn must be installed to change its default spawn.",
    "home-unavailable": "The selected home is unavailable or its world is unloaded.",
    "jail-command": "The EssentialsX jail command is unavailable.",
    "jail-changed": "The jail state changed or EssentialsX rejected the action. Refresh the list.",
    "inventory-clear": "The server could not complete the inventory clear. Refresh to see the current contents.",
    "jail-unavailable": "The selected jail is unavailable or its world is unloaded.",
    "location-exists": "That name already exists on the server.",
    "location-missing": "That warp or jail was already removed. Refresh the list.",
    "location-delete-rejected": "EssentialsX did not delete the selected warp or jail.",
    "location-delete-unavailable": "The EssentialsX delete command is unavailable.",
    "location-name": "Use 1–64 letters, numbers, underscores, or hyphens for the name.",
    "luckperms-cycle": "That parent would create a circular group inheritance.",
    "luckperms-default": "LuckPerms uses the default group for new players.",
    "luckperms-exists": "A matching LuckPerms entry already exists.",
    "luckperms-name": "Enter a name using letters, numbers, periods, underscores, or hyphens.",
    "luckperms-node": "LuckPerms rejected the permission node or its context.",
    "luckperms-primary-policy": "The server's primary-group policy selected another group. Check the player's groups and their weights.",
    "luckperms-stale-node": "The selected LuckPerms node changed. Refresh before editing.",
    "luckperms-stale-role": "The player's role changed. Refresh before assigning a role.",
    "luckperms-storage": "LuckPerms storage did not confirm the request. Refresh to verify the current state.",
    "luckperms-target": "That LuckPerms group or track is unavailable.",
    "luckperms-user": "LuckPerms could not find that player.",
    "login-changed": "The player's AuthMe login status changed. Refresh and try again.",
    "plugin-config": "Bridge could not read or save the plugin configuration.",
    "plugin-config-changed": "The configuration changed on the server. Refresh before saving again.",
    "plugin-reload": "The plugin could not accept its reload command.",
    "profile-changed": "The selected profile no longer matches this account. Refresh the list.",
    "profile-online": "This player is online. Wait until they leave to remove them from Offline.",
    "profile-save": "Bridge could not save the Offline player list on the server.",
    "warp-unavailable": "The selected warp is unavailable or its world is unloaded.",
    "world-unavailable": "The selected world is no longer available.",
}


def operator_password(value: str) -> str:
    password = value.strip()
    if not 1 <= len(password) <= 128 or any(ord(c) < 32 or 127 <= ord(c) <= 159 for c in password):
        raise BridgeError("Enter the operator password configured on your server.")
    return password


@dataclass(frozen=True, slots=True)
class BridgeConnection:
    password: str = field(repr=False)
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
    frozen: bool = False
    last_login: str = ""
    role: str = ""
    play_ticks: int | None = None
    remaining_millis: int | None = None
    op: bool = False
    jailed: bool = False
    banned: bool | None = None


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
    server_settings: bool = False
    offline_players: bool = False
    offline_inventory: bool = False
    inventory_trash: bool = False
    bulk_actions: bool = False
    authme_admin: bool = False
    offline_archive: bool = False
    extended_actions: bool = False
    essentials: bool = False
    entity_controls: bool = False
    plugin_controls: bool = False
    inventory_clear: bool = False
    luckperms_admin: bool = False
    jail_admin: bool = False
    time_limit_admin: bool = False
    server_profile: bool = False
    player_status: bool = False
    world_guard: bool = False
    world_edit: bool = False
    managed_items: bool = False
    item_customization: bool = False
    config_plugins: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class OfflinePlayer:
    name: str
    uuid: str
    last_login: str = ""
    role: str = ""
    play_ticks: int | None = None
    remaining_millis: int | None = None
    op: bool = False
    jailed: bool = False
    banned: bool = False


@dataclass(frozen=True, slots=True)
class OfflinePage:
    offset: int
    total: int
    players: tuple[OfflinePlayer, ...]


@dataclass(frozen=True, slots=True)
class AuthMeStatus:
    registered: bool
    online: bool
    logged_in: bool


@dataclass(frozen=True, slots=True)
class BatchResult:
    applied: int
    skipped: int
    unconfirmed: int = 0
    unsent: int = 0
    issue: str = ""

    def summary(self, action: str, result: str = "applied") -> str:
        counts = f"{self.applied:,} {result}, {self.skipped:,} skipped"
        if self.issue:
            counts += f", {self.unconfirmed:,} unconfirmed, {self.unsent:,} unsent. {self.issue}"
        return f"{action} · {counts}"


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


@dataclass(frozen=True, slots=True)
class WorldPoint:
    world: str
    world_name: str
    x: float
    y: float
    z: float

    def coordinates(self) -> dict:
        return {"world": self.world, "x": self.x, "y": self.y, "z": self.z}


@dataclass(frozen=True, slots=True)
class WorldSettings:
    uuid: str
    name: str
    pvp: bool
    weather: str
    difficulty: str
    time: int
    keep_inventory: bool
    spawn: WorldPoint | None = None


@dataclass(frozen=True, slots=True)
class ServerSettings:
    tick_rate: float
    frozen: bool
    worlds: tuple[WorldSettings, ...]
    whitelist_enabled: bool | None = None
    whitelisted: tuple[OfflinePlayer, ...] = ()
    default_game_mode: str = ""
    configured_view_distance: int | None = None
    configured_max_players: int | None = None
    allow_cracked: bool | None = None
    live_view_distance: int | None = None
    live_max_players: int | None = None
    live_allow_cracked: bool | None = None
    startup_properties: tuple[dict, ...] = ()


@dataclass(frozen=True, slots=True)
class PlayerAttribute:
    key: str
    base: float
    effective: float
    default: float


async def read_body(response: aiohttp.ClientResponse, limit: int) -> bytes:
    body = bytearray()
    async for chunk in response.content.iter_chunked(16 * 1024):
        body.extend(chunk)
        if len(body) > limit:
            raise BridgeError("The response is too large.")
    return bytes(body)


def request_json(connection: BridgeConnection, path: str, limit: int, payload: dict | None = None,
                 *, protocol: int = 1) -> dict:
    credentials = base64.b64encode(f"finder:{connection.password}".encode("utf-8")).decode("ascii")
    headers = {"Authorization": f"Basic {credentials}", "Accept": "application/json", "Accept-Encoding": "identity"}
    method, request_body = "GET", b""
    if payload is not None:
        method = "POST"
        request_body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        headers.update({"Content-Type": "application/json", "Content-Length": str(len(request_body))})
    status, content_type, body = connection.ssh.request(method, path, headers, request_body, limit)
    if status != 200 and content_type == "application/json" and len(body) <= 512:
        try:
            error = json.loads(body)
        except (ValueError, RecursionError):
            error = None
        if isinstance(error, dict) and isinstance(code := error.get("error"), str) and code in ERROR_MESSAGES:
            raise BridgeError(ERROR_MESSAGES[code], status)
    if status == 401:
        raise BridgeError("SSH connected. Bridge rejected the operator password. Enter the password set for this server's Bridge.", status)
    if status == 403:
        raise BridgeError("This operation is disabled in the server's Bridge settings.", status)
    if status == 404 and path.startswith("/v1/inventory/"):
        raise BridgeError("The selected player has left the server.", status)
    if status == 404 and path.startswith("/v1/offline-inventory/"):
        raise BridgeError("OpenInv could not load the selected player's saved inventory.", status)
    if status == 404 and path == "/v1/authme":
        raise BridgeError("The selected profile or AuthMe account is no longer available.", status)
    if status == 404 and path in ("/v1/offline-archive", "/v1/essentials", "/v1/plugins"):
        raise BridgeError("The selected profile or integration is no longer available.", status)
    if status == 404 and path in ("/v1/moderation", "/v1/player-action"):
        raise BridgeError("The selected player, world, or ban is no longer available.", status)
    if status == 404 and path.startswith("/v1/attributes/"):
        raise BridgeError("The selected player has left the server.", status)
    if status == 404 and path == "/v1/settings":
        message = ("This player is no longer on the whitelist." if payload and payload.get("setting") == "whitelist-remove"
                   else "The selected world is no longer available.")
        raise BridgeError(message, status)
    if status == 409:
        if path.startswith("/v1/offline-inventory/"):
            message = "This player came online. Open their inventory from the Online tab."
        elif path.endswith(("/move", "/trash", "/clear")):
            message = "The inventory changed. Select the item again."
        elif path == "/v1/authme":
            message = "AuthMe could not match the account safely, or its login status changed."
        else:
            message = "The server rejected that action."
        raise BridgeError(message, status)
    if status == 422:
        if payload and payload.get("setting") == "whitelist-add":
            message = "Minecraft could not add that Java username. Check the spelling and try again."
        elif path.endswith("/move"):
            message = "That item does not fit the destination slot."
        else:
            message = "The server rejected that value."
        raise BridgeError(message, status)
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
    if not isinstance(data, dict) or type(data.get("protocol")) is not int or data["protocol"] != protocol:
        raise BridgeError("The bridge uses an unsupported protocol version.")
    return data


def connect_ssh(login: SSHLogin, password: str, trust_file: Path,
                approval: SSHHostKeyNeeded | None = None) -> tuple[BridgeConnection, OperatorRoster]:
    password = operator_password(password)
    connection = BridgeConnection(password, SSHBridge.open(login, trust_file, approval))
    try:
        return connection, fetch_roster(connection)
    except BridgeError as error:
        connection.close()
        raise BridgeLoginError(str(error), error.status) from error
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


def player_metadata(row: dict) -> tuple[str, str, int | None, int | None]:
    ticks = row.get("playTicks")
    remaining = row.get("remainingMillis")
    return (plain_text(row.get("lastLogin"), 40), plain_text(row.get("role"), 80),
            number_field(ticks) if ticks is not None else None,
            remaining if type(remaining) is int and -1 <= remaining < 2**63 else None)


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
                                          plain_text(row.get("mode"), 12), row.get("frozen") is True,
                                          *player_metadata(row), op=row.get("op") is True,
                                          jailed=row.get("jailed") is True,
                                          banned=row["banned"] if isinstance(row.get("banned"), bool) else None))
        worlds = data.get("worlds", [])
        if not isinstance(worlds, list):
            raise ValueError
        return OperatorRoster(
            text_field(data["server"], 64),
            text_field(data["minecraft"], 64),
            number_field(data["maxPlayers"]),
            data["inventoryRead"],
            tuple(("EssentialsX" if name == "Essentials" else name, text_field(data["plugins"][name], 64))
                  for name in ("OpenInv", "AuthMe", "LuckPerms", "Essentials", "EssentialsSpawn", "WorldGuard", "WorldEdit", "SkinsRestorer", "lvl_CustomItems")
                  if name in data["plugins"]),
            tuple(sorted(players, key=lambda player: player.name.casefold())),
            data.get("inventoryWrite") is True,
            data.get("moderation") is True,
            data.get("playerManagement") is True,
            tuple(OperatorWorld(str(UUID(world["uuid"])), text_field(world["name"], 80)) for world in worlds),
            data.get("serverSettings") is True,
            data.get("offlinePlayers") is True,
            data.get("offlineInventory") is True,
            data.get("inventoryTrash") is True,
            data.get("bulkActions") is True,
            data.get("authMeAdmin") is True,
            data.get("offlineArchive") is True,
            data.get("extendedActions") is True,
            data.get("essentials") is True,
            data.get("entityControls") is True,
            data.get("pluginControls") is True,
            data.get("inventoryClear") is True,
            data.get("luckPermsAdmin") is True,
            data.get("jailAdmin") is True,
            data.get("timeLimitAdmin") is True,
            data.get("serverProfile") is True,
            data.get("playerStatus") is True,
            data.get("worldGuard") is True,
            data.get("worldEdit") is True,
            data.get("managedItems") is True,
            data.get("itemCustomization") is True,
            tuple(text_field(value, 100) for value in data.get("configPlugins", [])),
        )
    except (KeyError, TypeError, ValueError, AttributeError):
        raise BridgeError("The bridge returned an invalid player list.") from None


def fetch_offline(connection: BridgeConnection, offset: int, query: str, archived: bool = False) -> OfflinePage:
    data = request_json(connection, "/v1/offline", 48 * 1024,
                        {"offset": offset, "query": plain_text(query, 100), "archived": archived})
    try:
        start, total = number_field(data["offset"]), number_field(data["total"])
        rows = data["players"]
        if (start > offset or start % OFFLINE_PAGE_SIZE or not isinstance(rows, list)
                or start > total or len(rows) != min(OFFLINE_PAGE_SIZE, total - start)):
            raise ValueError
        players = tuple(OfflinePlayer(plain_text(row.get("name"), 32), str(UUID(row["uuid"])),
                                      *player_metadata(row), jailed=row.get("jailed") is True,
                                      banned=row.get("banned") is True) for row in rows)
        if len({player.uuid for player in players}) != len(players):
            raise ValueError
        return OfflinePage(start, total, players)
    except (KeyError, TypeError, ValueError, AttributeError):
        raise BridgeError("The bridge returned an invalid offline player list.") from None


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


def fetch_offline_inventory(connection: BridgeConnection, uuid: str) -> InventorySnapshot:
    player_id = str(UUID(uuid))
    data = request_json(connection, f"/v1/offline-inventory/{player_id}", 96 * 1024)
    return inventory_snapshot(data, player_id)


def move_inventory(connection: BridgeConnection, uuid: str, revision: str, source: int, target: int) -> InventorySnapshot:
    player_id = str(UUID(uuid))
    payload = {"revision": str(UUID(revision)), "from": source, "to": target}
    data = request_json(connection, f"/v1/inventory/{player_id}/move", 96 * 1024, payload)
    return inventory_snapshot(data, player_id)


def trash_inventory(connection: BridgeConnection, uuid: str, revision: str, source: int) -> InventorySnapshot:
    player_id = str(UUID(uuid))
    payload = {"revision": str(UUID(revision)), "from": source}
    data = request_json(connection, f"/v1/inventory/{player_id}/trash", 96 * 1024, payload)
    return inventory_snapshot(data, player_id)


def clear_inventory(connection: BridgeConnection, uuid: str, revision: str) -> InventorySnapshot:
    player_id = str(UUID(uuid))
    data = request_json(connection, f"/v1/inventory/{player_id}/clear", 96 * 1024,
                        {"revision": str(UUID(revision))})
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


def ban_options(reason: str | FormattedReason, minutes: int | None) -> dict:
    if isinstance(reason, FormattedReason):
        options = {"reason": normalized_reason(reason.text, interpret_ampersand=False), "reasonFormat": "section"}
    else:
        options = {"reason": normalized_reason(reason)}
    if minutes is not None:
        options["minutes"] = number_field(minutes, 1)
    return options


def moderate_player(connection: BridgeConnection, action: str, uuid: str, reason: str | FormattedReason = "",
                    minutes: int | None = None) -> None:
    send_player_action(connection, "/v1/moderation", uuid, {"action": action, **ban_options(reason, minutes)})


def manage_player(connection: BridgeConnection, action: str, uuid: str, options: dict) -> None:
    send_player_action(connection, "/v1/player-action", uuid, {"action": action, **options})


def send_player_action(connection: BridgeConnection, route: str, uuid: str, options: dict) -> None:
    player_id = str(UUID(uuid))
    reply = request_json(connection, route, 2048, {**options, "uuid": player_id})
    if reply.get("uuid") != player_id:
        raise BridgeError("The bridge returned an invalid player action response.")


def give_item_options(item: str, amount: int, enchantments: dict[str, int] | None = None) -> dict:
    clean_item = text_field(item.strip(), 120)
    if ":" not in clean_item or not clean_item:
        raise ValueError("Choose a valid Minecraft item ID (e.g. minecraft:diamond_sword).")
    count = number_field(amount, 1)
    if count > 2304:
        raise ValueError("Amount must be between 1 and 2,304.")
    clean_enchants: dict[str, int] = {}
    for key, level in (enchantments or {}).items():
        clean_key = text_field(str(key).strip(), 120)
        if ":" not in clean_key or not clean_key:
            raise ValueError(f"Invalid enchantment ID: {key}")
        lvl = number_field(level, 1)
        if lvl > 32767:
            raise ValueError(f"Enchantment level for {clean_key} must be between 1 and 32,767.")
        clean_enchants[clean_key] = lvl
    if len(clean_enchants) > 32:
        raise ValueError("Choose up to 32 enchantments per item.")
    payload: dict = {"item": clean_item, "amount": count}
    if clean_enchants:
        payload["enchantments"] = clean_enchants
    return payload


def manage_online_players(
    connection: BridgeConnection,
    action: str,
    options: dict,
    players: tuple[str, ...] | None = None,
) -> BatchResult:
    roster = fetch_roster(connection)
    if not roster.bulk_actions:
        raise BridgeError("Update the server's Bridge to use actions for all online players.")
    destination = options.get("target") if action == "teleport-player" else None
    if players is None:
        target_ids = [player.uuid for player in roster.players if player.uuid != destination]
    else:
        target_ids = [str(UUID(uid)) for uid in dict.fromkeys(players) if str(UUID(uid)) != destination]
    applied = skipped = 0
    for offset in range(0, len(target_ids), BATCH_SIZE):
        group = target_ids[offset:offset + BATCH_SIZE]
        try:
            reply = request_json(connection, "/v1/player-batch", 2048, {**options, "action": action, "players": group})
            try:
                confirmed, missed = number_field(reply["applied"]), number_field(reply["skipped"])
                if confirmed + missed != len(group):
                    raise ValueError
            except (KeyError, ValueError):
                raise BridgeError("The bridge returned an invalid group action response.") from None
        except (BridgeError, SSHError) as error:
            return BatchResult(applied, skipped, len(group), len(target_ids) - offset - len(group), str(error))
        applied += confirmed
        skipped += missed
    return BatchResult(applied, skipped)


def authme_account(connection: BridgeConnection, action: str, player: OperatorPlayer | OfflinePlayer,
                   password: str | None = None) -> AuthMeStatus | None:
    player_id = str(UUID(player.uuid))
    body = {"action": action, "uuid": player_id, "name": player.name}
    if password is not None:
        body["password"] = password
    reply = request_json(connection, "/v1/authme", 2048, body)
    if reply.get("uuid") == player_id:
        if action == "status":
            flags = reply.get("registered"), reply.get("online"), reply.get("loggedIn")
            if all(type(value) is bool for value in flags):
                return AuthMeStatus(*flags)
        elif reply.get("submitted") is True:
            return None
    raise BridgeError("The bridge returned an invalid AuthMe response.")


def decimal_field(value: object) -> float:
    if type(value) not in (float, int) or not isfinite(value):
        raise ValueError
    return float(value)


def world_point(value: object) -> WorldPoint | None:
    if value is None or value == {}:
        return None
    if not isinstance(value, dict):
        raise ValueError
    return WorldPoint(str(UUID(value["world"])), text_field(value["worldName"], 80),
                      decimal_field(value["x"]), decimal_field(value["y"]), decimal_field(value["z"]))


def get_server_settings(connection: BridgeConnection, change: dict | None = None) -> ServerSettings:
    reply = request_json(connection, "/v1/settings", 2 * 1024 * 1024, change)
    try:
        if not isinstance(reply["worlds"], list) or type(reply["frozen"]) is not bool:
            raise ValueError
        worlds = []
        for row in reply["worlds"]:
            if type(row["pvp"]) is not bool or type(row["keepInventory"]) is not bool:
                raise ValueError
            worlds.append(WorldSettings(
                str(UUID(row["uuid"])), text_field(row["name"], 80), row["pvp"],
                text_field(row["weather"], 8), text_field(row["difficulty"], 12),
                number_field(row["time"]), row["keepInventory"],
                world_point(row.get("spawn")),
            ))
        whitelist_enabled = reply.get("whitelistEnabled")
        listed = reply.get("whitelistedPlayers", [])
        if (whitelist_enabled is not None and type(whitelist_enabled) is not bool) or not isinstance(listed, list):
            raise ValueError
        whitelisted = tuple(
            OfflinePlayer(plain_text(row.get("name"), 32), str(UUID(row["uuid"]))) for row in listed
        )
        if len({entry.uuid for entry in whitelisted}) != len(whitelisted):
            raise ValueError
        whitelisted = tuple(sorted(whitelisted, key=lambda entry: (entry.name.casefold(), entry.uuid)))
        startup = []
        for key, expected in (("configuredViewDistance", int), ("configuredMaxPlayers", int),
                              ("allowCracked", bool), ("liveViewDistance", int),
                              ("liveMaxPlayers", int), ("liveAllowCracked", bool)):
            value = reply.get(key)
            if value is not None and type(value) is not expected:
                raise ValueError
            startup.append(value)
        properties = reply.get("startupProperties", [])
        if not isinstance(properties, list) or any(
            not isinstance(row, dict) or any(type(row.get(key)) is not cls for key, cls in
                (("key", str), ("value", str), ("choices", str), ("min", int), ("max", int)))
            for row in properties
        ):
            raise ValueError
        return ServerSettings(decimal_field(reply["tickRate"]), reply["frozen"], tuple(worlds),
                              whitelist_enabled, whitelisted, plain_text(reply.get("defaultGameMode"), 12),
                              *startup, tuple(properties))
    except (KeyError, TypeError, ValueError, AttributeError, OverflowError):
        raise BridgeError("The bridge returned invalid server settings.") from None


def get_attributes(connection: BridgeConnection, uuid: str) -> tuple[PlayerAttribute, ...]:
    player = str(UUID(uuid))
    reply = request_json(connection, f"/v1/attributes/{player}", 96 * 1024)
    try:
        if reply["uuid"] != player or not isinstance(reply["attributes"], list):
            raise ValueError
        rows = (
            PlayerAttribute(text_field(row["key"], 160), decimal_field(row["base"]),
                            decimal_field(row["effective"]), decimal_field(row["default"]))
            for row in reply["attributes"]
        )
        return tuple(sorted(rows, key=lambda row: row.key))
    except (KeyError, TypeError, ValueError, AttributeError, OverflowError):
        raise BridgeError("The bridge returned invalid player attributes.") from None


def skin_head(png: bytes) -> Image.Image | None:
    skin = load_png(png, ((64, 64), (64, 32)))
    if skin is None:
        return None
    head = skin.crop((8, 8, 16, 16))
    head.alpha_composite(skin.crop((40, 8, 48, 16)))
    return head.resize((20, 20), Image.Resampling.NEAREST)


def fetch_heads(textures: tuple[str, ...]) -> dict[str, Image.Image | None]:
    return fetch_textures(textures, skin_head)


def fetch_textures(textures: tuple[str, ...], decode) -> dict[str, Image.Image | None]:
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
                                results[texture] = decode(await read_body(response, MAX_PNG_BYTES))
                    except (OSError, TimeoutError, aiohttp.ClientError, BridgeError):
                        pass

            try:
                async with asyncio.timeout(8):
                    await asyncio.gather(*(download(texture) for texture in results))
            except TimeoutError:
                pass
        return results

    return asyncio.run(load())
