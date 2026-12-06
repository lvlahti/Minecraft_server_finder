"""Typed desktop operations for the optional Bridge integrations."""

from dataclasses import dataclass
from datetime import datetime, timezone
from uuid import UUID

from .moderation_text import FormattedReason
from .protocols import plain_text

from .operator_bridge import (
    OFFLINE_PAGE_SIZE, BridgeConnection, BridgeError, OfflinePlayer, OperatorBan, OperatorPlayer, WorldPoint,
    ban_options, decimal_field, number_field, request_json, text_field, world_point,
)


@dataclass(frozen=True, slots=True)
class NamedLocation:
    name: str
    point: WorldPoint | None


@dataclass(frozen=True, slots=True)
class EssentialsLocations:
    warps: tuple[NamedLocation, ...]
    jails: tuple[NamedLocation, ...]
    spawn_control: bool
    spawn: WorldPoint | None
    delete_warps: bool = False
    delete_jails: bool = False


@dataclass(frozen=True, slots=True)
class JailedPlayer:
    name: str
    uuid: str
    jail: str
    remaining: str


@dataclass(frozen=True, slots=True)
class EntityRule:
    kind: str
    category: str
    enabled: bool
    loaded: int
    saved: int


@dataclass(frozen=True, slots=True)
class EntityList:
    rows: tuple[EntityRule, ...]
    changed: int = 0
    skipped: int = 0


@dataclass(frozen=True, slots=True)
class AuthMeAccount:
    name: str
    uuid: str | None


@dataclass(frozen=True, slots=True)
class AccountPage:
    offset: int
    total: int
    accounts: tuple[AuthMeAccount, ...]


@dataclass(frozen=True, slots=True)
class AuthMeSettings:
    minimum: int
    maximum: int
    registrations_per_ip: int
    registration_enabled: bool
    login_timeout: int | None = None
    register_timeout: int | None = None

    def payload(self) -> dict:
        values = {"minPassword": self.minimum, "maxPassword": self.maximum,
                  "registrationsPerIp": self.registrations_per_ip, "registrationEnabled": self.registration_enabled}
        if self.login_timeout is not None:
            values["loginTimeout"] = self.login_timeout
        if self.register_timeout is not None:
            values["registerTimeout"] = self.register_timeout
        return values


@dataclass(frozen=True, slots=True)
class EssentialsSettings:
    jail_online_time: bool
    teleport_delay: float
    jail_release: str | None = None

    def payload(self) -> dict:
        values = {"jailOnlineTime": self.jail_online_time, "teleportDelay": self.teleport_delay}
        if self.jail_release is not None:
            values["jailRelease"] = self.jail_release
        return values


@dataclass(frozen=True, slots=True)
class PluginOverview:
    authme_accounts: bool
    authme: AuthMeSettings | None
    essentials: EssentialsSettings | None


def datetime_field(raw: str) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(raw)
        return parsed if parsed.tzinfo is not None else None
    except ValueError:
        return None


def duration(seconds: int) -> str:
    days, remaining = divmod(max(0, seconds), 86_400)
    hours, remaining = divmod(remaining, 3_600)
    minutes, seconds = divmod(remaining, 60)
    if days:
        return f"{days}d {hours}h {minutes}m"
    if hours:
        return f"{hours}h {minutes}m"
    return f"{minutes}m {seconds:02d}s"


