from dataclasses import dataclass
from ipaddress import IPv4Address

MAX_ADDRESSES = 1024
DEFAULT_JAVA_PORT = 25565
DEFAULT_BEDROCK_PORT = 19132
DEFAULT_TIMEOUT_MS = 1000
DEFAULT_WORKERS = 12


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
    ) -> "ScanOptions":
        try:
            start = IPv4Address(first.strip())
            end = IPv4Address(last.strip())
        except ValueError as error:
            raise ValueError("Enter a valid IPv4 address for both the start and end.") from error

        if start > end:
            raise ValueError("The end IP must be at or after the start IP.")
        if int(end) - int(start) + 1 > MAX_ADDRESSES:
            raise ValueError(f"Choose a range of up to {MAX_ADDRESSES:,} addresses.")
        if start < IPv4Address("1.0.0.0") or end >= IPv4Address("224.0.0.0"):
            raise ValueError("Choose a range of unicast IPv4 addresses.")
        if java_port is None and bedrock_port is None:
            raise ValueError("Select Java Edition, Bedrock Edition, or both.")

        return cls(
            start,
            end,
            bounded_int(java_port, "Java port", 1, 65535) if java_port is not None else None,
            bounded_int(bedrock_port, "Bedrock port", 1, 65535) if bedrock_port is not None else None,
            bounded_int(timeout_ms, "Timeout", 200, 5000),
            bounded_int(workers, "Parallel IPs", 1, 32),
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

    @property
    def address(self) -> str:
        return f"{self.ip}:{self.port}"
