"""Persist observations from explicitly selected Minecraft servers."""

from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import closing, contextmanager
from dataclasses import dataclass, field
from pathlib import Path
import sqlite3
from threading import Event
import time
from uuid import uuid4

from .inspection import check_status
from .models import Endpoint, ServerStatus

DEFAULT_INTERVAL = 60
MONITOR_WORKERS = 4
HISTORY_PAGE_SIZE = 180


@dataclass(frozen=True, slots=True)
class AlertSettings:
    offline: bool = False
    recovery: bool = False
    room: bool = False


def adjacent(checked: float, previous: float | None, interval: int) -> bool:
    return previous is not None and 0 < checked - previous <= interval * 1.5 + 2


@dataclass(slots=True)
class AlertTracker:
    previous: float | None = None
    failures: int = 0
    room: bool | None = None

    def observe(self, reached: bool, room: bool | None, checked: float, interval: int,
                settings: AlertSettings) -> tuple[str, ...]:
        if not adjacent(checked, self.previous, interval):
            self.failures, self.room = 0, None
        self.previous = checked
        messages = []
        if reached:
            if self.failures >= 2 and settings.recovery:
                messages.append("Responding again")
            if self.room is False and room is True and settings.room:
                messages.append("A player slot opened")
            self.failures, self.room = 0, room
        else:
            self.failures += 1
            self.room = None
            if self.failures == 2 and settings.offline:
                messages.append("Two checks received no reply")
        return tuple(messages)


@dataclass(frozen=True, slots=True)
class Summary:
    id: int
    endpoint: Endpoint
    name: str
    interval: int
    run: str | None
    last_run: str | None
    first_seen: float | None
    last_seen: float | None
    last_checked: float | None
    last_online: int | None
    average_ping: float | None
    peak_players: int | None
    alerts: AlertSettings

    @classmethod
    def from_row(cls, row: sqlite3.Row) -> "Summary":
        return cls(row["id"], Endpoint(row["host"], row["port"], row["edition"]), row["name"], row["interval"],
                   row["run"], row["last_run"], row["first_seen"], row["last_seen"], row["last_checked"],
                   row["last_online"], row["ping_sum"] / row["ping_count"] if row["ping_count"] else None,
                   row["peak_players"], AlertSettings(bool(row["alert_offline"]), bool(row["alert_recovery"]),
                                                     bool(row["alert_room"])))


@dataclass(frozen=True, slots=True)
class Check:
    id: int
    checked: float
    online: int
    ping: int | None
    players: int | None
    linked: int


@dataclass(frozen=True, slots=True)
class Downtime:
    id: int
    run: str
    first: float
    last: float
    recovered: float | None


