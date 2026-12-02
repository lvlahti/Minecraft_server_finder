from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import unittest

from finder.library import ServerLibrary, ServerNotes, saved_java_addresses
from finder.minecraft import add_java_servers
from finder.models import Endpoint, Player, PlayerList, ScanOptions, ServerStatus
from finder.results import PAGE_SIZE, ResultFilters, ResultStore
from finder.snapshots import load_scan, save_scan
from test_icons import png


def response(ip="127.0.0.1", port=25565, edition="Java", **changes):
    status = ServerStatus(ip, port, edition, "Paper 1.21.11", 5, 10, 29, "World", checked_at=1785570000.25)
    return replace(status, **changes)


class ResultTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)
        self.library = ServerLibrary(self.directory / "library.sqlite3")
        self.store = ResultStore(self.library)
        self.addCleanup(self.store.close)

    def test_search_filters_all_rows_and_persists_notes(self):
        favorites = response("127.0.0.2", motd="世界", ping_ms=33)
        with self.store.writer() as db:
            self.store.append(db, tuple(response(port=25000 + index, edition="Bedrock") for index in range(PAGE_SIZE + 1)))
            self.store.append(db, (favorites, response("127.0.0.3", motd="世界", responding=False),
                                   response("127.0.0.4", motd="世界", ping_ms=201)))
        endpoint = favorites.endpoint
        note = ServerNotes(True, "Friends, Weekend", "Castle")
        self.library.save(endpoint, note)
        count = PAGE_SIZE + 4
        filters = ResultFilters(text="世界", version="paper", edition="Java", max_ping=80, min_players=4,
                                free_slots=True, favorites=True, tag="WEEKEND")
        rows, total = self.store.read_page(count, filters=filters)
        self.assertEqual(total, 1)
        self.assertEqual((rows[0].server, rows[0].notes), (favorites, note))
        self.assertEqual(self.store.read_page(count, filters=ResultFilters(text="Castle"))[1], 1)
        self.assertEqual(self.store.read_page(count, filters=ResultFilters(text="127.0.0.2:25565"))[1], 1)
        opened = ResultStore(ServerLibrary(self.library.path))
        self.addCleanup(opened.close)
        with opened.writer() as db:
            opened.append(db, (favorites,))
        self.assertEqual(opened.read_page(1)[0][0].notes, note)

    def test_filtered_page_cursor_retains_the_total(self):
        all_rows = tuple(response(port=25000 + index, motd="Match" if index % 2 == 0 else "Others")
                         for index in range(PAGE_SIZE * 2 + 5))
        with self.store.writer() as db:
            self.store.append(db, all_rows)
        filters = ResultFilters(text="Match")
        first, total = self.store.read_page(len(all_rows), filters=filters, sort="address")
        second, across = self.store.read_page(len(all_rows), filters=filters, sort="address", after=first[-1].key)
        self.assertEqual((len(first) + len(second), total, across), (PAGE_SIZE + 3, PAGE_SIZE + 3, PAGE_SIZE + 3))
        self.assertEqual([row.server for row in first + second], list(all_rows[::2]))

    def test_profile_marker_uses_the_active_java_list(self):
        game = self.directory / "game"
        game.mkdir()
        self.assertEqual(add_java_servers(game, (response(),)), 1)
        signature, addresses = saved_java_addresses(game, None)
        self.assertEqual(addresses, {Endpoint("127.0.0.1", 25565, "Java")})
        self.assertIsNone(saved_java_addresses(game, signature))
        other = self.directory / "other"
        other.mkdir()
        self.assertEqual(saved_java_addresses(other, signature)[1], frozenset())

    def test_snapshot_round_trip_preserves_full_status_and_refuses_outside_endpoints(self):
        options = ScanOptions.parse("127.0.0.1", "127.0.0.2", "25565", None, "1000", "12")
        listing = PlayerList((Player("Alpha", "525054a6-8886-4765-a239-4673a846aefd"),), 5)
        found = (response(icon_png=png(), motd="世界", player_list=listing),
                 response("127.0.0.2", responding=False))
        with self.store.writer() as db:
            self.store.append(db, found)
        path = self.directory / "results.mcscan"
        save_scan(path, self.store, len(found), options, Event())
        reopened = load_scan(path, self.library, Event())
        self.addCleanup(reopened.store.close)
        self.assertEqual((reopened.found, reopened.options), (len(found), options))
        self.assertEqual(tuple(reopened.store.servers(reopened.found, None, False)), found)
        lines = path.read_text(encoding="utf-8").splitlines()
        row = json.loads(lines[1])
        row["ip"] = "127.0.0.3"
        path.write_text(lines[0] + "\n" + json.dumps(row) + "\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "outside"):
            load_scan(path, self.library, Event())
