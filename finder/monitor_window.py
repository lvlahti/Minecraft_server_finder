"""Show saved monitors, observed history, and per-server controls."""

from concurrent.futures import Future, ThreadPoolExecutor
from datetime import datetime
import sqlite3
import tkinter as tk
from tkinter import messagebox, ttk

from .minecraft_window import when_finished
from .models import Endpoint, bounded_int
from .monitoring import AlertSettings, DEFAULT_INTERVAL, HISTORY_PAGE_SIZE, Check, Downtime, Monitor, Summary
from .theme import FACE, GOLD, ROW_ALT, ROW_BG, TEXT, TEXT_MUTED, resolve_font_family


def display_time(value: float | None) -> str:
    if value is not None:
        try:
            return datetime.fromtimestamp(value).strftime("%Y-%m-%d %H:%M:%S")
        except (OverflowError, OSError, ValueError):
            pass
    return "N/A"


def show_alert(parent: tk.Tk, messages: tuple[str, ...]) -> tk.Toplevel:
    window = tk.Toplevel(parent)
    window.withdraw()
    window.overrideredirect(True)
    window.attributes("-topmost", True)
    window.configure(background="#000000")
    outer = tk.Frame(window, background="#000000", padx=2, pady=2)
    outer.pack(fill="both", expand=True)
    border = tk.Frame(outer, background="#555555", padx=2, pady=2)
    border.pack(fill="both", expand=True)
    panel = tk.Frame(border, background="#212121", padx=10, pady=8)
    panel.pack(fill="both", expand=True)
    font_family = resolve_font_family(parent)
    ttk.Button(panel, text="Close", command=window.destroy).pack(side="right", padx=(8, 0), anchor="n")
    tk.Label(panel, text="\n".join(messages), wraplength=355, justify="left", anchor="w",
             background="#212121", foreground=GOLD, font=(font_family, 9)).pack(side="left")
    window.update_idletasks()
    x = max(0, window.winfo_screenwidth() - window.winfo_reqwidth() - 18)
    y = max(0, window.winfo_screenheight() - window.winfo_reqheight() - 62)
    window.geometry(f"+{x}+{y}")
    window.deiconify()
    parent.after(8500, lambda: window.destroy() if window.winfo_exists() else None)
    return window


