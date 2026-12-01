from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import unittest

from finder.models import Endpoint, ServerStatus
from finder.monitoring import Monitor, MonitorStore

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

    def test_observed_uptime_persists_without_counting_stopped_time_or_missed_checks(self):
        target = self.store.begin(ENDPOINT, "Test", 60, "first")
        info = self.store.record(target.id, "first", 1000, reply(20, 2), self.cancel)
        self.assertIsNone(info.uptime)
        info = self.store.record(target.id, "first", 1060, None, self.cancel)
        self.assertEqual(info.uptime, 50)
        info = self.store.record(target.id, "first", 1120, None, self.cancel)
        self.assertEqual(info.uptime, 25)
        self.store.end(target.id, "first")
        self.assertIsNone(self.store.record(target.id, "first", 1180, reply(1000, 1000), self.cancel))

        reopened = Monitor(self.path)
        self.addCleanup(reopened.close)
        self.assertEqual(reopened.status(ENDPOINT), "Unknown")
        self.assertEqual(reopened.uptime(ENDPOINT), "25.0%")
        target2 = self.store.begin(ENDPOINT, "Test", 60, "second")
        self.assertEqual(target2.id, target.id)
        info = self.store.record(target.id, "second", 10000, reply(40, 7), self.cancel)
        self.assertEqual(info.uptime, 25)
        info = self.store.record(target.id, "second", 10060, reply(60, 3), self.cancel)
        self.assertEqual((info.uptime, info.average_ping, info.peak_players), (50, 40, 7))
        self.assertEqual((info.first_seen, info.last_seen, info.last_checked), (1000, 10060, 10060))
        info = self.store.record(target.id, "second", 11000, None, self.cancel)
        self.assertEqual(info.uptime, 50)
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
