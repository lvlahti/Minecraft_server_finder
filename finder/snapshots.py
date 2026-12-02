"""Save and safely reopen a complete scan as a streaming data file."""

import base64
from dataclasses import asdict, dataclass
from ipaddress import IPv4Address
import json
from pathlib import Path
import sqlite3
from threading import Event

from .images import inline_icon, PNG_URI
from .library import ServerLibrary
from .models import Player, PlayerList, ScanOptions, ServerStatus
from .protocols import MAX_PUBLISHED_PLAYERS, plain_text
from .results import PAGE_SIZE, ResultStore
from .storage import atomic_text

HEADER = "Minecraft Server Finder Scan"
MAX_LINE_BYTES = 1024 * 1024


@dataclass(frozen=True, slots=True)
class LoadedScan:
    store: ResultStore
    options: ScanOptions
    found: int


def save_scan(path: Path, store: ResultStore, count: int, options: ScanOptions, cancel: Event) -> None:
    with atomic_text(path, "utf-8", cancel) as file:
        settings = asdict(options)
        settings.update(first=str(options.first), last=str(options.last))
        file.write(json.dumps({"format": HEADER, "version": 1, "options": settings}) + "\n")
        for server in store.servers(count, None, False, cancel):
            if cancel.is_set():
                raise InterruptedError("Save cancelled.")
            row = asdict(server)
            row["icon_png"] = base64.b64encode(server.icon_png).decode("ascii") if server.icon_png else None
            file.write(json.dumps(row, ensure_ascii=False, allow_nan=False, separators=(",", ":")) + "\n")


def json_row(line: bytes) -> dict:
    if len(line) > MAX_LINE_BYTES:
        raise ValueError("A row in the scan file is too large.")
    value = json.loads(line.decode("utf-8"))
    if not isinstance(value, dict):
        raise ValueError("Invalid scan row.")
    return value


def data_options(header: dict) -> ScanOptions:
    if header["format"] != HEADER or header["version"] != 1:
        raise ValueError("Unsupported scan file.")
    data = header["options"]
    port = lambda option: str(data[option]) if data[option] is not None else None
    return ScanOptions.parse(data["first"], data["last"], port("java_port"), port("bedrock_port"),
                             str(data["timeout_ms"]), str(data["workers"]))


def bounded_number(value, name: str, *, optional: bool = True) -> int | None:
    if optional and value is None:
        return None
    if type(value) is not int or not 0 <= value <= 2**31 - 1:
        raise ValueError(f"Invalid {name} in the scan file.")
    return value


def data_server(row: dict, options: ScanOptions) -> ServerStatus:
    ip = IPv4Address(row["ip"])
    edition, port = row["edition"], row["port"]
    expected = {"Java": options.java_port, "Bedrock": options.bedrock_port}.get(edition)
    if not options.first <= ip <= options.last or type(port) is not int or port != expected:
        raise ValueError("The scan file contains an endpoint outside its saved settings.")
    if type(row["responding"]) is not bool:
        raise ValueError("Invalid response state in the scan file.")
    checked = row["checked_at"]
    if checked is not None and (type(checked) not in (int, float) or not 0 < checked <= 253402300799):
        raise ValueError("Invalid last check time in the scan file.")
    players = row["player_list"]
    names = players["players"]
    if not isinstance(names, list) or len(names) > MAX_PUBLISHED_PLAYERS or players["source"] not in ("Query", "Status Ping"):
        raise ValueError("Invalid player list in the scan file.")
    listing = PlayerList(tuple(Player(plain_text(item["name"], 64), plain_text(item["uuid"], 38)) for item in names),
                         bounded_number(players["total"], "player count"), players["source"])
    icon = row["icon_png"]
    return ServerStatus(str(ip), port, edition, plain_text(row["version"], 80),
                        bounded_number(row["players_online"], "player count"), bounded_number(row["players_max"], "player limit"),
                        bounded_number(row["ping_ms"], "ping", optional=False), plain_text(row["motd"], 512),
                        inline_icon(PNG_URI + icon) if isinstance(icon, str) else None, row["responding"], listing, checked)


def load_scan(path: Path, library: ServerLibrary | None, cancel: Event) -> LoadedScan:
    store = ResultStore(library)
    try:
        with path.open("rb") as file, store.writer() as db:
            options = data_options(json_row(file.readline(MAX_LINE_BYTES + 1)))
            batch, count = [], 0
            while line := file.readline(MAX_LINE_BYTES + 1):
                if cancel.is_set():
                    raise InterruptedError("Open cancelled.")
                batch.append(data_server(json_row(line), options))
                count += 1
                if len(batch) == PAGE_SIZE:
                    store.append(db, tuple(batch))
                    batch.clear()
            if batch:
                store.append(db, tuple(batch))
        return LoadedScan(store, options, count)
    except (KeyError, TypeError, AttributeError, RecursionError, sqlite3.IntegrityError) as error:
        store.close()
        raise ValueError("The scan file contains invalid or duplicate records.") from error
    except BaseException:
        store.close()
        raise
