from dataclasses import dataclass, field
from enum import StrEnum
from ipaddress import IPv4Address, IPv4Network

MAX_PUBLIC_ADDRESSES = 1024
LOCAL_NETWORKS = tuple(IPv4Network(cidr) for cidr in (
    "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "127.0.0.0/8", "169.254.0.0/16",
))
MAX_WORKERS = 128
MAX_TIMEOUT_MS = 120_000
DEFAULT_JAVA_PORT = 25565
DEFAULT_BEDROCK_PORT = 19132
DEFAULT_TIMEOUT_MS = 1000
DEFAULT_WORKERS = 12


class AuthMode(StrEnum):
    ONLINE = "Online"
    OFFLINE = "Offline (Cracked)"
    UNKNOWN = "Unknown"
    NOT_CHECKED = "Not Checked"
    CHECKING = "Checking"
    ERROR = "Error"


@dataclass(frozen=True, slots=True)
class Endpoint:
    host: str
    port: int
    edition: str

    @property
    def address(self) -> str:
        host = f"[{self.host}]" if ":" in self.host else self.host
        return f"{host}:{self.port}"


@dataclass(frozen=True, slots=True)
class Player:
    name: str
    uuid: str = ""


@dataclass(frozen=True, slots=True)
class PlayerList:
    players: tuple[Player, ...] = ()
    total: int | None = None
    source: str = "Status Ping"


def bounded_int(value: str, label: str, minimum: int, maximum: int) -> int:
    try:
        number = int(value)
    except ValueError:
        number = minimum - 1
    if not minimum <= number <= maximum:
        raise ValueError(f"{label} must be a whole number from {minimum:,} to {maximum:,}.")
    return number


@dataclass(frozen=True, slots=True)
class ScanOptions:
    first: IPv4Address
    last: IPv4Address
    java_port: int | None
    bedrock_port: int | None
    timeout_ms: int
    workers: int

    @property
    def size(self) -> int:
        return int(self.last) - int(self.first) + 1

    @classmethod
    def parse(
        cls,
        first: str,
        last: str,
        java_port: str | None,
        bedrock_port: str | None,
        timeout_ms: str,
        workers: str,
        *,
        custom_port: str | None = None,
    ) -> "ScanOptions":
        first = first.strip()
        try:
            if "/" in first:
                prefix = first.rsplit("/", 1)[1]
                if not prefix.isascii() or not prefix.isdecimal():
                    raise ValueError("Expected a CIDR prefix length")
                network = IPv4Network(first, strict=False)
                start, end = network.network_address, network.broadcast_address
            else:
                start, end = IPv4Address(first), IPv4Address(last.strip())
        except ValueError as error:
            raise ValueError("Enter two valid IPv4 addresses or an IPv4 CIDR such as 192.168.0.0/22.") from error

        if start > end:
            raise ValueError("The end IP must be at or after the start IP.")
        if start < IPv4Address("1.0.0.0") or end >= IPv4Address("224.0.0.0"):
            raise ValueError("Choose a range of unicast IPv4 addresses.")
        if int(end) - int(start) + 1 > MAX_PUBLIC_ADDRESSES:
            if not any(start in network and end in network for network in LOCAL_NETWORKS):
                raise ValueError(f"Public ranges can contain up to {MAX_PUBLIC_ADDRESSES:,} IPv4 addresses.")
        if java_port is None and bedrock_port is None:
            raise ValueError("Select Java Edition, Bedrock Edition, or both.")

        if custom_port is None:
            java = bounded_int(java_port, "Java port", 1, 65535) if java_port is not None else None
            bedrock = bounded_int(bedrock_port, "Bedrock port", 1, 65535) if bedrock_port is not None else None
        else:
            shared = bounded_int(custom_port, "Custom port", 1, 65535)
            java = shared if java_port is not None else None
            bedrock = shared if bedrock_port is not None else None

        return cls(
            start,
            end,
            java,
            bedrock,
            bounded_int(timeout_ms, "Timeout", 1, MAX_TIMEOUT_MS),
            bounded_int(workers, "Parallel IPs", 1, MAX_WORKERS),
        )


@dataclass(frozen=True, slots=True)
class ServerStatus:
    ip: str
    port: int
    edition: str
    version: str
    players_online: int | None
    players_max: int | None
    ping_ms: int
    motd: str
    icon_png: bytes | None = field(default=None, repr=False)
    responding: bool = True
    player_list: PlayerList = field(default=PlayerList(), repr=False)
    auth_mode: AuthMode = AuthMode.NOT_CHECKED

    @property
    def address(self) -> str:
        return self.endpoint.address

    @property
    def endpoint(self) -> Endpoint:
        return Endpoint(self.ip, self.port, self.edition)