def remaining_time(player: OperatorPlayer | OfflinePlayer) -> str:
    millis = player.remaining_millis
    if millis == -1:
        return "Unlimited"
    return "—" if millis is None else duration((millis + 999) // 1000)


def player_details(player: OperatorPlayer | OfflinePlayer) -> tuple[str, str, str]:
    login = datetime_field(player.last_login)
    if login is not None:
        try:
            last_login = login.astimezone().strftime("%Y-%m-%d %H:%M")
        except (OSError, OverflowError, ValueError):
            last_login = "—"
    else:
        last_login = "—"
    time = duration(player.play_ticks // 20) if player.play_ticks is not None else "—"
    return last_login, player.role or "—", time


def ban_timing(ban: OperatorBan, now: datetime | None = None) -> tuple[str, str]:
    if not ban.expires:
        return "Permanent", "—"
    expiry = datetime_field(ban.expires)
    if expiry is None:
        return "Timed", "Unknown"
    seconds = (expiry - (now or datetime.now(timezone.utc))).total_seconds()
    return "Timed", duration(int(seconds)) if seconds > 0 else "Expired"


def archive_profile(connection: BridgeConnection, player: OfflinePlayer, archived: bool) -> None:
    reply = request_json(connection, "/v1/offline-archive", 2048,
                         {"action": "archive" if archived else "restore", "uuid": player.uuid, "name": player.name})
    if reply.get("uuid") != player.uuid or reply.get("archived") is not archived:
        raise BridgeError("The bridge did not confirm the Offline list change.")


def named_locations(rows: object) -> tuple[NamedLocation, ...]:
    if not isinstance(rows, list):
        raise ValueError
    result = []
    for row in rows:
        name = row["name"]
        if not isinstance(name, str) or not name.strip() or len(name.encode("utf-16-le")) > 160:
            raise ValueError
        result.append(NamedLocation(name, world_point(row) if "world" in row else None))
    if len({row.name for row in result}) != len(result):
        raise ValueError
    return tuple(result)


def essentials_locations(connection: BridgeConnection, change: dict | None = None) -> EssentialsLocations:
    reply = request_json(connection, "/v1/essentials", 2 * 1024 * 1024, change or {"action": "locations"})
    try:
        return EssentialsLocations(named_locations(reply["warps"]), named_locations(reply["jails"]),
                                  reply.get("spawnControl") is True, world_point(reply.get("spawn")),
                                  reply.get("deleteWarps") is True, reply.get("deleteJails") is True)
    except (KeyError, TypeError, ValueError, AttributeError, OverflowError):
        raise BridgeError("The bridge returned invalid EssentialsX locations.") from None


def jailed_players(connection: BridgeConnection, change: dict | None = None) -> tuple[JailedPlayer, ...]:
    reply = request_json(connection, "/v1/essentials", 512 * 1024, change or {"action": "jailed"})
    try:
        rows = reply["jailed"]
        if not isinstance(rows, list):
            raise ValueError
        return tuple(JailedPlayer(text_field(row["name"], 32), str(UUID(row["uuid"])),
                                  text_field(row["jail"], 80), plain_text(row.get("remaining"), 80)) for row in rows)
    except (KeyError, TypeError, ValueError, AttributeError):
        raise BridgeError("The bridge returned an invalid jailed-player list.") from None


def player_homes(connection: BridgeConnection, player: OperatorPlayer | OfflinePlayer) -> tuple[NamedLocation, ...]:
    reply = request_json(connection, "/v1/essentials", 128 * 1024, {"action": "homes", "uuid": player.uuid})
    try:
        if reply.get("uuid") != player.uuid:
            raise ValueError
        return named_locations(reply["homes"])
    except (KeyError, TypeError, ValueError, AttributeError, OverflowError):
        raise BridgeError("The bridge returned an invalid home list.") from None


def world_entities(connection: BridgeConnection, world: str, change: EntityRule | None = None) -> EntityList:
    body = {"action": "list", "world": world}
    if change:
        body.update(action="toggle", type=change.kind, enabled=not change.enabled)
    reply = request_json(connection, "/v1/world-entities", 256 * 1024, body)
    try:
        if not isinstance(reply["entities"], list):
            raise ValueError
        rows = tuple(EntityRule(text_field(row["type"], 100), text_field(row["category"], 40),
                                boolean(row["enabled"]), number_field(row["loaded"]), number_field(row["saved"]))
                     for row in reply["entities"])
        if len({row.kind for row in rows}) != len(rows):
            raise ValueError
        return EntityList(rows, number_field(reply.get("changed", 0)), number_field(reply.get("skipped", 0)))
    except (KeyError, TypeError, ValueError, AttributeError):
        raise BridgeError("The bridge returned an invalid entity list.") from None


def boolean(value: object) -> bool:
    if type(value) is not bool:
        raise ValueError
    return value


def authme_settings(value: dict) -> AuthMeSettings:
    min_length = number_field(value["minPassword"], 1)
    return AuthMeSettings(min_length, number_field(value["maxPassword"], min_length),
                          number_field(value["registrationsPerIp"]), boolean(value["registrationEnabled"]),
                          number_field(value["loginTimeout"]) if "loginTimeout" in value else None,
                          number_field(value["registerTimeout"]) if "registerTimeout" in value else None)


def essentials_settings(value: dict) -> EssentialsSettings:
    delay = decimal_field(value["teleportDelay"])
    if delay < 0:
        raise ValueError
    release = value.get("jailRelease")
    if release not in (None, "back", "spawn", "off"):
        raise ValueError
    return EssentialsSettings(boolean(value["jailOnlineTime"]), delay, release)


def plugin_overview(connection: BridgeConnection) -> PluginOverview:
    reply = request_json(connection, "/v1/plugins", 4096, {"action": "overview"})
    try:
        return PluginOverview(reply.get("authMeAccounts") is True,
                              authme_settings(reply["authMe"]) if "authMe" in reply else None,
                              essentials_settings(reply["essentials"]) if "essentials" in reply else None)
    except (KeyError, TypeError, ValueError, AttributeError, OverflowError):
        raise BridgeError("The bridge returned invalid plugin settings.") from None


def update_plugin(connection: BridgeConnection, change: AuthMeSettings | EssentialsSettings) -> None:
    auth = isinstance(change, AuthMeSettings)
    reply = request_json(connection, "/v1/plugins", 4096,
                         {"action": "authme-settings" if auth else "essentials-settings", **change.payload()})
    try:
        saved = authme_settings(reply["authMe"]) if auth else essentials_settings(reply["essentials"])
        if saved != change:
            raise ValueError
    except (KeyError, TypeError, ValueError, AttributeError, OverflowError):
        raise BridgeError("The bridge did not confirm the saved settings.") from None


def authme_accounts(connection: BridgeConnection, offset: int, query: str) -> AccountPage:
    reply = request_json(connection, "/v1/plugins", 48 * 1024,
                         {"action": "authme-accounts", "offset": offset, "query": query.strip()[:100]})
    try:
        start, total = number_field(reply["offset"]), number_field(reply["total"])
        rows = reply["accounts"]
        if (start > offset or start % OFFLINE_PAGE_SIZE or start > total or not isinstance(rows, list)
                or len(rows) != min(OFFLINE_PAGE_SIZE, total - start)):
            raise ValueError
        accounts = tuple(AuthMeAccount(text_field(row["name"], 64), str(UUID(row["uuid"])) if "uuid" in row else None)
                         for row in rows)
        return AccountPage(start, total, accounts)
    except (KeyError, TypeError, ValueError, AttributeError):
        raise BridgeError("The bridge returned an invalid AuthMe account list.") from None


def change_account(connection: BridgeConnection, account: AuthMeAccount, action: str, reason: str | FormattedReason = "",
                   minutes: int | None = None) -> None:
    body = {"action": action, "name": account.name}
    if action == "ban-account":
        if account.uuid is None:
            raise BridgeError("This AuthMe account has no unique player UUID.")
        body.update(uuid=account.uuid, **ban_options(reason, minutes))
    reply = request_json(connection, "/v1/plugins", 2048, body)
    if (reply.get("uuid") != account.uuid if action == "ban-account" else reply.get("submitted") is not True):
        raise BridgeError("The bridge did not confirm the AuthMe operation.")
