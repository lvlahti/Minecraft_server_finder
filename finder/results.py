"""Keep every discovered server on disk and read only the visible page."""

from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass
from ipaddress import IPv4Address
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from threading import Event

from .models import AuthMode, Player, PlayerList, ServerStatus

PAGE_SIZE = 128
SORT_KEYS = {
    None: (),
    "address": ("ip", "port"),
    "edition": ("edition",),
    "version": ("version_order",),
    "players": ("players_order",),
    "ping": ("ping_ms",),
    "auth": ("auth_mode",),
    "motd": ("motd_order",),
}
PageKey = tuple[int | str, ...]


def player_list_json(players: PlayerList) -> str | None:
    if not players.players and players.total is None and players.source == "Status Ping":
        return None
    return json.dumps((players.source, players.total, [(player.name, player.uuid) for player in players.players]),
                      ensure_ascii=False, separators=(",", ":"))


def stored_player_list(value: str | None) -> PlayerList:
    if value is None:
        return PlayerList()
    source, total, players = json.loads(value)
    return PlayerList(tuple(Player(name, identity) for name, identity in players), total, source)


@dataclass(frozen=True, slots=True)
class ResultRow:
    id: int
    server: ServerStatus
    key: PageKey


class ResultStore:
    def __init__(self) -> None:
        self.directory = TemporaryDirectory(prefix="minecraft-finder-", ignore_cleanup_errors=True)
        self.path = Path(self.directory.name) / "results.sqlite3"
        try:
            with closing(sqlite3.connect(self.path)) as db, db:
                db.execute("PRAGMA journal_mode = WAL")
                db.execute("""CREATE TABLE results (
                    id INTEGER PRIMARY KEY, ip INTEGER NOT NULL, port INTEGER NOT NULL,
                    edition TEXT NOT NULL, version TEXT NOT NULL, players_online INTEGER,
                    players_max INTEGER, ping_ms INTEGER NOT NULL, motd TEXT NOT NULL,
                    version_order TEXT NOT NULL, players_order INTEGER NOT NULL, motd_order TEXT NOT NULL,
                    icon_png BLOB, player_list TEXT, auth_mode TEXT NOT NULL DEFAULT 'Not Checked',
                    responding INTEGER NOT NULL DEFAULT 1
                )""")
                for column, keys in SORT_KEYS.items():
                    if keys:
                        db.execute(f"CREATE INDEX results_{column} ON results ({', '.join((*keys, 'id'))})")
        except (OSError, sqlite3.Error):
            self.close()
            raise

    def close(self) -> None:
        self.directory.cleanup()

    @contextmanager
    def writer(self) -> Iterator[sqlite3.Connection]:
        with closing(sqlite3.connect(self.path)) as db:
            db.execute("PRAGMA synchronous = NORMAL")
            yield db

    @staticmethod
    def append(db: sqlite3.Connection, servers: tuple[ServerStatus, ...]) -> None:
        with db:
            db.executemany("""INSERT INTO results (
                ip, port, edition, version, players_online, players_max, ping_ms, motd,
                version_order, players_order, motd_order, icon_png, player_list
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""", (
                (int(IPv4Address(server.ip)), server.port, server.edition, server.version, server.players_online,
                 server.players_max, server.ping_ms, server.motd, server.version.casefold(),
                 -1 if server.players_online is None else server.players_online, server.motd.casefold(), server.icon_png,
                 player_list_json(server.player_list))
                for server in servers
            ))

    def page(
        self, through_id: int, *, sort: str | None = None, reverse: bool = False, after: PageKey | None = None,
        cancel: Event | None = None,
    ) -> list[ResultRow]:
        terms = SORT_KEYS[sort]
        keys = (*terms, "id")
        direction = "DESC" if reverse else "ASC"
        order = ", ".join(f"{key} {direction}" for key in keys)
        fields = ", ".join(("id, ip, port, edition, version, players_online, players_max, ping_ms, motd",
                            "icon_png, responding, player_list, auth_mode", *terms))
        filters = "id <= ?"
        parameters = (through_id,)
        if after is not None:
            operator = "<" if reverse else ">"
            placeholders = ", ".join("?" for _ in keys)
            filters += f" AND ({', '.join(keys)}) {operator} ({placeholders})"
            parameters += after
        with closing(sqlite3.connect(self.path.as_uri() + "?mode=ro", uri=True, timeout=0.1)) as db:
            if cancel is not None:
                db.set_progress_handler(cancel.is_set, 4096)
            rows = db.execute(f"SELECT {fields} FROM results WHERE {filters} ORDER BY {order} LIMIT ?",
                              (*parameters, PAGE_SIZE)).fetchall()
        return [
            ResultRow(row_id, ServerStatus(str(IPv4Address(ip)), port, edition, version, online, maximum, ping, motd,
                                          icon, bool(responding), stored_player_list(players), AuthMode(auth)),
                      (*sort_values, row_id))
            for row_id, ip, port, edition, version, online, maximum, ping, motd, icon, responding, players, auth, *sort_values in rows
        ]

    @staticmethod
    def refresh_targets(db: sqlite3.Connection, through_id: int) -> Iterator[tuple[int, str, int, str]]:
        after = 0
        while rows := db.execute("SELECT id, ip, port, edition FROM results WHERE id > ? AND id <= ? ORDER BY id LIMIT ?",
                                 (after, through_id, PAGE_SIZE)).fetchall():
            for row_id, ip, port, edition in rows:
                yield row_id, str(IPv4Address(ip)), port, edition
            after = rows[-1][0]

    @staticmethod
    def update_status(db: sqlite3.Connection, row_id: int, server: ServerStatus | None) -> None:
        with db:
            if server is None:
                db.execute("UPDATE results SET responding = 0 WHERE id = ?", (row_id,))
                return
            db.execute("""UPDATE results SET version = ?, players_online = ?, players_max = ?, ping_ms = ?, motd = ?,
                          version_order = ?, players_order = ?, motd_order = ?, icon_png = ?, player_list = ?, responding = 1
                          WHERE id = ?""", (
                server.version, server.players_online, server.players_max, server.ping_ms, server.motd,
                server.version.casefold(), -1 if server.players_online is None else server.players_online,
                server.motd.casefold(), server.icon_png, player_list_json(server.player_list), row_id,
            ))

    def set_player_list(self, row_id: int, players: PlayerList) -> None:
        # A manual refresh has its own total, which can differ from the main grid's last scan.
        with self.writer() as db, db:
            db.execute("UPDATE results SET player_list = ? WHERE id = ?", (player_list_json(players), row_id))

    def set_auth_mode(self, row_id: int, mode: AuthMode) -> None:
        with self.writer() as db, db:
            db.execute("UPDATE results SET auth_mode = ? WHERE id = ?", (mode.value, row_id))

    def servers(self, through_id: int, sort: str | None, reverse: bool, cancel: Event | None = None) -> Iterator[ServerStatus]:
        after = None
        while rows := self.page(through_id, sort=sort, reverse=reverse, after=after, cancel=cancel):
            for row in rows:
                yield row.server
            after = rows[-1].key
