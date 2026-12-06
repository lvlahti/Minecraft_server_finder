"""Form controls for TimeLimit quotas, weekly hours, date exceptions, and messages."""

from datetime import date
import re
import tkinter as tk
from tkinter import messagebox, simpledialog, ttk
from zoneinfo import available_timezones

from jalaali import Jalaali

from .confirmation import confirm_reset
from .minecraft_window import when_finished
from .operator_bridge import OFFLINE_PAGE_SIZE, BridgeError, fetch_offline, request_json
from .operator_ssh import SSHError
from .operator_tools import duration

DAYS = ("MONDAY", "TUESDAY", "WEDNESDAY", "THURSDAY", "FRIDAY", "SATURDAY", "SUNDAY")
ALL_DAY = "00:00-24:00"
FILES = {"Quota & refill": "config.yml", "Weekly hours & dates": "schedule.yml", "Messages": "messages.yml"}
DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")
GROUPS = {"All": "all", "Online": "online", "Offline": "offline"}


def player_choices(players):
    choices = {label: (group, None) for label, group in GROUPS.items()}
    pairs = {player.uuid: player.name for player in players if player.name}
    counts = {}
    for name in pairs.values():
        counts[name.casefold()] = counts.get(name.casefold(), 0) + 1
    for uuid, name in sorted(pairs.items(), key=lambda item: (item[1].casefold(), item[0])):
        label = f"{name} ({uuid})" if counts[name.casefold()] > 1 or name.title() in GROUPS else name
        choices[label] = (uuid, name)
    return choices


def offline_choices(connection):
    first = fetch_offline(connection, 0, "")
    players = list(first.players)
    for offset in range(OFFLINE_PAGE_SIZE, first.total, OFFLINE_PAGE_SIZE):
        players.extend(fetch_offline(connection, offset, "").players)
    return players


def exception_date(value, jalali=False):
    clean = value.strip().translate(DIGITS).replace("/", "-")
    if not re.fullmatch(r"[0-9]{4}-[0-9]{1,2}-[0-9]{1,2}", clean):
        raise ValueError("Enter a valid date in YYYY-MM-DD format.")
    year, month, day = map(int, clean.split("-"))
    if not jalali:
        return date(year, month, day).isoformat()
    if not 1 <= year <= 3177 or not Jalaali.is_valid_jalaali_date(year, month, day):
        raise ValueError("Enter a valid Solar Hijri date.")
    converted = Jalaali.to_gregorian(year, month, day)
    return date(converted["gy"], converted["gm"], converted["gd"]).isoformat()


def display_date(iso):
    try:
        day = date.fromisoformat(iso)
    except ValueError:
        return iso
    if not 622 <= day.year <= 3797:
        return iso
    value = Jalaali.to_jalaali(day.year, day.month, day.day)
    return f"{iso} / {value['jy']:04d}-{value['jm']:02d}-{value['jd']:02d} SH"


class ExceptionDateDialog(simpledialog.Dialog):
    def body(self, panel):
        self.calendar = tk.StringVar(panel, "Gregorian")
        self.value = tk.StringVar(panel)
        self.error = tk.StringVar(panel)
        ttk.Combobox(panel, textvariable=self.calendar, values=("Gregorian", "Solar Hijri (Shamsi)"),
                     state="readonly", width=22).pack(anchor="w", pady=(0, 4))
        ttk.Label(panel, text="Date (YYYY-MM-DD or YYYY/MM/DD)").pack(anchor="w")
        entry = ttk.Entry(panel, textvariable=self.value, width=22)
        entry.pack(anchor="w")
        ttk.Label(panel, textvariable=self.error, wraplength=265).pack(anchor="w")
        return entry

    def validate(self):
        try:
            self.iso = exception_date(self.value.get(), self.calendar.get() != "Gregorian")
        except ValueError as error:
            self.error.set(str(error))
            return False
        return True

    def apply(self):
        self.result = self.iso