class MonitorStore:
    def __init__(self, path: Path) -> None:
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.execute("PRAGMA journal_mode = WAL")
            db.executescript("""
                CREATE TABLE IF NOT EXISTS targets (
                    id INTEGER PRIMARY KEY, host TEXT NOT NULL, port INTEGER NOT NULL, edition TEXT NOT NULL,
                    name TEXT NOT NULL, interval INTEGER NOT NULL, run TEXT, last_run TEXT,
                    first_seen REAL, last_seen REAL, last_checked REAL, last_online INTEGER,
                    ping_sum INTEGER NOT NULL DEFAULT 0, ping_count INTEGER NOT NULL DEFAULT 0, peak_players INTEGER,
                    alert_offline INTEGER NOT NULL DEFAULT 0, alert_recovery INTEGER NOT NULL DEFAULT 0,
                    alert_room INTEGER NOT NULL DEFAULT 0,
                    UNIQUE(host, port, edition)
                );
                CREATE TABLE IF NOT EXISTS checks (
                    id INTEGER PRIMARY KEY, target INTEGER NOT NULL, checked REAL NOT NULL,
                    online INTEGER NOT NULL, ping INTEGER, players INTEGER, linked INTEGER NOT NULL
                );
                CREATE INDEX IF NOT EXISTS checks_by_target ON checks(target, id);
                CREATE TABLE IF NOT EXISTS downtime (
                    id INTEGER PRIMARY KEY, target INTEGER NOT NULL, run TEXT NOT NULL,
                    first_failed REAL NOT NULL, last_failed REAL NOT NULL, recovered REAL
                );
                CREATE INDEX IF NOT EXISTS downtime_by_target ON downtime(target, id);
            """)
            db.execute("BEGIN IMMEDIATE")
            columns = {row["name"] for row in db.execute("PRAGMA table_info(targets)")}
            for name in ("alert_offline", "alert_recovery", "alert_room"):
                if name not in columns:
                    db.execute(f"ALTER TABLE targets ADD COLUMN {name} INTEGER NOT NULL DEFAULT 0")

    @contextmanager
    def connect(self):
        with closing(sqlite3.connect(self.path, timeout=0.3)) as db, db:
            db.row_factory = sqlite3.Row
            yield db

    def summaries(self) -> dict[Endpoint, Summary]:
        with self.connect() as db:
            summaries = [Summary.from_row(row) for row in db.execute("SELECT * FROM targets ORDER BY id")]
        return {summary.endpoint: summary for summary in summaries}

    def begin(self, endpoint: Endpoint, name: str, interval: int, run: str,
              alerts: AlertSettings = AlertSettings()) -> Summary:
        with self.connect() as db:
            row = db.execute("""
                INSERT INTO targets (host, port, edition, name, interval, run, alert_offline, alert_recovery, alert_room)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(host, port, edition) DO UPDATE SET
                    name = excluded.name, interval = excluded.interval, run = excluded.run,
                    alert_offline = excluded.alert_offline, alert_recovery = excluded.alert_recovery,
                    alert_room = excluded.alert_room
                RETURNING *
            """, (endpoint.host, endpoint.port, endpoint.edition, name, interval, run,
                  alerts.offline, alerts.recovery, alerts.room)).fetchone()
            return Summary.from_row(row)

    def end(self, target: int, run: str) -> None:
        with self.connect() as db:
            db.execute("UPDATE targets SET run = NULL WHERE id = ? AND run = ?", (target, run))

    def record(self, target: int, run: str, checked: float, reply: ServerStatus | None, cancel: Event) -> Summary | None:
        if cancel.is_set():
            return None
        online = int(reply is not None)
        ping, players = (reply.ping_ms, reply.players_online) if reply is not None else (None, None)
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            previous = db.execute("SELECT * FROM targets WHERE id = ? AND run = ?", (target, run)).fetchone()
            if previous is None or cancel.is_set():
                return None

            linked = previous["last_run"] == run and adjacent(checked, previous["last_checked"], previous["interval"])
            db.execute("INSERT INTO checks (target, checked, online, ping, players, linked) VALUES (?, ?, ?, ?, ?, ?)",
                       (target, checked, online, ping, players, linked))
            if linked and not previous["last_online"]:
                db.execute("""
                    UPDATE downtime SET last_failed = COALESCE(?, last_failed), recovered = ?
                    WHERE id = (SELECT id FROM downtime WHERE target = ? ORDER BY id DESC LIMIT 1)
                """, (checked if not online else None, checked if online else None, target))
            elif not online:
                db.execute("INSERT INTO downtime (target, run, first_failed, last_failed) VALUES (?, ?, ?, ?)",
                           (target, run, checked, checked))

            seen = checked if online else None
            row = db.execute("""
                UPDATE targets SET last_checked = ?, last_online = ?, last_run = ?,
                    first_seen = COALESCE(first_seen, ?), last_seen = COALESCE(?, last_seen),
                    ping_sum = ping_sum + ?, ping_count = ping_count + ?,
                    peak_players = CASE WHEN ? IS NULL THEN peak_players
                                        ELSE MAX(COALESCE(peak_players, 0), ?) END
                WHERE id = ? RETURNING *
            """, (checked, online, run, seen, seen, ping or 0, ping is not None,
                  players, players, target)).fetchone()
            return Summary.from_row(row)

    def history(self, target: int, checks_before: int | None, downtime_before: int | None
                ) -> tuple[tuple[Check, ...], tuple[Downtime, ...]]:
        with self.connect() as db:
            checks = tuple(Check(*row) for row in db.execute("""
                SELECT id, checked, online, ping, players, linked FROM checks
                WHERE target = ? AND id < ? ORDER BY id DESC LIMIT ?
            """, (target, checks_before or 2**63 - 1, HISTORY_PAGE_SIZE + 1)))
            events = tuple(Downtime(*row) for row in db.execute("""
                SELECT id, run, first_failed, last_failed, recovered FROM downtime
                WHERE target = ? AND id < ? ORDER BY id DESC LIMIT ?
            """, (target, downtime_before or 2**63 - 1, HISTORY_PAGE_SIZE + 1)))
        return checks, events


