"""Browse a scan in bounded SQLite pages with optional live filters."""

from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass
from ipaddress import IPv4Address
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from threading import Event
import time

from .library import ServerLibrary, ServerNotes
from .models import Player, PlayerList, ServerStatus

PAGE_SIZE = 128
SORT_KEYS = {
    None: (),
    "address": ("ip", "port"),
    "edition": ("edition",),
    "version": ("version_order",),
    "players": ("players_order",),
    "ping": ("ping_ms",),
    "checked": ("checked_at",),
    "motd": ("motd_order",),
}
PageKey = tuple[int | float | str, ...]


@dataclass(frozen=True, slots=True)
class ResultFilters:
    text: str = ""
    edition: str = ""
    version: str = ""
    max_ping: int | None = None
    min_players: int | None = None
    free_slots: bool = False
    favorites: bool = False
    tag: str = ""

    def where(self, through_id: int, annotated: bool) -> tuple[str, tuple]:
        clauses = ["r.id <= ?"]
        values = [through_id]
        if self.text:
            fields = ["r.address_text", "r.motd_order", "r.version_order"]
            if annotated:
                fields.extend(("n.tags_order", "n.note_order"))
            clauses.append("(" + " OR ".join(f"INSTR({field}, ?) > 0" for field in fields) + ")")
            values.extend([self.text.casefold()] * len(fields))
        if self.edition:
            clauses.append("r.edition = ?")
            values.append(self.edition)
        if self.version:
            clauses.append("INSTR(r.version_order, ?) > 0")
            values.append(self.version.casefold())
        if self.max_ping is not None:
            clauses.append("r.responding = 1 AND r.ping_ms <= ?")
            values.append(self.max_ping)
        if self.min_players is not None:
            clauses.append("r.responding = 1 AND r.players_online >= ?")
            values.append(self.min_players)
        if self.free_slots:
            clauses.append("r.responding = 1 AND r.players_online < r.players_max")
        if self.favorites:
            clauses.append("n.favorite = 1" if annotated else "0")
        if self.tag:
            clauses.append("INSTR(n.tags_order, ?) > 0" if annotated else "0")
            if annotated:
                values.append(self.tag.casefold())
        return " AND ".join(clauses), tuple(values)


def player_list_json(players: PlayerList) -> str | None:
    if players == PlayerList():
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
    notes: ServerNotes = ServerNotes()


