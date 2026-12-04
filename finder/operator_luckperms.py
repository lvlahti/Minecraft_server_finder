"""Request and validate structured LuckPerms management data from Bridge."""

from dataclasses import dataclass
from uuid import UUID

from .operator_bridge import BridgeConnection, BridgeError, number_field, request_json, text_field
from .operator_tools import boolean
from .protocols import plain_text

NODE_PAGE = 40
PRIMARY_POLICIES = ("stored", "parents-by-weight", "all-parents-by-weight")


@dataclass(frozen=True, slots=True)
class LuckGroup:
    name: str
    display: str
    weight: int | None


@dataclass(frozen=True, slots=True)
class LuckTrack:
    name: str
    groups: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class LuckCatalog:
    groups: tuple[LuckGroup, ...]
    tracks: tuple[LuckTrack, ...]


@dataclass(frozen=True, slots=True)
class LuckNode:
    id: str
    key: str
    allowed: bool
    expires: str
    contexts: tuple[tuple[str, str], ...]


@dataclass(frozen=True, slots=True)
class LuckPage:
    offset: int
    total: int
    nodes: tuple[LuckNode, ...]
    group: LuckGroup | None = None
    uuid: str = ""
    name: str = ""
    primary: str = ""


@dataclass(frozen=True, slots=True)
class LuckSettings:
    server: str
    primary: str
    include_global: bool
    include_global_world: bool
    apply_global_groups: bool
    apply_global_world_groups: bool

    def payload(self) -> dict:
        return dict(server=self.server, primaryGroup=self.primary, includeGlobal=self.include_global,
                    includeGlobalWorld=self.include_global_world, applyGlobalGroups=self.apply_global_groups,
                    applyGlobalWorldGroups=self.apply_global_world_groups)


def group_info(raw: dict) -> LuckGroup:
    weight = raw.get("weight")
    if weight is not None and (type(weight) is not int or not -2**31 <= weight < 2**31):
        raise ValueError
    return LuckGroup(text_field(raw["name"], 64), plain_text(raw.get("displayName"), 128),
                     weight)


def luck_catalog(connection: BridgeConnection, action: str = "catalog", values: dict | None = None) -> LuckCatalog:
    reply = request_json(connection, "/v1/luckperms", 512 * 1024, {"action": action, **(values or {})})
    try:
        if not isinstance(reply["groups"], list) or not isinstance(reply["tracks"], list):
            raise ValueError
        groups = tuple(group_info(row) for row in reply["groups"])
        tracks = tuple(LuckTrack(text_field(row["name"], 64),
                                 tuple(text_field(group, 64) for group in row["groups"])) for row in reply["tracks"])
        return LuckCatalog(groups, tracks)
    except (KeyError, TypeError, ValueError, AttributeError):
        raise BridgeError("The bridge returned an invalid LuckPerms catalog.") from None


def luck_page(connection: BridgeConnection, action: str, values: dict) -> LuckPage:
    reply = request_json(connection, "/v1/luckperms", 512 * 1024, {"action": action, **values})
    try:
        offset, total = number_field(reply["offset"]), number_field(reply["total"])
        rows = reply["nodes"]
        if (offset > total or offset % NODE_PAGE or not isinstance(rows, list)
                or len(rows) != min(NODE_PAGE, total - offset)):
            raise ValueError
        nodes = []
        for row in rows:
            key = row["key"]
            if not isinstance(key, str) or not key:
                raise ValueError
            contexts = tuple((text_field(pair["key"], 80), text_field(pair["value"], 160))
                             for pair in row["contexts"])
            nodes.append(LuckNode(str(UUID(row["id"])), key, boolean(row["value"]),
                                  plain_text(row.get("expires"), 40), contexts))
        if "group" in reply:
            group = group_info(reply["group"])
            if group.name != values["name"]:
                raise ValueError
            return LuckPage(offset, total, tuple(nodes), group=group)
        uuid = str(UUID(reply["uuid"]))
        if "uuid" in values and values["uuid"] != uuid:
            raise ValueError
        return LuckPage(offset, total, tuple(nodes), uuid=uuid,
                        name=text_field(reply["name"], 64), primary=text_field(reply["primary"], 64))
    except (KeyError, TypeError, ValueError, AttributeError):
        raise BridgeError("The bridge returned invalid LuckPerms data.") from None


def luck_settings(connection: BridgeConnection, update: LuckSettings | None = None) -> LuckSettings:
    payload = {"action": "save-settings" if update else "read-settings", **(update.payload() if update else {})}
    reply = request_json(connection, "/v1/luckperms", 4096, payload)
    try:
        settings = reply["settings"]
        policy = text_field(settings["primaryGroup"], 24)
        if policy not in PRIMARY_POLICIES:
            raise ValueError
        return LuckSettings(text_field(settings["server"], 64), policy, boolean(settings["includeGlobal"]),
                            boolean(settings["includeGlobalWorld"]), boolean(settings["applyGlobalGroups"]),
                            boolean(settings["applyGlobalWorldGroups"]))
    except (KeyError, TypeError, ValueError, AttributeError):
        raise BridgeError("The bridge returned invalid LuckPerms settings.") from None


def jail_rules(connection: BridgeConnection, group: str, change: tuple[str, str] | None = None) -> dict[str, bool]:
    payload = {"action": "jail-rule" if change else "jail-policy", "name": group}
    if change:
        payload.update(key=change[0], mode=change[1])
    reply = request_json(connection, "/v1/luckperms", 64 * 1024, payload)
    try:
        return {text_field(name, 128): boolean(value) for name, value in reply["rules"].items()}
    except (KeyError, TypeError, ValueError, AttributeError):
        raise BridgeError("The bridge returned invalid jail permissions.") from None