def time_limit_request(connection, request):
    reply = request_json(connection, "/v1/timelimit", 224 * 1024, request)
    if "error" in reply:
        raise BridgeError(str(reply["error"]))
    return reply


def clock_label(clock):
    hour, minute = map(int, clock.split(":"))
    return f"{hour % 12 or 12}:{minute:02d} {'PM' if 12 <= hour < 24 else 'AM'}"


def range_label(span):
    if span == ALL_DAY:
        return "All day"
    first, last = span.split("-")
    return f"{clock_label(first)} – {clock_label(last)}"


def weekly_payload(enabled, windows):
    return {day: list(windows.get(day) or [ALL_DAY]) if enabled[day] else [] for day in DAYS}


class ClockInput(ttk.Frame):
    def __init__(self, parent):
        super().__init__(parent)
        self.hour = tk.StringVar(self, "1")
        self.minute = tk.StringVar(self, "00")
        self.period = tk.StringVar(self, "PM")
        self.hours = ttk.Spinbox(self, from_=1, to=12, textvariable=self.hour, width=3)
        self.hours.pack(side="left")
        ttk.Label(self, text=":").pack(side="left")
        self.minutes = ttk.Spinbox(self, from_=0, to=59, format="%02.0f", textvariable=self.minute, width=3)
        self.minutes.pack(side="left")
        self.period_box = ttk.Combobox(self, values=("AM", "PM"), textvariable=self.period, state="readonly", width=4)
        self.period_box.pack(side="left")

    def enable(self, allowed):
        self.hours.configure(state="normal" if allowed else "disabled")
        self.minutes.configure(state="normal" if allowed else "disabled")
        self.period_box.configure(state="readonly" if allowed else "disabled")

    def get(self):
        hour, minute = int(self.hour.get()), int(self.minute.get())
        if not 1 <= hour <= 12 or not 0 <= minute <= 59:
            raise ValueError("Choose a valid hour and minute.")
        return f"{hour % 12 + (12 if self.period.get() == 'PM' else 0):02d}:{minute:02d}"

    def set(self, value):
        hour, minute = map(int, value.split(":")[:2])
        self.hour.set(str(hour % 12 or 12))
        self.minute.set(f"{minute:02d}")
        self.period.set("PM" if 12 <= hour < 24 else "AM")


class HoursDialog(simpledialog.Dialog):
    def __init__(self, parent, title, spans, *, exception=False):
        self.spans = [span for span in spans if span != ALL_DAY]
        self.all_day = ALL_DAY in spans
        self.exception = exception
        super().__init__(parent, title)

    def body(self, frame):
        self.full = tk.BooleanVar(frame, self.all_day)
        ttk.Checkbutton(frame, text="Open all day", variable=self.full, command=self.refresh).pack(anchor="w")
        self.listbox = tk.Listbox(frame, height=5, width=38, exportselection=False)
        self.listbox.pack(fill="x", pady=5)
        clocks = ttk.Frame(frame)
        clocks.pack(fill="x")
        ttk.Label(clocks, text="From").grid(row=0, column=0)
        ttk.Label(clocks, text="To").grid(row=0, column=2, padx=(10, 0))
        self.start, self.end = ClockInput(clocks), ClockInput(clocks)
        self.start.grid(row=0, column=1)
        self.end.grid(row=0, column=3)
        self.end.set("20:00")
        buttons = ttk.Frame(frame)
        buttons.pack(fill="x", pady=4)
        self.add = ttk.Button(buttons, text="Add time range", command=self.add_range)
        self.add.pack(side="left")
        self.remove = ttk.Button(buttons, text="Remove selected", command=self.remove_range)
        self.remove.pack(side="left", padx=4)
        self.notice = tk.StringVar(frame)
        ttk.Label(frame, textvariable=self.notice, wraplength=310).pack(anchor="w")
        self.refresh()
        return self.listbox

    def refresh(self):
        self.listbox.delete(0, "end")
        for span in (ALL_DAY,) if self.full.get() else self.spans:
            self.listbox.insert("end", range_label(span))
        for button in (self.add, self.remove):
            button.configure(state="disabled" if self.full.get() else "normal")

    def add_range(self):
        try:
            first, last = self.start.get(), self.end.get()
            if first == last:
                raise ValueError("Start and end must differ. Use Open all day for 24 hours.")
            if last == "00:00":
                last = "24:00"
            if self.exception and last < first:
                raise ValueError("Split hours after midnight into a second date.")
        except ValueError as error:
            self.notice.set(str(error))
            return
        span = f"{first}-{last}"
        if span not in self.spans:
            self.spans.append(span)
            self.spans.sort()
        self.notice.set("This range continues into the next day." if last < first else "")
        self.refresh()

    def remove_range(self):
        selected = self.listbox.curselection()
        if selected and not self.full.get():
            self.spans.pop(selected[0])
            self.refresh()

    def validate(self):
        if not self.exception and not self.full.get() and not self.spans:
            self.notice.set("Add a time range or choose Open all day.")
            return False
        return True

    def apply(self):
        self.result = [ALL_DAY] if self.full.get() else list(self.spans)


