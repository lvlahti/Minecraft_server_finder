from pathlib import Path
from contextlib import closing
import sqlite3
from tempfile import TemporaryDirectory
from threading import Event
import unittest

from finder.models import Endpoint, ServerStatus
from finder.monitoring import AlertSettings, AlertTracker, Monitor, MonitorStore

ENDPOINT = Endpoint("127.0.0.1", 25565, "Java")


def reply(ping, players):
    return ServerStatus(ENDPOINT.host, ENDPOINT.port, ENDPOINT.edition, "Fixture", players, 10, ping, "Local")


class MonitoringTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "monitoring.sqlite3"
        self.store = MonitorStore(self.path)
        self.cancel = Event()

    def test_observations_and_alert_preferences_persist_across_stopped_periods(self):
        settings = AlertSettings(True, True, True)
        target = self.store.begin(ENDPOINT, "Test", 60, "first", settings)
        info = self.store.record(target.id, "first", 1000, reply(20, 2), self.cancel)
        self.assertEqual(info.first_seen, 1000)
        info = self.store.record(target.id, "first", 1060, None, self.cancel)
        self.assertFalse(info.last_online)
        info = self.store.record(target.id, "first", 1120, None, self.cancel)
        self.assertEqual(info.last_checked, 1120)
        self.store.end(target.id, "first")
        self.assertIsNone(self.store.record(target.id, "first", 1180, reply(1000, 1000), self.cancel))

        reopened = Monitor(self.path)
        self.addCleanup(reopened.close)
        self.assertEqual(reopened.status(ENDPOINT), "Unknown")
        self.assertEqual(reopened.summaries[ENDPOINT].alerts, settings)
        target2 = self.store.begin(ENDPOINT, "Test", 60, "second")
        self.assertEqual(target2.id, target.id)
        info = self.store.record(target.id, "second", 10000, reply(40, 7), self.cancel)
        self.assertEqual(info.last_checked, 10000)
        info = self.store.record(target.id, "second", 10060, reply(60, 3), self.cancel)
        self.assertEqual((info.average_ping, info.peak_players), (40, 7))
        self.assertEqual((info.first_seen, info.last_seen, info.last_checked), (1000, 10060, 10060))
        info = self.store.record(target.id, "second", 11000, None, self.cancel)
        self.assertEqual(info.last_seen, 10060)
        checks, events = self.store.history(target.id, None, None)
        self.assertEqual([bool(check.linked) for check in reversed(checks)], [False, True, True, False, True, False])
        self.assertEqual([(event.first, event.last, event.recovered) for event in events],
                         [(11000, 11000, None), (1060, 1120, None)])

    def test_downtime_records_the_next_observed_recovery_and_excludes_cancelled_check(self):
        target = self.store.begin(ENDPOINT, "Test", 60, "run")
        self.store.record(target.id, "run", 2000, None, self.cancel)
        self.store.record(target.id, "run", 2060, reply(20, 2), self.cancel)
        self.cancel.set()
        self.assertIsNone(self.store.record(target.id, "run", 2120, None, self.cancel))
        checks, events = self.store.history(target.id, None, None)
        self.assertEqual(len(checks), 2)
        self.assertEqual((events[0].first, events[0].recovered), (2000, 2060))
        history_before, _ = self.store.history(target.id, checks[0].id, None)
        self.assertEqual([check.checked for check in history_before], [2000])

    def test_existing_v15_monitor_retains_observations_after_schema_update(self):
        path = self.path.with_name("older.sqlite3")
        with closing(sqlite3.connect(path)) as db, db:
            db.executescript("""
                CREATE TABLE targets (
                    id INTEGER PRIMARY KEY, host TEXT NOT NULL, port INTEGER NOT NULL, edition TEXT NOT NULL,
                    name TEXT NOT NULL, interval INTEGER NOT NULL, run TEXT, last_run TEXT,
                    first_seen REAL, last_seen REAL, last_checked REAL, last_online INTEGER,
                    up_seconds REAL NOT NULL DEFAULT 0, seen_seconds REAL NOT NULL DEFAULT 0,
                    ping_sum INTEGER NOT NULL DEFAULT 0, ping_count INTEGER NOT NULL DEFAULT 0, peak_players INTEGER,
                    UNIQUE(host, port, edition)
                );
                INSERT INTO targets VALUES (1, '127.0.0.1', 25565, 'Java', 'Original', 60, NULL, 'older',
                    100, 160, 160, 1, 60, 60, 40, 2, 4);
            """)
        summary = MonitorStore(path).summaries()[ENDPOINT]
        self.assertEqual((summary.name, summary.last_seen, summary.average_ping, summary.peak_players), ("Original", 160, 20, 4))
        self.assertEqual(summary.alerts, AlertSettings())

    def test_notifications_require_transitions_and_two_adjacent_failures(self):
        tracker = AlertTracker()
        settings = AlertSettings(True, True, True)
        def check(online, room, checked):
            return tracker.observe(online, room, checked, 60, settings)
        self.assertEqual(check(True, False, 100), ())
        self.assertEqual(check(True, True, 160), ("A player slot opened",))
        self.assertEqual(check(False, None, 220), ())
        self.assertEqual(check(True, True, 280), ())
        self.assertEqual(check(False, None, 340), ())
        self.assertEqual(check(False, None, 400), ("Two checks received no reply",))
        self.assertEqual(check(False, None, 460), ())
        self.assertEqual(check(True, True, 520), ("Responding again",))
        self.assertEqual(check(False, None, 580), ())
        self.assertEqual(check(False, None, 1000), ())
