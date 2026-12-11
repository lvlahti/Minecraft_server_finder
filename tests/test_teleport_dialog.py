import gc
import tkinter as tk
from unittest import TestCase
from unittest.mock import patch

from finder.operator_actions import TeleportDialog
from finder.operator_bridge import OperatorPlayer, OperatorRoster, OperatorWorld

PLAYER = OperatorPlayer("Miner", "f9899f26-cf5f-4980-8d81-5c0ca52842a1", 10, None)
NETHER = OperatorWorld("11824ba2-52ae-4404-ae8a-c302e61d3c64", "world_nether")


def tearDownModule():
    # Collect destroyed Tk dialog cycles before any worker can finalize them.
    gc.collect()


class TeleportDialogTest(TestCase):
    def setUp(self):
        try:
            self.root = tk.Tk()
        except tk.TclError:
            self.skipTest("Tk display unavailable")
        self.addCleanup(self.root.destroy)
        self.root.withdraw()
        self.roster = OperatorRoster("Paper", "26.3", 20, False, (), (PLAYER,), worlds=(NETHER,))

    def test_teleports_once_to_zero_without_blocking_the_parent(self):
        requests = []

        def send(action, options):
            requests.append((action, options))
            return True

        with patch.object(tk.Misc, "wait_window", side_effect=AssertionError("nested event loop")), \
                patch.object(tk.Misc, "wait_visibility", side_effect=AssertionError("nested visibility wait")):
            dialog = TeleportDialog(self.root, PLAYER, self.roster, send)
        for value in dialog.coordinates:
            value.set("0")
        dialog.submit()
        dialog.submit()
        self.assertTrue(dialog.closed)
        self.assertEqual(requests, [("teleport-coordinate", {"world": NETHER.uuid, "x": 0.0, "y": 0.0, "z": 0.0})])
        self.assertTrue(self.root.winfo_exists())

    def test_busy_or_disconnected_session_keeps_the_teleport_dialog_open(self):
        dialog = TeleportDialog(self.root, PLAYER, self.roster, lambda *_args: False)
        for value in dialog.coordinates:
            value.set("0")
        dialog.submit()
        self.assertFalse(dialog.closed)
        self.assertIn("reconnect", dialog.status.get())
        dialog.close()
        dialog.close()
        self.assertTrue(self.root.winfo_exists())