class QuotaForm(ttk.Frame):
    def __init__(self, parent, fields):
        super().__init__(parent)
        self.fields = fields
        self.default = tk.StringVar(self, str(fields["default-time"]))
        self.check = tk.BooleanVar(self, fields["check-updates"])
        self.mode = tk.StringVar(self, fields["refill.mode"].title())
        self.day = tk.StringVar(self, fields["refill.day"].title())
        self.amount = tk.StringVar(self, str(fields["refill.minutes"]))
        self.warning = tk.StringVar(self, ", ".join(map(str, fields["warning-minutes"])))
        self.access_supported = "unlimited-for-all" in fields
        self.everyone = tk.BooleanVar(self, fields.get("unlimited-for-all", False))
        ttk.Label(self, text="Initial quota (minutes)").grid(row=0, column=0, sticky="w")
        ttk.Spinbox(self, from_=0, to=1440, textvariable=self.default, width=10).grid(row=0, column=1, sticky="w")
        ttk.Label(self, text="Warn at (minutes remaining)").grid(row=1, column=0, sticky="w")
        ttk.Entry(self, textvariable=self.warning, width=25).grid(row=1, column=1, columnspan=2, sticky="w")
        ttk.Label(self, text="Separate warnings with commas. Leave blank for none.").grid(row=2, column=1, columnspan=3, sticky="w")
        ttk.Checkbutton(self, text="Check for updates at startup", variable=self.check).grid(row=3, column=0, columnspan=3, sticky="w", pady=5)
        box = ttk.LabelFrame(self, text="Refill policy", padding=6)
        box.grid(row=4, column=0, columnspan=4, sticky="w", pady=4)
        self.clock = ClockInput(box)
        self.clock.set(fields["refill.time"])
        mode = ttk.Combobox(box, values=("Manual", "Daily", "Weekly"), textvariable=self.mode, state="readonly", width=10)
        mode.grid(row=1, column=0, sticky="w", padx=(0, 6))
        self.day_box = ttk.Combobox(box, values=tuple(day.title() for day in DAYS), textvariable=self.day, width=12)
        self.day_box.grid(row=1, column=1, padx=(0, 6))
        self.clock.grid(row=1, column=2, padx=(0, 6))
        self.amount_box = ttk.Spinbox(box, from_=0, to=1440, textvariable=self.amount, width=9)
        self.amount_box.grid(row=1, column=3, sticky="w")
        for column, title in enumerate(("Mode", "Weekday", "Local time", "Minutes")):
            ttk.Label(box, text=title).grid(row=0, column=column, sticky="w")
        mode.bind("<<ComboboxSelected>>", self.controls)
        self.controls()
        if self.access_supported:
            access = ttk.LabelFrame(self, text="Time access", padding=6)
            access.grid(row=5, column=0, columnspan=4, sticky="ew", pady=(3, 0))
            ttk.Checkbutton(access, text="Unlimited playtime for everyone", variable=self.everyone).grid(
                row=0, column=0, columnspan=3, sticky="w")
            ttk.Label(access, text="Exempt players").grid(row=1, column=0, sticky="w")
            name = ttk.Entry(access, width=22)
            name.grid(row=2, column=0, sticky="ew", padx=(0, 5))
            self.exempt = tk.Listbox(access, height=4, exportselection=False)
            self.exempt.grid(row=3, column=0, columnspan=3, sticky="ew", pady=4)
            for player in fields.get("exempt-players", []):
                self.exempt.insert("end", player)
            note = tk.StringVar(access, "Exempt players have unlimited playtime and can join outside scheduled hours.")
            ttk.Label(access, textvariable=note, wraplength=425).grid(row=4, column=0, columnspan=3, sticky="w")

            def add(_event=None):
                username = name.get().strip()
                if not re.fullmatch(r"[A-Za-z0-9_]{1,16}", username):
                    note.set("Enter a Minecraft username (1–16 letters, numbers, or underscores).")
                    return "break"
                if username.lower() in {entry.lower() for entry in self.exempt.get(0, "end")}:
                    note.set("This player is already on the list.")
                    return "break"
                self.exempt.insert("end", username)
                self.exempt.see("end")
                name.delete(0, "end")
                note.set("Use Save & Apply to update the server.")
                return "break"

            def remove():
                if selection := self.exempt.curselection():
                    self.exempt.delete(selection[0])
                    note.set("Use Save & Apply to update the server.")

            ttk.Button(access, text="Add", command=add).grid(row=2, column=1, padx=(0, 4))
            ttk.Button(access, text="Remove selected", command=remove).grid(row=2, column=2)
            name.bind("<Return>", add)

    def controls(self, _event=None):
        self.day_box.config(state="readonly" if self.mode.get() == "Weekly" else "disabled")
        self.amount_box.config(state="normal" if self.mode.get() != "Manual" else "disabled")
        self.clock.enable(self.mode.get() != "Manual")

    def values(self):
        warnings = [int(value.strip()) for value in self.warning.get().split(",") if value.strip()]
        default, amount = int(self.default.get()), int(self.amount.get())
        if min(default, amount) < 0 or any(value <= 0 for value in warnings):
            raise ValueError("Quota must be non-negative and warning times must be positive.")
        clock = self.clock.get()
        old_clock = self.fields["refill.time"]
        values = {"default-time": default, "warning-minutes": warnings, "check-updates": self.check.get(),
                  "refill.mode": self.mode.get().lower(), "refill.day": self.day.get().upper(),
                  "refill.time": old_clock if old_clock.startswith(clock) else clock, "refill.minutes": amount}
        if self.access_supported:
            values["unlimited-for-all"] = self.everyone.get()
            values["exempt-players"] = list(self.exempt.get(0, "end"))
        return values