class HistoryChart(tk.Canvas):
    def __init__(self, parent: ttk.LabelFrame, field: str, color: str) -> None:
        super().__init__(parent, background=ROW_BG, highlightthickness=1, highlightbackground="#555555", height=104)
        self.field, self.color = field, color
        self.samples: tuple[Check, ...] = ()
        self.bind("<Configure>", self.draw)

    def set_samples(self, samples: tuple[Check, ...]) -> None:
        self.samples = samples
        self.draw()

    def draw(self, _event: tk.Event | None = None) -> None:
        self.delete("all")
        width, height = self.winfo_width(), self.winfo_height()
        if width < 100 or height < 55:
            return
        points = [(check, getattr(check, self.field)) for check in reversed(self.samples)]
        values = [value for _, value in points if value is not None]
        if not values:
            self.create_text(width // 2, height // 2, text="No reported values", fill=TEXT_MUTED)
            return
        top, bottom, left, right = 10, height - 23, 45, width - 12
        timestamps = [check.checked for check, _ in points]
        start, end = min(timestamps), max(timestamps)
        span = end - start
        maximum = max(1, max(values))
        for value in (0, maximum):
            y = bottom - (bottom - top) * value / maximum
            self.create_line(left, y, right, y, fill="#2C2C2C")
            self.create_text(left - 5, y, text=str(value), anchor="e", fill="#E0E0E0")
        self.create_line(left, top, left, bottom, fill="#6E6E6E")
        label = lambda t: datetime.fromtimestamp(t).strftime("%m-%d %H:%M:%S")
        self.create_text(left, height - 10, text=label(start), anchor="w", fill="#E0E0E0")
        if span > 0:
            self.create_text(right, height - 10, text=label(end), anchor="e", fill="#E0E0E0")

        previous = None
        for check, value in points:
            if value is None:
                previous = None
                continue
            x = left + (right - left) * ((check.checked - start) / span if span > 0 else 0.5)
            y = bottom - (bottom - top) * value / maximum
            if previous is not None and check.linked:
                self.create_line(*previous, x, y, fill=self.color, width=2)
            self.create_oval(x - 2, y - 2, x + 2, y + 2, fill=self.color, outline="")
            previous = (x, y)


class MonitorDialog:
    def __init__(self, parent: tk.Misc, io: ThreadPoolExecutor, monitor: Monitor,
                 endpoint: Endpoint | None = None, name: str = "") -> None:
        self.io, self.monitor = io, monitor
        self.candidate, self.name = endpoint, name
        self.rows: dict[str, Endpoint] = {}
        self.revision = -1
        self.checks_before: int | None = None
        self.downtime_before: int | None = None
        self.history_key = None
        self.future: Future | None = None
        self.checks: tuple[Check, ...] = ()
        self.events: tuple[Downtime, ...] = ()
        self.timer: str | None = None

        self.window = tk.Toplevel(parent)
        self.window.configure(background=FACE)
        self.window.title("Server Monitoring")
        self.window.transient(parent)
        self.window.minsize(630, 445)
        self.window.protocol("WM_DELETE_WINDOW", self.close)
        self.window.bind("<Destroy>", self.cancel_timer)
        self.interval = tk.StringVar(master=self.window, value=str(DEFAULT_INTERVAL))
        self.notice = tk.StringVar(master=self.window)
        panel = ttk.Frame(self.window, padding=10)
        panel.pack(fill="both", expand=True)
        panel.columnconfigure(0, weight=1)
        panel.rowconfigure(3, weight=1)

        self.targets = self.create_table(panel, 0, (
            ("name", "Name", 128), ("address", "Address", 184), ("edition", "Edition", 64),
            ("status", "Status", 125),
        ), height=4)
        self.targets.bind("<<TreeviewSelect>>", self.on_selection)
        options = ttk.Frame(panel)
        options.grid(row=1, column=0, sticky="ew", pady=(7, 7))
        ttk.Label(options, text="Interval (seconds)").pack(side="left", padx=(0, 5))
        self.interval_entry = ttk.Entry(options, textvariable=self.interval, width=8)
        self.interval_entry.pack(side="left", padx=(0, 8))
        self.start_button = ttk.Button(options, text="Start Monitoring", command=self.start)
        self.start_button.pack(side="left", padx=(0, 4))
        self.stop_button = ttk.Button(options, text="Stop Monitoring", command=self.stop)
        self.stop_button.pack(side="left")
        ttk.Button(options, text="Close", command=self.close).pack(side="right")

        notices = ttk.LabelFrame(panel, text="Notifications", padding=(6, 3))
        notices.grid(row=2, column=0, sticky="ew", pady=(0, 7))
        self.alert_offline, self.alert_recovery, self.alert_room = (
            tk.BooleanVar(master=self.window) for _ in range(3)
        )
        self.alert_buttons = []
        for label, variable in (("After two missed checks", self.alert_offline),
                                ("Back online", self.alert_recovery), ("A slot opens", self.alert_room)):
            button = ttk.Checkbutton(notices, text=label, variable=variable)
            button.pack(side="left", padx=(0, 12))
            self.alert_buttons.append(button)

        tabs = ttk.Notebook(panel)
        tabs.grid(row=3, column=0, sticky="nsew")
        summary_tab = ttk.Frame(tabs, padding=9)
        chart_tab = ttk.Frame(tabs, padding=6)
        downtime_tab = ttk.Frame(tabs, padding=6)
        tabs.add(summary_tab, text="Summary")
        tabs.add(chart_tab, text="Ping & Players")
        tabs.add(downtime_tab, text="Downtime History")

        self.metrics = {}
        for index, key in enumerate(("Status", "First Seen", "Last Seen", "Last Checked", "Average Ping", "Peak Players")):
            value = tk.StringVar(master=summary_tab, value="N/A")
            self.metrics[key] = value
            ttk.Label(summary_tab, text=key, width=16).grid(row=index, column=0, sticky="w", pady=2)
            ttk.Label(summary_tab, textvariable=value).grid(row=index, column=1, sticky="w", pady=2)

        chart_tab.columnconfigure(0, weight=1)
        chart_tab.rowconfigure((0, 1), weight=1)
        self.charts = []
        for index, (title, field, color) in enumerate((
            ("Ping history (ms)", "ping", "#55FFFF"), ("Players online", "players", "#55FF55"),
        )):
            box = ttk.LabelFrame(chart_tab, text=title, padding=4)
            box.grid(row=index, column=0, sticky="nsew", pady=(0, 4))
            chart = HistoryChart(box, field, color)
            chart.pack(fill="both", expand=True)
            self.charts.append(chart)
        self.older_checks, self.newest_checks = self.paging(chart_tab, 2, False)

        downtime_tab.columnconfigure(0, weight=1)
        downtime_tab.rowconfigure(0, weight=1)
        self.downtime = self.create_table(downtime_tab, 0, (
            ("first", "First failed check", 151), ("last", "Last failed check", 151),
            ("recovered", "Next observed online", 151), ("state", "State", 99),
        ), height=8)
        self.older_events, self.newest_events = self.paging(downtime_tab, 1, True)
        ttk.Label(panel, textvariable=self.notice, padding=(5, 3), wraplength=595, relief="sunken").grid(
            row=4, column=0, sticky="ew", pady=(7, 0)
        )
        self.refresh_targets()
        selected = self.item_id(endpoint) if endpoint else next(iter(self.rows), "")
        if selected:
            self.targets.selection_set(selected)
        self.on_selection()
        self.poll()

    def create_table(self, parent: ttk.Frame, row: int, columns: tuple, *, height: int) -> ttk.Treeview:
        frame = ttk.Frame(parent, relief="sunken", borderwidth=1)
        frame.grid(row=row, column=0, sticky="nsew")
        frame.rowconfigure(0, weight=1)
        frame.columnconfigure(0, weight=1)
        table = ttk.Treeview(frame, columns=[key for key, _, _ in columns], show="headings", selectmode="browse", height=height)
        for key, label, width in columns:
            table.heading(key, text=label)
            table.column(key, width=width, minwidth=width, stretch=key in ("name", "address", "state"))
        table.grid(row=0, column=0, sticky="nsew")
        scrollbar = ttk.Scrollbar(frame, command=table.yview)
        scrollbar.grid(row=0, column=1, sticky="ns")
        table.configure(yscrollcommand=scrollbar.set)
        table.tag_configure("alternate", background=ROW_ALT)
        return table

    def paging(self, parent: ttk.Frame, row: int, downtime: bool) -> tuple[ttk.Button, ttk.Button]:
        frame = ttk.Frame(parent)
        frame.grid(row=row, column=0, sticky="ew", pady=(3, 0))
        older = ttk.Button(frame, text="Older", command=lambda: self.page(downtime, True))
        newest = ttk.Button(frame, text="Newest", command=lambda: self.page(downtime, False))
        older.pack(side="left")
        newest.pack(side="left", padx=(4, 0))
        return older, newest

    @staticmethod
    def item_id(endpoint: Endpoint) -> str:
        return f"{endpoint.edition}|{endpoint.address}"

    def selected(self) -> Endpoint | None:
        items = self.targets.selection()
        return self.rows.get(items[0]) if items else None

    def refresh_targets(self) -> None:
        summaries = self.monitor.summaries
        endpoints = list(summaries)
        if self.candidate is not None and self.candidate not in summaries:
            endpoints.append(self.candidate)
        self.rows = {self.item_id(endpoint): endpoint for endpoint in endpoints}
        for index, (item, endpoint) in enumerate(self.rows.items()):
            summary = summaries.get(endpoint)
            name = summary.name if summary else self.name or endpoint.address
            values = (name, endpoint.address, endpoint.edition, self.monitor.status(endpoint))
            tags = ("alternate",) if index % 2 else ()
            if self.targets.exists(item):
                self.targets.item(item, values=values, tags=tags)
            else:
                self.targets.insert("", "end", iid=item, values=values, tags=tags)
        self.targets.set_children("", *self.rows)

    def on_selection(self, _event: tk.Event | None = None) -> None:
        summary = self.monitor.summaries.get(self.selected())
        self.interval.set(str(summary.interval if summary else DEFAULT_INTERVAL))
        alerts = summary.alerts if summary else AlertSettings()
        self.alert_offline.set(alerts.offline)
        self.alert_recovery.set(alerts.recovery)
        self.alert_room.set(alerts.room)
        self.checks_before = self.downtime_before = None
        self.history_key = None
        self.clear_history()
        self.notice.set("")
        self.update_summary()

    def update_summary(self) -> None:
        endpoint = self.selected()
        summary = self.monitor.summaries.get(endpoint)
        active = endpoint in self.monitor.active
        self.start_button.configure(state="normal" if endpoint and not active else "disabled")
        self.stop_button.configure(state="normal" if active else "disabled")
        self.interval_entry.configure(state="normal" if endpoint and not active else "disabled")
        for button in self.alert_buttons:
            button.configure(state="normal" if endpoint and not active else "disabled")
        report = {"Status": self.monitor.status(endpoint)}
        if summary:
            report.update({"First Seen": display_time(summary.first_seen), "Last Seen": display_time(summary.last_seen),
                           "Last Checked": display_time(summary.last_checked)})
            if summary.average_ping is not None:
                report["Average Ping"] = f"{summary.average_ping:.1f} ms"
            if summary.peak_players is not None:
                report["Peak Players"] = f"{summary.peak_players:,}"
        for key, variable in self.metrics.items():
            variable.set(report.get(key, "N/A"))
        if endpoint in self.monitor.errors:
            self.notice.set("The last check could not be recorded. Monitoring will retry.")
        elif endpoint is None:
            self.notice.set("Select a server from the results or Saved Servers to start monitoring it.")

    def start(self) -> None:
        endpoint = self.selected()
        if endpoint is None or endpoint in self.monitor.active:
            return
        try:
            interval = bounded_int(self.interval.get(), "Interval", 5, 2**31 - 1)
        except ValueError as error:
            self.notice.set(str(error))
            return
        if not messagebox.askyesno("Start Monitoring",
                                   f"Send status checks to {endpoint.address} every {interval:,} seconds while Finder is open?\n\n"
                                   "Continue only if you have permission to monitor this server.", parent=self.window):
            return
        summary = self.monitor.summaries.get(endpoint)
        try:
            name = summary.name if summary else self.name
            alerts = AlertSettings(self.alert_offline.get(), self.alert_recovery.get(), self.alert_room.get())
            self.monitor.start(endpoint, name, interval, alerts)
        except (OSError, sqlite3.Error):
            self.notice.set("Could not save this monitor. Check access to the monitoring database.")
            return
        self.notice.set("Monitoring started.")
        self.update_summary()

    def stop(self) -> None:
        endpoint = self.selected()
        if endpoint in self.monitor.active:
            try:
                self.monitor.stop(endpoint)
            except sqlite3.Error:
                self.notice.set("Monitoring stopped. The database could not record the stop.")
            else:
                self.notice.set("Monitoring stopped. Saved observations are available below.")
            self.update_summary()

    def page(self, downtime: bool, older: bool) -> None:
        if self.future is not None:
            return
        if downtime:
            self.downtime_before = self.events[HISTORY_PAGE_SIZE - 1].id if older else None
        else:
            self.checks_before = self.checks[HISTORY_PAGE_SIZE - 1].id if older else None
        self.request_history()

    def history_request(self):
        summary = self.monitor.summaries.get(self.selected())
        if summary is None:
            return None
        return summary.id, self.checks_before, self.downtime_before, summary.last_checked

    def request_history(self) -> None:
        request = self.history_request()
        if request is None or request == self.history_key or self.future is not None:
            return
        self.future = self.io.submit(self.monitor.store.history, *request[:3])
        when_finished(self.window, self.future, lambda future: self.finish_history(future, request))

    def finish_history(self, future: Future, request: tuple) -> None:
        self.future = None
        current = self.history_request()
        if current is None or request[:3] != current[:3]:
            return
        self.history_key = request
        try:
            self.checks, self.events = future.result()
        except sqlite3.Error:
            self.notice.set("Could not read the monitor's history.")
            return
        self.render_history(self.monitor.summaries.get(self.selected()))

    def clear_history(self) -> None:
        self.checks = self.events = ()
        self.render_history(None)

    def render_history(self, summary: Summary | None) -> None:
        for chart in self.charts:
            chart.set_samples(self.checks[:HISTORY_PAGE_SIZE])
        self.downtime.delete(*self.downtime.get_children())
        for index, event in enumerate(self.events[:HISTORY_PAGE_SIZE]):
            mode = "Recovered" if event.recovered is not None else "Unknown"
            if (summary and event.recovered is None and event.last == summary.last_checked
                    and self.monitor.status(summary.endpoint) == "Offline"):
                mode = "Offline"
            self.downtime.insert("", "end", values=(display_time(event.first), display_time(event.last),
                                                  display_time(event.recovered), mode),
                                 tags=("alternate",) if index % 2 else ())
        self.older_checks.configure(state="normal" if len(self.checks) > HISTORY_PAGE_SIZE else "disabled")
        self.older_events.configure(state="normal" if len(self.events) > HISTORY_PAGE_SIZE else "disabled")
        self.newest_checks.configure(state="normal" if self.checks_before is not None else "disabled")
        self.newest_events.configure(state="normal" if self.downtime_before is not None else "disabled")

    def poll(self) -> None:
        if self.revision != self.monitor.revision or self.metrics["Status"].get() != self.monitor.status(self.selected()):
            self.revision = self.monitor.revision
            self.refresh_targets()
            self.update_summary()
            self.render_history(self.monitor.summaries.get(self.selected()))
        self.request_history()
        self.timer = self.window.after(350, self.poll)

    def close(self) -> None:
        self.window.destroy()

    def cancel_timer(self, event: tk.Event) -> None:
        if event.widget is self.window and self.timer is not None:
            self.window.after_cancel(self.timer)
