"""Operator Panel presentation for the PlayerStatus API."""

import tkinter as tk
from tkinter import ttk

from PIL import Image, ImageTk

from .item_icons import ItemIcons
from .minecraft import default_game_directory
from .minecraft_window import when_finished
from .operator_bridge import BridgeError
from .operator_ssh import SSHError
from .operator_world import add_scrollbars
from .player_status_admin import PlayerStatusDirectory
from .theme import ROW_BG
from .player_status import (
    CATEGORIES, HISTORY_LABELS, PERIODS, STATUS_LABELS, category_view, coordinates,
    display_counter, fetch_status, live_view, minecraft_items, skin_images, ui_time,
)


class PlayerStatusPanel(ttk.Frame):
    def __init__(self, parent, io, connection, switch_server, show_map=None):
        super().__init__(parent, padding=6)
        self.io, self.connection = io, connection
        self.show_map = show_map
        self.roster = None
        self.capabilities = None
        self.identity = None
        self.header_target = None
        self.loading = None
        self.pending = None
        self.live_timer = None
        self.counter = 0
        self.cursor = [None]
        self.offset = 0
        self.more = None
        self.points = {}
        self.photos = ()
        self.row_photos = ()
        self.artwork = None
        self.target = None
        self.player = tk.StringVar(self)
        self.player_scope = tk.StringVar(self, "Online")
        self.comparison_columns = {}
        self.period = tk.StringVar(self, "All Time")
        self.category = tk.StringVar(self, "Overview")
        self.view = tk.StringVar(self, "Summary")
        self.detail = tk.StringVar(self)
        self.search = tk.StringVar(self)
        self.sort = tk.StringVar(self)
        self.header = tk.StringVar(self, "Select a player or enter a username or UUID.")
        self.status = tk.StringVar(self)
        self.bind("<Destroy>", self.cancel_timer)
        self.columnconfigure(0, weight=1)
        self.rowconfigure(4, weight=1)

        top = ttk.Frame(self)
        top.grid(row=0, column=0, sticky="ew")
        self.avatar = ttk.Label(top)
        self.avatar.pack(side="left", padx=(0, 4))
        self.skin = ttk.Label(top)
        self.skin.pack(side="left", padx=(0, 7))
        ttk.Label(top, textvariable=self.header, justify="left").pack(side="left", fill="x", expand=True)
        ttk.Button(top, text="Refresh", command=self.refresh).pack(side="right")
        self.compare_button = ttk.Button(top, text="Compare Players…", command=self.open_comparison, state="disabled")
        self.compare_button.pack(side="right", padx=(0, 4))
        ttk.Button(top, text="Delete History…", command=self.open_history_cleanup).pack(side="right", padx=(0, 4))

        filters = ttk.Frame(self)
        filters.grid(row=1, column=0, sticky="ew", pady=(5, 0))
        self.server = ttk.Label(filters)
        self.server.pack(side="left", padx=(0, 6))
        ttk.Button(filters, text="Switch server…", command=switch_server).pack(side="left", padx=(0, 8))
        ttk.Label(filters, text="Player").pack(side="left", padx=(0, 4))
        self.scope_box = self.combo(filters, self.player_scope, ("Online",), self.change_player_scope, 8)
        self.players = ttk.Combobox(filters, textvariable=self.player, width=21)
        self.players.pack(side="left")
        self.browse_offline = ttk.Button(filters, text="Browse…", command=self.open_offline)
        self.players.bind("<<ComboboxSelected>>", self.player_changed)
        self.players.bind("<Return>", self.player_changed)
        ttk.Button(filters, text="Load", command=self.player_changed).pack(side="left", padx=(4, 8))
        self.combo(filters, self.period, PERIODS, self.reload)

        views = ttk.Frame(self)
        views.grid(row=2, column=0, sticky="ew", pady=4)
        self.combo(views, self.category, CATEGORIES, self.change_category, 25)
        self.view_box = self.combo(views, self.view, (), self.change_view)
        self.detail_box = self.combo(views, self.detail, (), self.reload, 23)
        self.sort_box = self.combo(views, self.sort, (), self.reload, 14)

        searchbar = ttk.Frame(self)
        searchbar.grid(row=3, column=0, sticky="ew")
        self.search_box = ttk.Entry(searchbar, textvariable=self.search, width=25)
        self.search_box.pack(side="left", padx=(0, 4))
        self.search_box.bind("<Return>", self.reload)
        self.search_button = ttk.Button(searchbar, text="Search", command=self.reload)
        self.search_button.pack(side="left")
        self.copy = ttk.Button(searchbar, text="Copy Coordinates", command=self.copy_point)
        self.copy.pack(side="right")
        self.map_button = ttk.Button(searchbar, text="Open on Map", command=self.open_map_point, state="disabled")
        if show_map is not None:
            self.map_button.pack(side="right", padx=(0, 4))

        self.results = ttk.Frame(self)
        self.results.grid(row=4, column=0, sticky="nsew", pady=4)
        self.results.columnconfigure(0, weight=1)
        self.results.rowconfigure(0, weight=1)
        self.table = ttk.Treeview(self.results, show="headings", selectmode="browse", height=7)
        self.table.grid(row=0, column=0, sticky="nsew")
        self.table.bind("<<TreeviewSelect>>", lambda _event: self.navigation())
        add_scrollbars(self.results, self.table, 0, horizontal=True)
        self.chart = tk.Canvas(self.results, background=ROW_BG, highlightthickness=1, highlightbackground="#555555", height=160)

        toolbar = ttk.Frame(self)
        toolbar.grid(row=5, column=0, sticky="ew")
        self.next = ttk.Button(toolbar, text="Next", command=lambda: self.move(1))
        self.previous = ttk.Button(toolbar, text="Prev", command=lambda: self.move(-1))
        self.next.pack(side="right")
        self.previous.pack(side="right", padx=(0, 4))
        ttk.Label(toolbar, textvariable=self.status, wraplength=565).pack(side="left")
        self.change_category()

    @staticmethod
    def combo(parent, value, options, action, width=16):
        item = ttk.Combobox(parent, textvariable=value, state="readonly", values=list(options), width=width)
        item.pack(side="left", padx=(0, 5))
        item.bind("<<ComboboxSelected>>", action)
        return item

    def update_roster(self, roster):
        if self.roster is None or self.roster.minecraft != roster.minecraft:
            self.artwork = ItemIcons(default_game_directory(), roster.minecraft)
        self.roster = roster
        self.players["values"] = [player.name for player in roster.players] if self.player_scope.get() == "Online" else ()
        self.server.configure(text=f"Server · {roster.server}")

    def activate(self):
        if self.capabilities is None and self.loading is None:
            self.enqueue({"action": "capabilities"}, "capabilities")

    def refresh(self):
        if not self.capabilities or self.capabilities.get("status") != "ready":
            self.enqueue({"action": "capabilities"}, "capabilities")
        else:
            self.header_target = None
            self.query()

    def open_history_cleanup(self):
        capability = self.capabilities or {}
        if not capability.get("auditManagement"):
            self.status.set("Log management is unavailable. Enable player-status-audit in Bridge and reconnect.")
            return
        PlayerStatusDirectory(self, self.io, self.connection, capability, self.period.get(), {}, history=True)

    def open_comparison(self):
        PlayerStatusDirectory(self, self.io, self.connection, self.capabilities, self.period.get(),
                              self.comparison_columns)

    def change_player_scope(self, _event=None):
        if self.player_scope.get() == "Offline":
            self.players["values"] = ()
            self.browse_offline.pack(side="left", after=self.players, padx=(4, 0))
            self.open_offline()
        else:
            self.browse_offline.pack_forget()
            self.players["values"] = [player.name for player in self.roster.players] if self.roster else ()

    def open_offline(self):
        if self.player_scope.get() == "Offline":
            PlayerStatusDirectory(self, self.io, self.connection, self.capabilities, self.period.get(),
                                  {}, self.select_offline)

    def select_offline(self, uuid):
        self.player.set(uuid)
        self.player_changed()

    def player_changed(self, _event=None):
        self.identity = self.header_target = None
        self.header.set("Reading selected player…")
        self.avatar.configure(image="")
        self.skin.configure(image="")
        self.reload()

    def change_category(self, _event=None):
        selected = CATEGORIES[self.category.get()]
        modes = ["Summary"] if selected.metrics else []
        if selected.breakdowns:
            modes.append("Breakdown")
        if selected.charts:
            modes.append("Chart")
        if selected.history:
            modes.append("History")
        if self.category.get() == "Live Status":
            modes.append("Live")
        self.view_box["values"] = modes
        self.view.set(modes[0])
        self.change_view()

    def change_view(self, _event=None):
        selected = CATEGORIES[self.category.get()]
        detail, sort = (), ()
        match self.view.get():
            case "Breakdown":
                detail = tuple(selected.breakdowns.values())
                sort = ("Most first", "Fewest first", "Name")
            case "History":
                available = self.capabilities.get("auditMetrics", []) if self.capabilities else ()
                detail = ("All recorded types", *(HISTORY_LABELS[key] for key in selected.history if key in available))
                sort = ("Newest", "Oldest")
            case "Chart":
                sort = ("Daily", "Weekly", "Monthly")
        self.detail_box["values"] = detail
        self.detail.set(detail[0] if detail else "")
        self.detail_box.state(["!disabled"] if detail else ["disabled"])
        self.sort_box["values"] = sort
        self.sort.set(sort[0] if sort else "")
        self.sort_box.state(["!disabled"] if sort else ["disabled"])
        self.search.set("")
        enabled = self.view.get() in ("Breakdown", "History")
        self.search_box.state(["!disabled"] if enabled else ["disabled"])
        self.search_button.state(["!disabled"] if enabled else ["disabled"])
        self.reload()

    def reload(self, _event=None):
        self.cursor = [None]
        self.offset = 0
        self.query()

    def query(self):
        capability = self.capabilities
        if not capability or capability.get("status") != "ready":
            return
        target = self.player.get().strip()
        if not target:
            self.clear_result()
            self.status.set("Choose a player or enter a username or UUID first.")
            return
        if target != self.target:
            self.identity = self.header_target = None
            self.target = target
        selected = CATEGORIES[self.category.get()]
        view = self.view.get()
        online = self.roster.players if self.roster and self.player_scope.get() == "Online" else ()
        live_uuid = next((p.uuid for p in online if p.name.casefold() == target.casefold()), None)
        payload = {"player": target, "period": PERIODS[self.period.get()]}
        if view == "History" and not capability.get("auditAllowed"):
            self.clear_result()
            self.status.set("Disabled · An administrator can enable player-status-audit in Bridge.")
            return
        match view:
            case "Summary":
                payload.update(action="summary", metrics=[key for key in selected.metrics if key in capability["metrics"]])
            case "Breakdown":
                metric = next(key for key, label in selected.breakdowns.items() if label == self.detail.get())
                if metric in capability.get("disabledMetrics", ()):
                    self.clear_result()
                    self.status.set("Disabled")
                    return
                orders = {"Most first": "descending", "Fewest first": "ascending", "Name": "name"}
                payload.update(action="details", metric=metric, offset=self.offset, sort=orders[self.sort.get()],
                               search=self.search.get().strip())
            case "History":
                chosen = [key for key in selected.history if HISTORY_LABELS[key] == self.detail.get()]
                payload.update(action="audit", metrics=chosen or list(selected.history), sort=self.sort.get().lower(),
                               search=self.search.get().strip())
                if self.cursor[-1]:
                    payload.update(self.cursor[-1])
            case "Chart":
                payload.update(action="series", sort={"Daily": "day", "Weekly": "week", "Monthly": "month"}[self.sort.get()])
            case "Live":
                if live_uuid or len(target) == 36:
                    payload.update(action="live", player=live_uuid or target)
                else:
                    payload.update(action="summary", metrics=[])
        self.enqueue(payload, view)

    def enqueue(self, payload, view):
        if self.live_timer is not None:
            self.after_cancel(self.live_timer)
            self.live_timer = None
        self.counter += 1
        self.clear_result()
        self.status.set("Loading…")
        self.pending = (self.counter, payload, view, self.header_target)
        if self.loading is None:
            self.start()

    def start(self):
        token, payload, view, header = self.pending
        self.pending = None
        self.loading = self.io.submit(self.load, payload, view, header)
        when_finished(self, self.loading, lambda task: self.finish(task, token, view))

    def load(self, payload, view, header):
        data = fetch_status(self.connection, payload)
        if view == "Live" and payload["action"] == "live":
            return data, data
        uuid = data.get("uuid") or (payload.get("player") if len(payload.get("player", "")) == 36 else None)
        live = fetch_status(self.connection, {"action": "live", "player": uuid}) if uuid and (uuid != header or view == "Live") else None
        return data, live

    def finish(self, task, token, view):
        self.loading = None
        if token == self.counter:
            try:
                data, live = task.result()
                if view == "capabilities":
                    self.capabilities = data
                    self.scope_box.configure(values=("Online", "Offline") if data.get("directory") else ("Online",))
                    if not data.get("directory"):
                        self.player_scope.set("Online")
                    self.compare_button.state(["!disabled"] if data.get("directory") else ["disabled"])
                    self.change_view()
                    if not self.player.get() or data.get("status") != "ready":
                        self.status.set(STATUS_LABELS.get(data.get("status"), "Not Supported"))
                else:
                    self.render(view, data, live, token)
            except (BridgeError, SSHError) as error:
                if self.header.get() == "Reading selected player…":
                    self.header.set("Could not load the selected player.")
                self.status.set(str(error))
        if self.pending is not None and self.loading is None:
            self.start()

    def render(self, view, data, live, token):
        identity = data.get("uuid") or (live or {}).get("uuid")
        if identity:
            self.identity = identity
        if live is not None:
            self.header_target = self.identity
            idle = "AFK" if live.get("afk") else "Active" if "afk" in live else "AFK unavailable"
            place = f"{live['world']} · {live.get('dimension', '')}" if "world" in live else "World unavailable"
            login = live.get("lastLogin", "No Data")
            self.header.set(f"{live.get('name') or data.get('name') or self.player.get()} · {'Online' if live['online'] else 'Offline'} · {idle}\n"
                            f"{self.identity or ''}\n{place} · Last login {login}")
            if texture := live.get("texture"):
                image_job = self.io.submit(skin_images, texture)
                when_finished(self, image_job, lambda job: self.show_artwork(job.result(), token))
        if data.get("found") is False and view != "Live":
            self.status.set("Several players share that name. Enter the UUID." if data.get("ambiguous") else "No Data · No statistics recorded for this player.")
            return
        if data.get("found") is False and not live:
            self.status.set("No Data · Player not found.")
            return
        note = CATEGORIES[self.category.get()].notice
        match view:
            case "Summary":
                self.rows(("Statistic", "Value"), category_view(self.category.get(), data, self.capabilities))
            case "Breakdown":
                metric = next(key for key, title in CATEGORIES[self.category.get()].breakdowns.items() if title == self.detail.get())
                self.rows(("Type", "Value"), [(row["key"], display_counter(metric, row["value"])) for row in data["rows"]])
                self.load_row_artwork(metric, (row["key"] for row in data["rows"]), token)
                self.more = data.get("more")
                if not data["rows"]:
                    note = "No Data"
            case "History":
                entries = [(event["metric"], ui_time(event["time"]), event["worldName"],
                            event.get("dimension", "—"), coordinates(event), event.get("detail", "")) for event in data["events"]]
                self.rows(("Event", "Date and Time", "Server", "World", "Dimension", "Coordinates", "Details"),
                          [(HISTORY_LABELS.get(kind, kind), entry[0], data.get("serverId", self.roster.server), *entry[1:])
                           for kind, *entry in entries])
                self.load_row_artwork("events", (event["metric"] for event in data["events"]), token)
                self.points = dict(zip(self.table.get_children(), data["events"]))
                if "before" in data:
                    self.more = {"before": data["before"], "beforeId": data["beforeId"]}
                if not entries:
                    note = "Disabled" if data.get("disabled") else "No Data"
            case "Chart":
                self.draw_chart(data["series"])
                note = note if data["series"] else "No Data"
            case "Live":
                self.rows(("Field", "Value"), live_view(live, self.capabilities["auditAllowed"]))
                if not live["online"]:
                    note = "Offline"
                elif self.winfo_ismapped():
                    self.live_timer = self.after(5000, self.poll_live)
        self.status.set(f"{note} · Updated {ui_time(data.get('asOf'))}" if note else f"Updated {ui_time(data.get('asOf'))}")
        self.navigation()

    def poll_live(self):
        self.live_timer = None
        if self.winfo_ismapped() and self.view.get() == "Live" and self.loading is None:
            self.query()

    def cancel_timer(self, event):
        if event.widget is self and self.live_timer is not None:
            self.after_cancel(self.live_timer)
            self.live_timer = None

    def show_artwork(self, artwork, token):
        if token != self.counter:
            return
        skin, avatar = artwork
        if skin is not None and avatar is not None:
            self.photos = (ImageTk.PhotoImage(skin, master=self),
                           ImageTk.PhotoImage(avatar.resize((32, 32), Image.Resampling.NEAREST), master=self))
            self.skin.configure(image=self.photos[0])
            self.avatar.configure(image=self.photos[1])

    def clear_result(self):
        self.table.delete(*self.table.get_children())
        self.points = {}
        self.more = None
        self.chart.grid_remove()
        self.table["show"] = "headings"
        self.table.grid()
        self.navigation()

    def rows(self, columns, rows):
        self.table["columns"] = columns
        for column in columns:
            self.table.heading(column, text=column)
            self.table.column(column, width=170 if column in ("Date and Time", "Details") else 125, minwidth=78)
        for row in rows:
            self.table.insert("", "end", values=row)

    def load_row_artwork(self, metric, keys, token):
        items = minecraft_items(metric, keys)
        if not items or self.artwork is None:
            return
        rows = self.table.get_children()
        job = self.io.submit(self.artwork.load, items)
        when_finished(self, job, lambda result: self.show_row_artwork(result, token, rows, items))

    def show_row_artwork(self, task, token, rows, items):
        if token != self.counter:
            return
        images = task.result()
        if not any(images.values()):
            return
        self.table["show"] = "tree headings"
        self.table.heading("#0", text="Icon")
        self.table.column("#0", width=33, minwidth=33, stretch=False)
        self.row_photos = []
        for iid, key in zip(rows, items):
            image = images.get(key)
            if image is not None:
                photo = ImageTk.PhotoImage(image.resize((16, 16), Image.Resampling.NEAREST), master=self)
                self.row_photos.append(photo)
                self.table.item(iid, image=photo)

    def draw_chart(self, series):
        if not series:
            return
        self.table.grid_remove()
        self.chart.grid(row=0, column=0, sticky="nsew")
        self.chart.delete("all")
        self.chart.update_idletasks()
        width = self.chart.winfo_width()
        height = self.chart.winfo_height()
        maximum = max((row.get("playtime_ms", 0) for row in series), default=0) or 1
        step = max(1, (width - 30) / len(series))
        self.chart.create_text(8, 8, anchor="nw", text="Active time (blue) and AFK time (gray)", fill="#E0E0E0")
        for index, row in enumerate(series):
            x = 15 + step * index
            base = height - 23
            active = min(maximum, row.get("active_ms", 0)) * (height - 53) / maximum
            afk = min(maximum, row.get("afk_ms", 0)) * (height - 53) / maximum
            self.chart.create_rectangle(x, base - active, x + max(1, step - 2), base, fill="#55AAFF", width=0)
            self.chart.create_rectangle(x, base - active - afk, x + max(1, step - 2), base - active, fill="#7A7A7A", width=0)
            if index in (0, len(series) - 1):
                self.chart.create_text(x, height - 17, anchor="nw" if index == 0 else "ne", text=row["date"], fill="#E0E0E0")

    def navigation(self):
        view = self.view.get()
        enable_prev = len(self.cursor) > 1 if view == "History" else view == "Breakdown" and self.offset > 0
        self.previous.state(["!disabled"] if enable_prev else ["disabled"])
        self.next.state(["!disabled"] if self.more else ["disabled"])
        selection = self.table.selection()
        point = self.points.get(selection[0]) if selection else None
        self.copy.state(["!disabled"] if point else ["disabled"])
        self.map_button.state(["!disabled"] if point and point.get("world") else ["disabled"])

    def move(self, by):
        if self.view.get() == "History":
            if by > 0 and self.more:
                self.cursor.append(self.more)
            elif by < 0 and len(self.cursor) > 1:
                self.cursor.pop()
        elif self.view.get() == "Breakdown":
            self.offset = max(0, self.offset + by * 30)
        self.query()

    def open_map_point(self):
        selection = self.table.selection()
        point = self.points.get(selection[0]) if selection else None
        if self.show_map is not None and point and point.get("world"):
            self.show_map(point, HISTORY_LABELS.get(point["metric"], point["metric"]))

    def copy_point(self):
        selection = self.table.selection()
        if selection and selection[0] in self.points:
            self.clipboard_clear()
            self.clipboard_append(coordinates(self.points[selection[0]]))