class CalendarForm(ttk.Frame):
    def __init__(self, parent, fields):
        super().__init__(parent)
        self.enabled = tk.BooleanVar(self, fields["enabled"])
        self.zone = tk.StringVar(self, fields["timezone"])
        options = ttk.Frame(self)
        options.pack(fill="x", pady=(0, 4))
        ttk.Checkbutton(options, text="Restrict entry by schedule", variable=self.enabled).pack(side="left")
        ttk.Label(options, text="Time zone").pack(side="left", padx=(10, 4))
        zones = sorted(available_timezones() | {"Asia/Tehran", "UTC", fields["timezone"]})
        ttk.Combobox(options, values=zones, textvariable=self.zone, width=20).pack(side="left")
        self.days = {key.upper(): values for key, values in fields.get("days", {}).items()}
        self.checked = {day: tk.BooleanVar(self, bool(self.days.get(day))) for day in DAYS}
        self.summaries = {day: tk.StringVar(self) for day in DAYS}
        self.exceptions = dict(fields.get("exceptions", {}))
        tabs = ttk.Notebook(self)
        tabs.pack(fill="both", expand=True)
        weekly, overrides = ttk.Frame(tabs, padding=4), ttk.Frame(tabs, padding=4)
        tabs.add(weekly, text="Weekly hours")
        tabs.add(overrides, text="Date exceptions")
        weekly.columnconfigure(2, weight=1)
        for row, day in enumerate(DAYS):
            ttk.Checkbutton(weekly, text=day.title(), variable=self.checked[day],
                            command=lambda key=day: self.describe(key)).grid(row=row, column=0, sticky="w")
            ttk.Button(weekly, text="Hours…", width=8, command=lambda key=day: self.hours(key)).grid(row=row, column=1, padx=4)
            ttk.Label(weekly, textvariable=self.summaries[day], wraplength=440).grid(row=row, column=2, sticky="w")
            self.describe(day)
        self.overrides = tk.Listbox(overrides, height=6, exportselection=False)
        self.overrides.pack(fill="both", expand=True)
        tools = ttk.Frame(overrides)
        tools.pack(fill="x", pady=4)
        ttk.Button(tools, text="Add date…", command=self.add_date).pack(side="left")
        ttk.Button(tools, text="Edit hours…", command=self.edit_date).pack(side="left", padx=4)
        ttk.Button(tools, text="Remove date", command=self.remove_date).pack(side="left")
        ttk.Label(overrides, text="Dates replace the normal schedule for that day.", wraplength=500).pack(anchor="w")
        self.show_dates()

    def describe(self, day):
        spans = self.days.get(day) or [ALL_DAY]
        self.summaries[day].set(", ".join(map(range_label, spans)) if self.checked[day].get() else "Closed")

    def hours(self, day):
        hours = HoursDialog(self, day.title(), self.days.get(day) or [ALL_DAY]).result
        if hours is not None:
            self.days[day] = hours
            self.checked[day].set(True)
            self.describe(day)

    def show_dates(self):
        self.overrides.delete(0, "end")
        for day, spans in sorted(self.exceptions.items()):
            self.overrides.insert("end", f"{display_date(day)}   {', '.join(map(range_label, spans)) or 'Closed'}")

    def add_date(self):
        if day := ExceptionDateDialog(self, "Date exception").result:
            self.edit_date(day)

    def selected_date(self):
        selected = self.overrides.curselection()
        return sorted(self.exceptions)[selected[0]] if selected else None

    def edit_date(self, day=None):
        if day := day or self.selected_date():
            spans = HoursDialog(self, day, self.exceptions.get(day, []), exception=True).result
            if spans is not None:
                self.exceptions[day] = spans
                self.show_dates()

    def remove_date(self):
        if day := self.selected_date():
            del self.exceptions[day]
            self.show_dates()

    def values(self):
        timezone = self.zone.get().strip()
        if not timezone:
            raise ValueError("Enter a time zone.")
        return {"enabled": self.enabled.get(), "timezone": timezone,
                "days": weekly_payload({day: var.get() for day, var in self.checked.items()}, self.days),
                "exceptions": self.exceptions.copy()}