@dataclass(slots=True)
class Schedule:
    summary: Summary
    run: str
    due: float
    cancel: Event = field(default_factory=Event)
    alerts: AlertTracker = field(default_factory=AlertTracker)


class Monitor:
    """Schedule bounded status checks while this app is open."""

    def __init__(self, path: Path) -> None:
        self.store = MonitorStore(path)
        self.summaries = self.store.summaries()
        self.active: dict[Endpoint, Schedule] = {}
        self.pending: dict[Endpoint, tuple[Schedule, Future[tuple[Summary | None, bool | None]]]] = {}
        self.errors: set[Endpoint] = set()
        self.pool = ThreadPoolExecutor(max_workers=MONITOR_WORKERS, thread_name_prefix="finder-monitor")
        self.revision = 0

    def start(self, endpoint: Endpoint, name: str, interval: int, alerts: AlertSettings = AlertSettings()) -> None:
        if endpoint in self.active:
            return
        run = uuid4().hex
        summary = self.store.begin(endpoint, name or endpoint.address, interval, run, alerts)
        self.summaries[endpoint] = summary
        self.active[endpoint] = Schedule(summary, run, time.monotonic())
        self.errors.discard(endpoint)
        self.revision += 1

    def stop(self, endpoint: Endpoint) -> None:
        if (schedule := self.active.pop(endpoint, None)) is not None:
            schedule.cancel.set()
            self.errors.discard(endpoint)
            self.revision += 1
            self.store.end(schedule.summary.id, schedule.run)

    def status(self, endpoint: Endpoint | None) -> str:
        schedule = self.active.get(endpoint)
        if schedule is None or endpoint in self.errors:
            return "Unknown"
        summary = self.summaries[endpoint]
        if summary.last_run != schedule.run:
            return "Collecting Data"
        age = time.time() - summary.last_checked
        if not 0 <= age <= schedule.summary.interval * 1.5 + 2:
            return "Unknown"
        return "Online" if summary.last_online else "Offline"

    def poll(self) -> tuple[str, ...]:
        alerts = []
        for endpoint, (schedule, future) in tuple(self.pending.items()):
            if not future.done():
                continue
            del self.pending[endpoint]
            if self.active.get(endpoint) is not schedule:
                continue
            self.revision += 1
            try:
                summary, room = future.result()
            except Exception:
                self.errors.add(endpoint)
                schedule.alerts = AlertTracker()
            else:
                if summary is not None:
                    self.summaries[endpoint] = summary
                    self.errors.discard(endpoint)
                    alerts.extend(f"{endpoint.address} — {event}" for event in schedule.alerts.observe(
                        bool(summary.last_online), room, summary.last_checked, summary.interval, summary.alerts))
                else:
                    self.active.pop(endpoint, None)

        free = MONITOR_WORKERS - len(self.pending)
        if not free or not self.active:
            return tuple(alerts)
        now = time.monotonic()
        ready = [schedule for endpoint, schedule in self.active.items() if endpoint not in self.pending and schedule.due <= now]
        for schedule in sorted(ready, key=lambda item: item.due)[:free]:
            endpoint = schedule.summary.endpoint
            schedule.due = now + schedule.summary.interval
            self.pending[endpoint] = schedule, self.pool.submit(self.check, schedule)
        return tuple(alerts)

    def check(self, schedule: Schedule) -> tuple[Summary | None, bool | None]:
        if schedule.cancel.is_set():
            return None, None
        reply = check_status(schedule.summary.endpoint, details=False)
        room = None
        if reply is not None and reply.players_online is not None and reply.players_max:
            room = reply.players_online < reply.players_max
        return self.store.record(schedule.summary.id, schedule.run, time.time(), reply, schedule.cancel), room

    def close(self) -> None:
        for schedule in self.active.values():
            schedule.cancel.set()
        self.active.clear()
        self.pool.shutdown(wait=False, cancel_futures=True)
