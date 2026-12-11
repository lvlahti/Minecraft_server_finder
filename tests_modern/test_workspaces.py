import json
import os
from pathlib import Path
from socketserver import BaseRequestHandler, TCPServer
from tempfile import TemporaryDirectory
from threading import Thread
from unittest import TestCase
from unittest.mock import Mock, patch

from paramiko import RSAKey
from PySide6.QtCore import QSettings, QTime
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from finder.operator_bridge import OfflinePlayer, OperatorPlayer, ServerSettings, WorldSettings
from finder.operator_ssh import SSHHostKeyNeeded
from finder_modern.main import ModernWindow


class StatusServer(BaseRequestHandler):
    def handle(self):
        self.request.settimeout(2)
        with self.request.makefile("rb") as client:
            size = client.read(1)
            if not size or not client.read(size[0] + 2):
                return
            status = json.dumps({"description": "Local test", "players": {"max": 4, "online": 1},
                                 "version": {"name": "26.3", "protocol": 777}}, separators=(",", ":")).encode()
            self.request.sendall(bytes((len(status) + 2, 0, len(status))) + status)


class WorkspacesTest(TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        self.window = ModernWindow(root, QSettings(str(root / "layout.ini"), QSettings.IniFormat))
        self.window.show()
        self.addCleanup(self.close_window)

    def close_window(self):
        self.window.close()
        self.wait_until(lambda: not self.window.isVisible())
        self.window.deleteLater()

    def wait_until(self, condition):
        for _ in range(200):
            if condition():
                return
            QTest.qWait(20)
        self.fail("Qt state did not settle before the deadline")

    def test_navigation_and_theme(self):
        for name in self.window.pages:
            self.window.open(name)
            self.app.processEvents()
            self.assertEqual(self.window.tabs.tabText(self.window.tabs.currentIndex()), name)
        self.window.theme("Light")
        self.window.open("Server Finder")
        self.assertTrue(self.window.finder.start_button.isEnabled())
        self.assertFalse(self.window.finder.stop_button.isEnabled())

    def test_local_status_scan_and_refresh(self):
        with TCPServer(("127.0.0.1", 0), StatusServer) as server:
            worker = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
            worker.start()
            try:
                finder = self.window.finder
                finder.bedrock.setChecked(False)
                finder.java_port.setText(str(server.server_address[1]))
                finder.start()
                self.wait_until(lambda: finder.session is None and len(finder.model.rows) == 1)
                self.assertEqual(finder.model.rows[0].server.motd, "Local test")
                finder.refresh()
                self.assertIsNotNone(finder.session)
                self.wait_until(lambda: finder.session is None and finder.page_job is None)
                self.assertEqual(len(finder.model.rows), 1)
            finally:
                server.shutdown()
                worker.join(timeout=2)

    def test_changed_host_key_requires_exact_fingerprint(self):
        error = SSHHostKeyNeeded("operator.example", RSAKey.generate(1024), RSAKey.generate(1024))
        for text, accepted, expected in (("SHA256:wrong", True, False), (error.fingerprint, True, True),
                                         (error.fingerprint, False, False)):
            with patch("finder_modern.operator.QInputDialog.getText", return_value=(text, accepted)):
                self.assertEqual(self.window.connections.verify(error), expected)

    def test_stale_operator_result_is_discarded(self):
        operator = self.window.operator
        first = Mock()
        result = Mock()
        operator.connection = first
        operator.run("Request", lambda connection: connection, result)
        operator.disconnect()
        self.wait_until(lambda: not self.window.jobs.pending)
        first.close.assert_called_once()
        result.assert_not_called()

    def test_reopening_finder_does_not_refresh_results(self):
        with patch.object(self.window.finder, "refresh") as refresh:
            self.window.open("Scan history")
            self.window.open("Server Finder")
            self.app.processEvents()
            refresh.assert_not_called()

    def test_server_settings_show_whitelist_and_convert_world_time(self):
        operator = self.window.operator
        operator.connection = Mock()
        operator.roster = Mock(server_settings=True, server="Paper", minecraft="26.3", players=(),
                               maximum=10, worlds=(), plugins=())
        operator.changed.emit()
        settings = self.window.server_settings
        world = WorldSettings("world-id", "world", True, "Clear", "Normal", 6000, False)
        member = OfflinePlayer("Builder", "a1f337a3-4618-42c9-a967-3087b7479a57")
        settings.show_snapshot(ServerSettings(20, False, (world,), True, (member,), "SURVIVAL"))
        self.assertEqual(settings.whitelist_model.rows, (member,))
        self.assertEqual(settings.time.time(), QTime(12, 0))
        settings.time.setTime(QTime(17, 20))
        self.assertEqual(settings.world_ticks(), 11333)
        operator.disconnect()
        self.assertEqual(settings.whitelist_model.rows, ())
        self.assertFalse(settings.add_member_button.isEnabled())

    def test_disconnect_clears_player_statistics_and_inspector(self):
        operator = self.window.operator
        operator.connection = Mock()
        operator.changed.emit()
        player = OperatorPlayer("Builder", "a1f337a3-4618-42c9-a967-3087b7479a57", 18, None)
        self.window.stats.choose(player)
        self.window.stats.model.replace((("Position", "128 64 256"),))
        self.window.inspect("Player details", None)
        operator.disconnect()
        self.assertEqual(self.window.stats.model.rows, ())
        self.assertIsNone(self.window.stats.target)
        self.assertNotIn("Player details", self.window.inspect_text.text())