class MessagesForm(ttk.Frame):
    def __init__(self, parent, fields):
        super().__init__(parent)
        self.messages = fields.copy()
        self.key = tk.StringVar(self)
        self.current = None
        selector = ttk.Combobox(self, textvariable=self.key, values=tuple(fields), state="readonly", width=32)
        selector.pack(anchor="w", pady=(0, 4))
        selector.bind("<<ComboboxSelected>>", self.pick)
        self.entry = tk.Text(self, height=5, wrap="word", undo=True)
        self.entry.pack(fill="both", expand=True)
        ttk.Label(self, text="Edit the selected message. Keep placeholders such as {minutes} and {time}.",
                  wraplength=520).pack(anchor="w")
        if fields:
            selector.current(0)
            self.pick()

    def remember(self):
        if self.current is not None:
            self.messages[self.current] = self.entry.get("1.0", "end-1c")

    def pick(self, _event=None):
        self.remember()
        self.current = self.key.get()
        self.entry.delete("1.0", "end")
        self.entry.insert("1.0", self.messages[self.current])
        self.entry.edit_reset()

    def values(self):
        self.remember()
        return self.messages.copy()


FORMS = dict(zip(FILES.values(), (QuotaForm, CalendarForm, MessagesForm)))


class TimeLimitPanel:
    def __init__(self, parent, owner):
        self.owner, self.window = owner, parent
        self.file = self.form = self.baseline = self.revision = None
        self.calendar = tk.StringVar(parent)
        self.balance = tk.StringVar(parent)
        files = ttk.Frame(parent)
        files.pack(fill="x")
        for label, file in FILES.items():
            ttk.Button(files, text=label, command=lambda name=file: self.load(name)).pack(side="left", padx=(0, 4))
        ttk.Label(parent, textvariable=self.calendar).pack(anchor="w", pady=4)
        bottom = ttk.Frame(parent)
        bottom.pack(side="bottom", fill="x")
        self.editor = ttk.Frame(parent)
        self.editor.pack(fill="both", expand=True)
        ttk.Button(bottom, text="Reload", command=self.refresh).pack(side="right")
        ttk.Button(bottom, text="Save & Apply", command=self.save).pack(side="right", padx=4)
        balances = ttk.LabelFrame(bottom, text="Player balance", padding=5)
        balances.pack(side="left", fill="x", expand=True)
        self.target, self.minutes = tk.StringVar(parent, "All"), tk.StringVar(parent)
        self.choices = player_choices(())
        self.offline_players = ()
        self.names_task = None
        self.online_names = None
        self.operation = tk.StringVar(parent, value="View")
        ttk.Label(balances, text="Players").grid(row=0, column=0, sticky="w")
        self.targets = ttk.Combobox(balances, textvariable=self.target, values=tuple(self.choices),
                                    width=26, state="readonly", postcommand=self.refresh_players)
        self.targets.grid(row=1, column=0, padx=(0, 6), sticky="w")
        ttk.Combobox(balances, textvariable=self.operation,
                     values=("View", "Set", "Add", "Remove", "Reset", "Unlimited", "Limited", "Exempt", "Unexempt"),
                     state="readonly", width=10).grid(row=1, column=1, padx=(0, 6))
        ttk.Label(balances, text="Minutes").grid(row=0, column=2, sticky="w")
        ttk.Entry(balances, textvariable=self.minutes, width=7).grid(row=1, column=2, padx=(0, 6))
        ttk.Button(balances, text="Apply", command=self.change_balance).grid(row=1, column=3)
        ttk.Label(balances, textvariable=self.balance).grid(row=1, column=4, padx=4, sticky="w")
        parent.bind("<Map>", self.shown, add="+")

    def shown(self, event):
        if event.widget is self.window:
            self.refresh_players()
            if self.file is None:
                self.window.after_idle(self.refresh)

    def update_players(self, *, force=False):
        online = self.owner.roster.players
        names = tuple((player.uuid, player.name) for player in online)
        if not force and names == self.online_names:
            return
        self.online_names = names
        choices = player_choices((*self.offline_players, *online))
        if choices != self.choices:
            previous = self.choices.get(self.target.get())
            self.choices = choices
            self.targets.configure(values=tuple(choices))
            self.target.set(next((label for label, value in choices.items() if value == previous), "All"))

    def refresh_players(self):
        self.update_players()
        if self.names_task is None and self.owner.roster.offline_players:
            self.names_task = self.owner.io.submit(offline_choices, self.owner.connection)
            when_finished(self.window, self.names_task, self.receive_players)

    def receive_players(self, task):
        self.names_task = None
        try:
            self.offline_players = tuple(task.result())
        except (BridgeError, SSHError) as error:
            self.owner.status.set(str(error))
            return
        self.update_players(force=True)

    def refresh(self):
        self.load(self.file or "config.yml")

    def load(self, file):
        try:
            dirty = self.form is not None and self.form.values() != self.baseline
        except ValueError:
            dirty = True
        if dirty and not messagebox.askyesno("Unsaved TimeLimit changes", "Discard unsaved changes?",
                                             default="no", parent=self.window):
            return
        self.owner.start("Reading TimeLimit…", time_limit_request, lambda reply: self.display(file, reply),
                         {"action": "timelimit-read", "file": file})

    def display(self, file, reply):
        if not isinstance(reply.get("fields"), dict):
            raise BridgeError("Install the new TimeLimit JAR to use these settings controls.")
        if self.form is not None:
            self.form.destroy()
        self.file, self.revision = file, reply["revision"]
        self.form = FORMS[file](self.editor, reply["fields"])
        self.form.pack(fill="both", expand=True)
        self.baseline = self.form.values()
        self.status(reply)
        self.owner.status.set("TimeLimit settings loaded.")

    def status(self, reply):
        status = "Server open" if reply.get("open") else "Server closed"
        if opening := reply.get("nextOpening"):
            status += f"  |  Opens {opening}"
        if refill := reply.get("nextRefill"):
            status += f"  |  Refill {refill}"
        self.calendar.set(status)

    def save(self):
        if self.form is None:
            return
        try:
            fields = self.form.values()
        except ValueError as error:
            self.owner.status.set(str(error))
            return
        changes = {key: value for key, value in fields.items() if self.baseline.get(key) != value}
        if not changes:
            self.owner.status.set("No changes to save.")
            return
        request = {"action": "timelimit-save", "file": self.file, "revision": self.revision, "fields": changes}

        def saved(reply):
            self.baseline, self.revision = fields, reply["revision"]
            self.status(reply)
            self.owner.status.set("TimeLimit settings applied.")

        self.owner.start("Saving TimeLimit…", time_limit_request, saved, request)

    def change_balance(self):
        choice = self.choices.get(self.target.get())
        operation = self.operation.get().lower()
        if choice is None:
            self.owner.status.set("Choose a player or group.")
            return
        target, name = choice
        if name is None and operation in ("view", "exempt", "unexempt"):
            self.owner.status.set("Choose one username for this operation.")
            return
        request = {"action": "timelimit-balance", "target": target,
                   "operation": "left" if operation == "view" else operation}
        if operation in ("exempt", "unexempt"):
            request["target"] = name
        if operation in ("set", "add", "remove"):
            minutes = self.minutes.get().strip()
            if not minutes.isascii() or not minutes.isdecimal() or len(minutes) > 15:
                self.owner.status.set("Enter non-negative whole minutes.")
                return
            request["minutes"] = minutes
        if operation == "reset" and name is None:
            if not confirm_reset(self.window, f"Reset the TimeLimit balances of {self.target.get().lower()} players?"):
                return

        def done(reply):
            remaining = reply.get("remainingMillis")
            self.balance.set("Unlimited" if remaining == -1 else
                             duration((remaining + 999) // 1000) if remaining is not None else "Saved")
            self.owner.status.set("TimeLimit balance read." if remaining is not None else "TimeLimit balance updated.")
            if operation in ("exempt", "unexempt", "unlimited", "limited") and self.file == "config.yml":
                try:
                    unchanged = self.form.values() == self.baseline
                except ValueError:
                    unchanged = False
                if unchanged:
                    self.window.after_idle(self.refresh)

        self.owner.start("Updating TimeLimit…", time_limit_request, done, request)
