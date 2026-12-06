import re
import tkinter as tk
from tkinter import ttk

from .confirmation import confirm_reset
from .minecraft_window import when_finished
from .operator_bridge import BridgeError
from .operator_ssh import SSHError
from .operator_world import add_scrollbars
from .player_status import (
    CATEGORIES, COMPARISON_COLUMN_LIMIT, HISTORY_LABELS, PERIODS, PLAYER_PAGE_SIZE, comparison_options,
    comparison_rows, fetch_status, ui_time,
)


class PlayerStatusDirectory(tk.Toplevel):
    def __init__(self, parent, io, connection, capability, period, columns, select_player=None, *, history=False):
        super().__init__(parent)
        self.title("Delete History" if history else "Offline Players" if select_player else "Compare Players")
        self.transient(parent.winfo_toplevel())
        self.grab_set()
        self.minsize(630, 350)
        self.geometry("850x490")
        self.io, self.connection = io, connection
        self.select_player = select_player
        self.history = history
        self.can_compare = capability.get("comparison", False) and not history and select_player is None
        self.can_filter_history = capability.get("auditFilters", False)
        self.column_limit = capability.get("comparisonLimit", COMPARISON_COLUMN_LIMIT)
        self.audit_types = {"All Event Types": ""}
        self.audit_types.update({HISTORY_LABELS.get(key, key): key for key in sorted(capability.get("auditMetrics", ()))})
        self.columns = columns
        self.offset = 0
        self.selected = {}
        self.loading = False
        self.scope = tk.StringVar(self, "Offline" if select_player else "All")
        self.period = tk.StringVar(self, period)
        self.search = tk.StringVar(self)
        self.notice = tk.StringVar(self)
        self.category = tk.StringVar(self)
        self.metric = tk.StringVar(self)
        self.detail = tk.StringVar(self)
        self.audit_type = tk.StringVar(self, "All Event Types")
        self.everyone = tk.BooleanVar(self)
        self.options = comparison_options(capability)
        self.autofill = {}
        self.controls = []

        panel = ttk.Frame(self, padding=8)
        panel.pack(fill="both", expand=True)
        filters = ttk.Frame(panel)
        filters.pack(fill="x")
        if not select_player:
            self.combo(filters, self.scope, ("All", "Online", "Offline"), 9, self.reset)
            if self.can_compare:
                self.combo(filters, self.period, PERIODS, 15, self.reset)
        field = ttk.Entry(filters, textvariable=self.search, width=28)
        field.pack(side="left", padx=(0, 4))
        field.bind("<Return>", self.reset)
        self.button(filters, "Search", self.reset)

        if self.can_compare:
            picker = ttk.Frame(panel)
            picker.pack(fill="x", pady=(5, 0))
            self.combo(picker, self.category, self.options, 20, self.set_metrics)
            self.metric_box = self.combo(picker, self.metric, (), 23, self.set_detail)
            self.detail_box = ttk.Entry(picker, textvariable=self.detail, width=17)
            self.detail_box.pack(side="left", padx=(0, 4))
            self.controls.append(self.detail_box)
            self.button(picker, "Add Column", self.add_column)
            self.category.set(next(iter(self.options), ""))
            self.set_metrics()
        if history:
            options = ttk.Frame(panel)
            options.pack(fill="x", pady=(5, 0))
            ttk.Label(options, text="Event type").pack(side="left", padx=(0, 4))
            self.combo(options, self.audit_type, self.audit_types if self.can_filter_history else ("All Event Types",), 29)
            if self.can_filter_history:
                everyone = ttk.Checkbutton(options, text="All players", variable=self.everyone, command=self.scope_changed)
                everyone.pack(side="left", padx=(4, 0))
                self.controls.append(everyone)
            ttk.Label(panel, text="Select multiple rows with Ctrl or Shift. Selections are kept across pages.").pack(anchor="w", pady=(5, 0))

        table_frame = ttk.Frame(panel)
        table_frame.pack(fill="both", expand=True, pady=5)
        table_frame.columnconfigure(0, weight=1)
        table_frame.rowconfigure(0, weight=1)
        self.table = ttk.Treeview(table_frame, show="headings", selectmode="browse" if select_player else "extended")
        self.table.grid(row=0, column=0, sticky="nsew")
        add_scrollbars(table_frame, self.table, 0, horizontal=True)
        self.table.bind("<<TreeviewSelect>>", self.remember_selection)
        self.table.bind("<Double-1>", self.choose)
        if self.can_compare:
            self.table.bind("<Button-3>", self.column_menu)
        bar = ttk.Frame(panel)
        bar.pack(fill="x")
        if select_player:
            self.button(bar, "Load Player", self.choose)
        elif history:
            self.button(bar, "Delete History…", self.delete_selected)
            self.button(bar, "Log Settings…", self.settings)
            self.button(bar, "Clear Selection", self.clear_selection)
        self.next = self.button(bar, "Next", lambda: self.load(self.offset + PLAYER_PAGE_SIZE), side="right")
        self.prev = self.button(bar, "Prev", lambda: self.load(self.offset - PLAYER_PAGE_SIZE), side="right")
        ttk.Label(panel, textvariable=self.notice, wraplength=800).pack(anchor="w", pady=(4, 0))
        self.load()

    def combo(self, parent, variable, values, width, callback=None):
        box = ttk.Combobox(parent, textvariable=variable, values=list(values), width=width, state="readonly")
        box.pack(side="left", padx=(0, 4))
        self.controls.append(box)
        if callback:
            box.bind("<<ComboboxSelected>>", callback)
        return box

    def button(self, parent, text, command, side="left"):
        button = ttk.Button(parent, text=text, command=command)
        button.pack(side=side, padx=(0, 4))
        self.controls.append(button)
        return button

    def request(self, payload, callback):
        if self.loading:
            return
        self.loading = True
        for control in self.controls:
            control.state(["disabled"])
        self.notice.set("Loading…")
        job = self.io.submit(fetch_status, self.connection, payload)

        def finish(task):
            self.loading = False
            for control in self.controls:
                control.state(["!disabled"])
            self.prev.state(["disabled"] if self.offset == 0 else ["!disabled"])
            self.next.state(["disabled"] if self.offset + PLAYER_PAGE_SIZE >= getattr(self, "total", 0) else ["!disabled"])
            try:
                callback(task.result())
            except (BridgeError, SSHError) as error:
                self.notice.set(str(error))
            self.set_detail(reset=False)

        when_finished(self, job, finish)

    def set_metrics(self, _event=None):
        options = self.options.get(self.category.get(), {})
        self.autofill = {label: key for key, label in options.items()}
        self.metric_box.configure(values=("All", *self.autofill))
        self.metric.set("All")
        self.set_detail()

    def set_detail(self, _event=None, *, reset=True):
        if not hasattr(self, "detail_box"):
            return
        if reset:
            self.detail.set("")
        category = CATEGORIES.get(self.category.get())
        allow = category and self.autofill.get(self.metric.get()) in (category.breakdowns or {})
        self.detail_box.state(["!disabled"] if allow and not self.loading else ["disabled"])

    def add_column(self):
        if self.metric.get() == "All":
            additions = {key: label for label, key in self.autofill.items() if key not in self.columns}
        else:
            if not (key := self.autofill.get(self.metric.get())):
                return
            label = self.metric.get()
            if not self.detail_box.instate(["disabled"]) and (detail := self.detail.get().strip().lower()):
                item = detail.removeprefix("minecraft:")
                if not re.fullmatch(r"[a-z0-9_.:-]{1,64}", item):
                    self.notice.set("Use a Minecraft ID such as iron_ore or stone.")
                    return
                key, label = f"{key}:{item}", f"{label} / {detail}"
            additions = {key: label}
        if len(self.columns | additions) > self.column_limit:
            self.notice.set(f"Remove a column before adding more than {self.column_limit}.")
            return
        self.columns.update(additions)
        self.load(self.offset)

    def column_menu(self, event):
        if self.loading or self.table.identify_region(event.x, event.y) != "heading":
            return
        column = self.table.identify_column(event.x)
        if not column:
            return
        key = self.table.column(column, "id")
        if key in self.columns:
            menu = tk.Menu(self.table, tearoff=False)
            menu.add_command(label="Delete Column", command=lambda: self.remove_column(key))
            try:
                menu.tk_popup(event.x_root, event.y_root)
            finally:
                menu.grab_release()

    def remove_column(self, key):
        self.columns.pop(key, None)
        self.load(self.offset)

    def reset(self, _event=None):
        self.load()

    def load(self, offset=0):
        self.remember_selection()
        keys = tuple(self.columns) if self.can_compare and not self.select_player else ()
        payload = {"action": "compare" if keys else "directory", "scope": self.scope.get().lower(),
                   "query": self.search.get().strip()[:100], "offset": offset}
        if keys:
            payload.update(period=PERIODS[self.period.get()], metrics=list(keys))

        def render(data):
            self.offset, self.total = data["offset"], data["total"]
            self.table.delete(*self.table.get_children())
            headings = {"player": "Player", "status": "Status"} | {key: self.columns[key] for key in keys}
            self.table.configure(columns=tuple(headings))
            for key, label in headings.items():
                self.table.heading(key, text=label)
                self.table.column(key, width=max(100, min(260, 8 * len(label) + 22)), stretch=key == "player")
            self.page_names = {}
            for player, values in zip(data["players"], comparison_rows(data, keys)):
                uuid = player["uuid"]
                self.page_names[uuid] = values[0]
                self.table.insert("", "end", iid=uuid, values=values)
            self.table.selection_set([uuid for uuid in self.page_names if uuid in self.selected])
            self.prev.state(["disabled"] if self.offset == 0 else ["!disabled"])
            self.next.state(["disabled"] if self.offset + PLAYER_PAGE_SIZE >= self.total else ["!disabled"])
            self.page_notice()

        self.request(payload, render)

    def page_notice(self):
        start = self.offset + 1 if self.total else 0
        end = self.offset + len(self.page_names)
        selection = (" · All players" if self.everyone.get() else f" · {len(self.selected)} selected") if self.history else ""
        self.notice.set(f"{start}–{end} / {self.total}{selection}"
                        + (" · Update lvl_PlayerStatus to compare statistics." if not self.can_compare and not self.select_player and not self.history else ""))

    def remember_selection(self, _event=None):
        if self.loading or not hasattr(self, "page_names"):
            return
        chosen = set(self.table.selection())
        for uuid, name in self.page_names.items():
            if uuid in chosen:
                self.selected[uuid] = name
            else:
                self.selected.pop(uuid, None)
        self.page_notice()

    def clear_selection(self):
        self.selected.clear()
        self.table.selection_remove(self.table.selection())
        self.page_notice()

    def choose(self, _event=None):
        if self.select_player and (chosen := self.table.selection()):
            self.select_player(chosen[0])
            self.destroy()

    def scope_changed(self):
        if self.everyone.get():
            self.clear_selection()
        self.page_notice()

    def delete_selected(self):
        self.remember_selection()
        everyone = self.everyone.get()
        if not everyone and not self.selected:
            self.notice.set("Select one or more players first.")
            return
        if not everyone and len(self.selected) > PLAYER_PAGE_SIZE:
            self.notice.set(f"Select up to {PLAYER_PAGE_SIZE} players per cleanup.")
            return
        names = "all players" if everyone else ", ".join(sorted(self.selected.values()))
        kind = self.audit_type.get()
        metric = self.audit_types[kind]
        if everyone and not metric:
            self.notice.set("Choose a specific event type to delete it for all players.")
            return
        if confirm_reset(self, f"Delete {kind.lower()} from the history of {names}? Player statistics will be kept."):
            payload = {"action": "audit-delete", **({"all": True} if everyone else {"players": list(self.selected)})}
            if metric:
                payload["metric"] = metric
            self.request(payload, lambda data: self.notice.set(f"Deleted {data['deleted']:,} audit events."))

    def settings(self):
        self.request({"action": "audit-policy"}, self.show_settings)

    def show_settings(self, data):
        self.page_notice()
        dialog = tk.Toplevel(self)
        dialog.title("PlayerStatus Log Settings")
        dialog.transient(self)
        dialog.grab_set()

        def close():
            dialog.destroy()
            self.grab_set()

        dialog.protocol("WM_DELETE_WINDOW", close)
        panel = ttk.Frame(dialog, padding=9)
        panel.pack(fill="both", expand=True)
        status = tk.StringVar(dialog, f"Last automatic cleanup · {ui_time(data.get('lastCleanup'))}")

        def field(row, label, value):
            ttk.Label(panel, text=label).grid(row=row, column=0, sticky="w", pady=3)
            spinner = ttk.Spinbox(panel, from_=1, to=36500, width=9)
            spinner.set(value)
            spinner.grid(row=row, column=1, padx=(8, 0))
            return spinner

        interval = field(0, "Run cleanup every (days)", data["intervalDays"])
        retention = field(1, "Keep recent logs (days)", data["retentionDays"])
        keep_now = field(3, "Keep recent logs in this cleanup (days)", data["retentionDays"])

        def submit(action, **fields):
            values = {}
            for key, widget in fields.items():
                raw = widget.get().strip()
                if not raw.isascii() or not raw.isdecimal() or len(raw) > 5 or not 1 <= int(raw) <= 36500:
                    status.set("Enter a whole number from 1 to 36,500.")
                    return
                values[key] = int(raw)
            if action == "audit-prune" and not confirm_reset(
                    dialog, f"Delete audit events older than {values['keepDays']} days for all players?"):
                return
            close()
            self.request({"action": action, **values}, lambda result: self.notice.set(
                f"Deleted {result['deleted']:,} audit events." if action == "audit-prune" else "Saved automatic cleanup settings."))

        ttk.Button(panel, text="Save Schedule", command=lambda: submit(
            "audit-config", intervalDays=interval, retentionDays=retention)).grid(row=2, column=0, sticky="w")
        ttk.Button(panel, text="Clean Up Now…", command=lambda: submit("audit-prune", keepDays=keep_now)).grid(
            row=4, column=0, sticky="w")
        ttk.Label(panel, textvariable=status).grid(row=5, column=0, columnspan=2, sticky="w", pady=6)
        ttk.Button(panel, text="Close", command=close).grid(row=6, column=1, sticky="e")
