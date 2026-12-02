"""Local notes and the addresses visible in the selected Java game profile."""

from contextlib import closing
from dataclasses import dataclass
from ipaddress import IPv4Address
from pathlib import Path
import sqlite3

from .minecraft import MinecraftImportError, java_address, load_java_servers, server_file
from .models import Endpoint


@dataclass(frozen=True, slots=True)
class ServerNotes:
    favorite: bool = False
    tags: str = ""
    note: str = ""


class ServerLibrary:
    def __init__(self, path: Path) -> None:
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(path, timeout=0.3)) as db, db:
            db.execute("PRAGMA journal_mode = WAL")
            db.execute("""
                CREATE TABLE IF NOT EXISTS notes (
                    ip INTEGER NOT NULL, port INTEGER NOT NULL, edition TEXT NOT NULL, favorite INTEGER NOT NULL,
                    tags TEXT NOT NULL, note TEXT NOT NULL, tags_order TEXT NOT NULL, note_order TEXT NOT NULL,
                    PRIMARY KEY (ip, port, edition)
                ) WITHOUT ROWID
            """)

    def save(self, endpoint: Endpoint, notes: ServerNotes) -> None:
        key = (int(IPv4Address(endpoint.host)), endpoint.port, endpoint.edition)
        with closing(sqlite3.connect(self.path, timeout=0.3)) as db, db:
            if notes == ServerNotes():
                db.execute("DELETE FROM notes WHERE ip = ? AND port = ? AND edition = ?", key)
            else:
                db.execute("""
                    INSERT INTO notes VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT (ip, port, edition) DO UPDATE SET favorite = excluded.favorite, tags = excluded.tags,
                        note = excluded.note, tags_order = excluded.tags_order, note_order = excluded.note_order
                """, (*key, notes.favorite, notes.tags, notes.note, notes.tags.casefold(), notes.note.casefold()))


JavaSignature = tuple[str, int, int]


def saved_java_addresses(directory: Path, previous: JavaSignature | None
                         ) -> tuple[JavaSignature, frozenset[Endpoint]] | None:
    signature = (str(directory), 0, 0)
    addresses = set()
    try:
        path = server_file(directory)
        metadata = path.stat()
        signature = (str(path), metadata.st_mtime_ns, metadata.st_size)
        if signature == previous:
            return None
        entries = load_java_servers(directory).servers
    except (OSError, ValueError, MinecraftImportError):
        return (signature, frozenset()) if signature != previous else None
    for entry in entries:
        try:
            host, port = java_address(entry.address.strip())
            host = str(IPv4Address(host))
        except ValueError:
            continue
        addresses.add(Endpoint(host, port, "Java"))
    return signature, frozenset(addresses)