class ResultStore:
    def __init__(self, library: ServerLibrary | None = None) -> None:
        self.library = library
        self.directory = TemporaryDirectory(prefix="minecraft-finder-", ignore_cleanup_errors=True)
        self.path = Path(self.directory.name) / "results.sqlite3"
        try:
            with closing(sqlite3.connect(self.path)) as db, db:
                db.execute("PRAGMA journal_mode = WAL")
                db.execute("""CREATE TABLE results (
                    id INTEGER PRIMARY KEY, ip INTEGER NOT NULL, port INTEGER NOT NULL, address_text TEXT NOT NULL,
                    edition TEXT NOT NULL, version TEXT NOT NULL, players_online INTEGER,
                    players_max INTEGER, ping_ms INTEGER NOT NULL, motd TEXT NOT NULL,
                    version_order TEXT NOT NULL, players_order INTEGER NOT NULL, motd_order TEXT NOT NULL,
                    icon_png BLOB, player_list TEXT, checked_at REAL NOT NULL, responding INTEGER NOT NULL,
                    UNIQUE (ip, port, edition)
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
                ip, port, address_text, edition, version, players_online, players_max, ping_ms, motd,
                version_order, players_order, motd_order, icon_png, player_list, checked_at, responding
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""", (
                (int(IPv4Address(server.ip)), server.port, server.address, server.edition, server.version,
                 server.players_online, server.players_max, server.ping_ms, server.motd, server.version.casefold(),
                 -1 if server.players_online is None else server.players_online, server.motd.casefold(),
                 server.icon_png, player_list_json(server.player_list), server.checked_at or 0, server.responding)
                for server in servers
            ))

    def page(
        self, through_id: int, *, sort: str | None = None, reverse: bool = False, after: PageKey | None = None,
        cancel: Event | None = None,
    ) -> list[ResultRow]:
        rows, _ = self.read_page(through_id, sort=sort, reverse=reverse, after=after, cancel=cancel, notes=False)
        return rows

    def read_page(
        self, through_id: int, *, sort: str | None = None, reverse: bool = False, after: PageKey | None = None,
        cancel: Event | None = None, filters: ResultFilters = ResultFilters(), notes: bool = True,
    ) -> tuple[list[ResultRow], int]:
        terms = tuple(f"r.{field}" for field in SORT_KEYS[sort])
        keys = (*terms, "r.id")
        direction = "DESC" if reverse else "ASC"
        order = ", ".join(f"{key} {direction}" for key in keys)
        with closing(sqlite3.connect(self.path.as_uri() + "?mode=ro", uri=True, timeout=0.3)) as db:
            if cancel is not None:
                db.set_progress_handler(cancel.is_set, 4096)
            annotated = notes and self.library is not None
            if annotated:
                db.execute("ATTACH DATABASE ? AS library", (self.library.path.as_uri() + "?mode=ro",))
            source = "results AS r"
            note_fields = "0, '', ''"
            if annotated:
                source += " LEFT JOIN library.notes AS n USING (ip, port, edition)"
                note_fields = "COALESCE(n.favorite, 0), COALESCE(n.tags, ''), COALESCE(n.note, '')"
            conditions, parameters = filters.where(through_id, annotated)
            db.execute("BEGIN")
            count = through_id if filters == ResultFilters() else db.execute(
                f"SELECT COUNT(*) FROM {source} WHERE {conditions}", parameters
            ).fetchone()[0]
            if after is not None:
                operator = "<" if reverse else ">"
                placeholders = ", ".join("?" for _ in keys)
                conditions += f" AND ({', '.join(keys)}) {operator} ({placeholders})"
                parameters += after
            fields = ", ".join(("r.id, r.ip, r.port, r.edition, r.version, r.players_online, r.players_max, r.ping_ms, r.motd",
                                "r.icon_png, r.responding, r.player_list, r.checked_at", note_fields, *terms))
            rows = db.execute(f"SELECT {fields} FROM {source} WHERE {conditions} ORDER BY {order} LIMIT ?",
                              (*parameters, PAGE_SIZE)).fetchall()
        return [
            ResultRow(row_id, ServerStatus(str(IPv4Address(ip)), port, edition, version, online, maximum, ping, motd,
                                          icon, bool(responding), stored_player_list(players), checked or None),
                      (*sort_values, row_id), ServerNotes(bool(favorite), tags, note))
            for row_id, ip, port, edition, version, online, maximum, ping, motd, icon, responding, players,
            checked, favorite, tags, note, *sort_values in rows
        ], count

    @staticmethod
    def refresh_targets(db: sqlite3.Connection, through_id: int, selected: tuple[int, ...] = ()
                        ) -> Iterator[tuple[int, str, int, str]]:
        if selected:
            placeholders = ",".join("?" for _ in selected)
            rows = db.execute(f"SELECT id, ip, port, edition FROM results WHERE id <= ? AND id IN ({placeholders}) ORDER BY id",
                              (through_id, *selected))
            for row_id, ip, port, edition in rows:
                yield row_id, str(IPv4Address(ip)), port, edition
            return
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
                db.execute("UPDATE results SET responding = 0, checked_at = ? WHERE id = ?", (time.time(), row_id))
                return
            db.execute("""UPDATE results SET version = ?, players_online = ?, players_max = ?, ping_ms = ?, motd = ?,
                          version_order = ?, players_order = ?, motd_order = ?, icon_png = ?, player_list = ?,
                          checked_at = ?, responding = 1 WHERE id = ?""", (
                server.version, server.players_online, server.players_max, server.ping_ms, server.motd,
                server.version.casefold(), -1 if server.players_online is None else server.players_online,
                server.motd.casefold(), server.icon_png, player_list_json(server.player_list),
                server.checked_at or time.time(), row_id,
            ))

    def set_player_list(self, row_id: int, players: PlayerList) -> None:
        with self.writer() as db, db:
            db.execute("UPDATE results SET player_list = ? WHERE id = ?", (player_list_json(players), row_id))

    def servers(self, through_id: int, sort: str | None, reverse: bool, cancel: Event | None = None) -> Iterator[ServerStatus]:
        after = None
        while rows := self.page(through_id, sort=sort, reverse=reverse, after=after, cancel=cancel):
            for row in rows:
                yield row.server
            after = rows[-1].key
