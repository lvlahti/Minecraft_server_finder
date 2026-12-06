import io
import tkinter as tk
from unittest import TestCase
from unittest.mock import patch

from PIL import Image

from finder.confirmation import confirm_reset
from finder.operator_profile import png_image
from finder.operator_timelimit import ALL_DAY, DAYS, CalendarForm, ClockInput, QuotaForm, weekly_payload
from finder.reason_editor import ReasonEditor
from tkinter import ttk


class OperatorFormTests(TestCase):
    def test_selected_days_without_custom_hours_open_for_the_full_day(self):
        checked = dict.fromkeys(DAYS, True)
        checked["TUESDAY"] = False
        hours = weekly_payload(checked, {"FRIDAY": ["13:00-20:00", "21:00-22:00"]})
        self.assertEqual(hours["FRIDAY"], ["13:00-20:00", "21:00-22:00"])
        self.assertEqual(hours["TUESDAY"], [])
        self.assertEqual(hours["SATURDAY"], [ALL_DAY])

    def test_confirmation_requires_both_yes_answers(self):
        for replies, expected, prompts in [([False], False, 1), ([True, False], False, 2), ([True, True], True, 2)]:
            with patch("finder.confirmation.messagebox.askyesno", side_effect=replies) as ask:
                self.assertEqual(confirm_reset(None, "Reset all balances?"), expected)
                self.assertEqual(ask.call_count, prompts)
                self.assertTrue(all(call.kwargs["default"] == "no" for call in ask.call_args_list))

    def test_server_icon_rejects_nonstandard_size_and_accepts_png(self):
        for size in (32, 64):
            output = io.BytesIO()
            Image.new("RGBA", (size, size)).save(output, "PNG")
            if size == 32:
                with self.assertRaises(ValueError):
                    png_image(output.getvalue())
            else:
                self.assertEqual(png_image(output.getvalue()).size, (64, 64))

    def test_calendar_and_rich_editor_can_load_existing_values(self):
        try:
            root = tk.Tk()
        except tk.TclError as error:
            self.skipTest(str(error))
        root.withdraw()
        try:
            fields = {"enabled": True, "timezone": "Asia/Tehran",
                      "days": {"FRIDAY": ["13:00-20:00", "21:00-22:00"]},
                      "exceptions": {"2027-01-01": []}}
            calendar = CalendarForm(root, fields)
            self.assertTrue(calendar.checked["FRIDAY"].get())
            self.assertFalse(calendar.checked["MONDAY"].get())
            self.assertEqual(calendar.values()["days"]["FRIDAY"], fields["days"]["FRIDAY"])
            self.assertEqual(calendar.values()["exceptions"], fields["exceptions"])
            clock = ClockInput(root)
            clock.set("21:05")
            self.assertEqual(clock.get(), "21:05")
            editor = ReasonEditor(ttk.Frame(root), title="MOTD", limit=512)
            editor.set("§aFirst\n§lSecond")
            self.assertEqual(editor.entry.get("1.0", "end-1c"), "First\nSecond")
            self.assertEqual(editor.get().text, "§aFirst\n§a§lSecond")
        finally:
            root.destroy()
