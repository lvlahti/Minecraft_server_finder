from pathlib import Path
import json
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "tests"))
sys.path.insert(0, str(REPO / "android" / "app" / "src" / "main" / "python"))

from finder.models import ServerStatus
from mobile import create_runtime
from test_operator_ssh import BRIDGE_PASSWORD, PLAYER, SSH_PASSWORD, ssh_bridge_fixture


class AndroidBackendTest(TestCase):
    def test_mobile_scan_views_keep_validation_notes_and_exports(self):
        with TemporaryDirectory() as directory:
            runtime = create_runtime(directory)
            server = ServerStatus("127.0.0.1", 25565, "Java", "26.3", 2, 20, 12, "Minecraft server")
            model = runtime.finder
            with model.store.writer() as db:
                model.store.append(db, (server,))
            model.total = 1
            model.options = model.settings({"first": "127.0.0.1", "last": "127.0.0.1", "java": "25565",
                                            "timeout": "500", "workers": "2"})

            def request(method, **arguments):
                reply = json.loads(runtime.dispatch(method, json.dumps(arguments)))
                self.assertIn("value", reply, reply)
                return reply["value"]

            page = request("page", form={"sort": "ping"})
            self.assertEqual(page["rows"][0]["address"], "127.0.0.1:25565")
            request("note", row=1, favorite=True, tags="test", note="Example")
            noted = request("page", form={"favorites": True, "tag": "test"})
            self.assertEqual(noted["rows"][0]["notes"]["note"], "Example")
            exported = Path(request("export", kind="csv"))
            self.assertIn("Minecraft server", exported.read_text(encoding="utf-8-sig"))
            rejected = json.loads(runtime.dispatch("start", json.dumps({
                "form": {"first": "8.0.0.0/8", "java": "25565", "timeout": "500", "workers": "2"}
            })))
            self.assertIn("Public ranges", rejected["error"])
            runtime.close()

    def test_mobile_bridge_requires_host_verification_and_controls_whitelist(self):
        with TemporaryDirectory() as directory, ssh_bridge_fixture() as (login, server):
            runtime = create_runtime(directory)
            login_data = {"host": login.host, "port": login.port, "user": login.username, "bridge": login.bridge_port,
                          "method": login.method, "ssh": SSH_PASSWORD, "password": BRIDGE_PASSWORD}

            def request(method, **arguments):
                reply = json.loads(runtime.dispatch(method, json.dumps(arguments)))
                self.assertIn("value", reply, reply)
                return reply["value"]

            try:
                challenge = request("connect", form=login_data)
                self.assertTrue(challenge["verify"].startswith("SHA256:"))
                self.assertEqual(server.auth_attempts, 0)
                connected = request("connect", form=login_data, verified=challenge["verify"])
                self.assertEqual(connected["roster"]["server"], "Purpur")
                metadata = (Path(directory) / "servers.json").read_text(encoding="utf-8")
                self.assertNotIn(SSH_PASSWORD, metadata)
                self.assertNotIn(BRIDGE_PASSWORD, metadata)
                updated = request("operator", action="settings", args={"change": {"setting": "whitelist-enabled", "value": True}})
                self.assertTrue(updated["whitelist_enabled"])
                self.assertEqual(request("operator", action="offline", args={"offset": 0, "query": "return"})["total"], 1)
                capabilities = request("operator", action="player-status", args={"query": {"action": "capabilities"}})
                self.assertEqual((capabilities["protocol"], capabilities["status"]), (2, "ready"))
                live = request("operator", action="player-status", args={"query": {"action": "live", "player": PLAYER}})
                self.assertIn(["Health", "20"], live["display"])
            finally:
                runtime.close()
