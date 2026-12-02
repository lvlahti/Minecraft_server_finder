import csv
from collections.abc import Iterable
from contextlib import closing, contextmanager
from dataclasses import dataclass
from ipaddress import IPv4Address
from pathlib import Path
import sqlite3
from tempfile import NamedTemporaryFile
from threading import Event

from .models import ScanOptions, ServerStatus

HISTORY_LIMIT = 20


@dataclass(frozen=True, slots=True)
class ScanRecord:
    started_at: str
    options: ScanOptions
    checked: int
    found: int
    elapsed: int
    outcome: str


def save_record(path: Path, record: ScanRecord) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    options = record.options
    with closing(sqlite3.connect(path, timeout=1)) as db, db:
        db.execute("""CREATE TABLE IF NOT EXISTS scans (
            id INTEGER PRIMARY KEY, started_at TEXT NOT NULL,
            first_ip TEXT NOT NULL, last_ip TEXT NOT NULL,
            java_port INTEGER, bedrock_port INTEGER, timeout_ms INTEGER NOT NULL,
            workers INTEGER NOT NULL, checked INTEGER NOT NULL, found INTEGER NOT NULL,
            elapsed INTEGER NOT NULL, outcome TEXT NOT NULL
        )""")
        db.execute("""INSERT INTO scans (
            started_at, first_ip, last_ip, java_port, bedrock_port, timeout_ms,
            workers, checked, found, elapsed, outcome
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""", (
            record.started_at, str(options.first), str(options.last), options.java_port,
            options.bedrock_port, options.timeout_ms, options.workers, record.checked,
            record.found, record.elapsed, record.outcome,
        ))
        db.execute("DELETE FROM scans WHERE id NOT IN (SELECT id FROM scans ORDER BY id DESC LIMIT ?)", (HISTORY_LIMIT,))


def load_records(path: Path) -> list[ScanRecord]:
    if not path.is_file():
        return []
    with closing(sqlite3.connect(path, timeout=1)) as db:
        rows = db.execute("""SELECT started_at, first_ip, last_ip, java_port, bedrock_port,
            timeout_ms, workers, checked, found, elapsed, outcome
            FROM scans ORDER BY id DESC LIMIT ?""", (HISTORY_LIMIT,)).fetchall()
    return [
        ScanRecord(started_at, ScanOptions(IPv4Address(first), IPv4Address(last), java, bedrock, timeout, workers),
                   checked, found, elapsed, outcome)
        for started_at, first, last, java, bedrock, timeout, workers, checked, found, elapsed, outcome in rows
    ]


def csv_text(value: str) -> str:
    # Server-supplied text must stay literal when the CSV is opened in a spreadsheet.
    return "'" + value if value.startswith(("=", "+", "-", "@")) else value


@contextmanager
def atomic_text(path: Path, encoding: str, cancel: Event | None):
    temp = None
    try:
        with NamedTemporaryFile(mode="w", encoding=encoding, newline="", dir=path.parent,
                                prefix=".minecraft-servers-", suffix=".tmp", delete=False) as file:
            temp = Path(file.name)
            yield file
        if cancel is not None and cancel.is_set():
            raise InterruptedError("File write cancelled.")
        temp.replace(path)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)


def export_csv(path: Path, servers: Iterable[ServerStatus], cancel: Event | None = None) -> None:
    with atomic_text(path, "utf-8-sig", cancel) as file:
        writer = csv.writer(file)
        writer.writerow(("Address", "Edition", "Version", "Players online", "Player limit", "Ping (ms)", "Message"))
        for server in servers:
            if cancel is not None and cancel.is_set():
                raise InterruptedError("Export cancelled.")
            writer.writerow((server.address, server.edition, csv_text(server.version), server.players_online,
                             server.players_max, server.ping_ms if server.responding else None, csv_text(server.motd)))
