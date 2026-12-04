"""Server controls and the live player's numeric attributes."""

from concurrent.futures import Future, ThreadPoolExecutor
from math import isfinite
import re
import tkinter as tk
from tkinter import ttk

from .minecraft_window import when_finished
from .operator_actions import GAME_MODES, point_dialog
from .operator_bridge import (
    BatchResult, BridgeConnection, BridgeError, OfflinePlayer, OperatorPlayer, OperatorRoster, OperatorWorld,
    PlayerAttribute, ServerSettings, WorldSettings, fetch_roster, get_attributes, get_server_settings,
    manage_online_players, manage_player,
)
from .operator_ssh import SSHError
from .operator_world import EntityWindow, EssentialsLocationsWindow, point_label

TIMES = {"Day": 1000, "Noon": 6000, "Night": 13000, "Midnight": 18000}
JAVA_USERNAME = re.compile(r"[A-Za-z0-9_]{1,16}")


class ServerSettingsPanel:
    def __init__(self, parent: tk.Misc, io: ThreadPoolExecutor, connection: BridgeConnection,
                 roster: OperatorRoster | None = None) -> None:
        self.io, self.connection = io, connection
        self.has_essentials = bool(roster and roster.essentials)
        self.has_entities = bool(roster and roster.entity_controls)
        self.locations_window: EssentialsLocationsWindow | None = None
        self.entities_window: EntityWindow | None = None
        self.snapshot: ServerSettings | None = None
        self.timer: str | None = None
        self.reading = False
        self.writing = False
        self.change_count = 0
        self.window = ttk.Frame(parent, padding=6)
        self.window.pack(fill="both", expand=True)
        self.status = tk.StringVar(self.window, value="Reading server settings…")
        self.current_rate = tk.StringVar(self.window)
        self.rate = tk.StringVar(self.window)
        self.world = tk.StringVar(self.window)
        self.pvp = tk.BooleanVar(self.window)
        self.keep_inventory = tk.BooleanVar(self.window)
        self.weather = tk.StringVar(self.window)
        self.difficulty = tk.StringVar(self.window)
        self.time = tk.StringVar(self.window)
        self.default_mode = tk.StringVar(self.window)
        self.spawn_point = tk.StringVar(self.window)
        self.whitelist_enabled = tk.BooleanVar(self.window)
        self.whitelist_name = tk.StringVar(self.window)
        self.whitelist_note = tk.StringVar(self.window)
        self.whitelist_rows: tuple[OfflinePlayer, ...] = ()

        panel = self.window
        columns = ttk.Frame(panel)
        columns.pack(fill="both", expand=True)
        columns.columnconfigure(0, weight=1)
        columns.columnconfigure(1, weight=1)
        columns.rowconfigure(0, weight=1)
        general = ttk.Frame(columns)
        general.grid(row=0, column=0, sticky="nsew", padx=(0, 8))
        ticks = ttk.Labelframe(general, text="Server ticks", padding=8)
        ticks.pack(fill="x")
        ttk.Label(ticks, textvariable=self.current_rate).grid(row=0, column=0, columnspan=3, sticky="w", pady=(0, 6))
        ttk.Label(ticks, text="Tick rate").grid(row=1, column=0, padx=(0, 5))
        self.rate_entry = ttk.Entry(ticks, textvariable=self.rate, width=10)
        self.rate_entry.grid(row=1, column=1, padx=(0, 5))
        self.rate_entry.bind("<Return>", lambda _event: self.apply_rate())
        self.apply_rate_button = ttk.Button(ticks, text="Apply", command=self.apply_rate)
        self.apply_rate_button.grid(row=1, column=2, padx=(0, 10))
        self.freeze_button = ttk.Button(ticks, text="Freeze ticks", command=self.toggle_ticks)
        self.freeze_button.grid(row=1, column=3)

        world = ttk.Labelframe(general, text="World", padding=8)
        world.pack(fill="x", pady=(8, 0))
        world.columnconfigure(1, weight=1)
        ttk.Label(world, text="World").grid(row=0, column=0, sticky="w", padx=(0, 6))
        self.world_box = ttk.Combobox(world, textvariable=self.world, state="readonly")
        self.world_box.grid(row=0, column=1, columnspan=2, sticky="ew")
        self.world_box.bind("<<ComboboxSelected>>", lambda _event: self.render())
        self.pvp_check = ttk.Checkbutton(world, text="PvP", variable=self.pvp,
                                        command=lambda: self.change("pvp", self.pvp.get(), True))
        self.pvp_check.grid(row=1, column=0, sticky="w", pady=(6, 4))
        self.keep_check = ttk.Checkbutton(world, text="Keep inventory", variable=self.keep_inventory,
                                         command=lambda: self.change("keep-inventory", self.keep_inventory.get(), True))
        self.keep_check.grid(row=1, column=1, sticky="w", pady=(6, 4))
        self.weather_box = self.world_choice(world, 2, "Weather", self.weather, ("Clear", "Rain", "Thunder"),
                                             lambda: self.change("weather", self.weather.get().lower(), True))
        self.difficulty_box = self.world_choice(world, 3, "Difficulty", self.difficulty,
                                                ("Peaceful", "Easy", "Normal", "Hard"),
                                                lambda: self.change("difficulty", self.difficulty.get().upper(), True))
        self.time_box = self.world_choice(world, 4, "Set time", self.time, tuple(TIMES), self.change_time)
        self.current_time = ttk.Label(world)
        self.current_time.grid(row=4, column=2, padx=(6, 0), sticky="w")
        spawn = ttk.Frame(world)
        spawn.grid(row=5, column=0, columnspan=3, sticky="ew", pady=(7, 0))
        ttk.Label(spawn, textvariable=self.spawn_point, wraplength=200).pack(side="left", fill="x", expand=True)
        self.spawn_button = ttk.Button(spawn, text="Set Spawn…", command=self.edit_spawn)
        self.spawn_button.pack(side="right", padx=(5, 0))
        access = ttk.Frame(general)
        access.pack(fill="x", pady=(8, 0))
        access.columnconfigure(1, weight=1)
        self.default_mode_box = self.world_choice(access, 0, "Default Game Mode", self.default_mode, GAME_MODES,
                                                  self.change_default_mode)
        self.warps_button = ttk.Button(access, text="Warps & Jails…", command=self.open_locations)
        self.entities_button = ttk.Button(access, text="Entities…", command=self.open_entities)
        if self.has_essentials:
            self.warps_button.grid(row=1, column=0, sticky="w", pady=(5, 0))
        if self.has_entities:
            self.entities_button.grid(row=1, column=1, sticky="w", pady=(5, 0))
        self.build_whitelist(columns)
        footer = ttk.Frame(panel)
        footer.pack(fill="x", pady=(8, 0))
        ttk.Label(footer, textvariable=self.status, wraplength=340).pack(side="left", fill="x")
        self.render()
        self.window.bind("<Map>", self.resume)

    def build_whitelist(self, parent: ttk.Frame) -> None:
        box = ttk.Labelframe(parent, text="Whitelist", padding=8)
        box.grid(row=0, column=1, sticky="nsew")
        box.columnconfigure(0, weight=1)
        box.rowconfigure(1, weight=1)
        self.whitelist_check = ttk.Checkbutton(
            box, text="Enable whitelist", variable=self.whitelist_enabled,
            command=lambda: self.change("whitelist-enabled", self.whitelist_enabled.get()),
        )
        self.whitelist_check.grid(row=0, column=0, sticky="w", pady=(0, 5))
        self.whitelist_table = ttk.Treeview(box, columns=("player",), show="headings", selectmode="browse", height=5)
        self.whitelist_table.heading("player", text="Allowed players")
        self.whitelist_table.column("player", width=225, minwidth=110)
        self.whitelist_table.grid(row=1, column=0, sticky="nsew")
        scrollbar = ttk.Scrollbar(box, command=self.whitelist_table.yview)
        scrollbar.grid(row=1, column=1, sticky="ns")
        self.whitelist_table.configure(yscrollcommand=scrollbar.set)
        self.whitelist_table.bind("<<TreeviewSelect>>", lambda _event: self.whitelist_controls())
        add_row = ttk.Frame(box)
        add_row.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(7, 0))
        ttk.Label(add_row, text="Java username").pack(side="left", padx=(0, 5))
        self.whitelist_entry = ttk.Entry(add_row, textvariable=self.whitelist_name, width=16)
        self.whitelist_entry.pack(side="left", fill="x", expand=True)
        self.whitelist_entry.bind("<Return>", lambda _event: self.add_to_whitelist())
        self.whitelist_add = ttk.Button(add_row, text="Add", width=7, command=self.add_to_whitelist)
        self.whitelist_add.pack(side="left", padx=(5, 0))
        self.whitelist_remove = ttk.Button(box, text="Remove selected", command=self.remove_from_whitelist)
        self.whitelist_remove.grid(row=3, column=0, sticky="w", pady=(6, 0))
        ttk.Label(box, textvariable=self.whitelist_note, wraplength=270).grid(row=4, column=0, sticky="w", pady=(5, 0))

    def whitelist_controls(self) -> None:
        enabled = bool(self.snapshot and self.snapshot.whitelist_enabled is not None and not self.writing)
        for widget in (self.whitelist_check, self.whitelist_entry, self.whitelist_add):
            widget.configure(state="normal" if enabled else "disabled")
        self.whitelist_remove.configure(state="normal" if enabled and self.whitelist_table.selection() else "disabled")

    def show_whitelist(self, snapshot: ServerSettings | None) -> None:
        if snapshot is None:
            self.whitelist_note.set("")
            self.whitelist_controls()
            return
        enabled = snapshot.whitelist_enabled
        self.whitelist_enabled.set(bool(enabled))
        rows = snapshot.whitelisted
        if rows != self.whitelist_rows:
            current = {entry.uuid: entry for entry in rows}
            removed = set(self.whitelist_table.get_children()) - current.keys()
            if removed:
                self.whitelist_table.delete(*removed)
            for uuid, entry in current.items():
                values = (entry.name or uuid,)
                if self.whitelist_table.exists(uuid):
                    self.whitelist_table.item(uuid, values=values)
                else:
                    self.whitelist_table.insert("", "end", iid=uuid, values=values)
            self.whitelist_table.set_children("", *current)
            self.whitelist_rows = rows
        self.whitelist_note.set(f"{len(rows):,} allowed players" if enabled is not None
                                else "Install Bridge 1.4.0 or later to use Whitelist.")
        self.whitelist_controls()

    def add_to_whitelist(self) -> None:
        name = self.whitelist_name.get().strip()
        if not JAVA_USERNAME.fullmatch(name):
            self.status.set("Enter a Java username with 1–16 letters, numbers, or underscores.")
            return
        self.change("whitelist-add", name)

    def remove_from_whitelist(self) -> None:
        selected = self.whitelist_table.selection()
        if selected:
            self.change("whitelist-remove", selected[0])

    def resume(self, _event: tk.Event) -> None:
        if self.timer is not None:
            self.window.after_cancel(self.timer)
        self.poll()

    def world_choice(self, parent, row, label, variable, values, on_change) -> ttk.Combobox:
        ttk.Label(parent, text=label).grid(row=row, column=0, sticky="w", padx=(0, 6), pady=3)
        box = ttk.Combobox(parent, textvariable=variable, values=values, state="readonly")
        box.grid(row=row, column=1, sticky="ew", pady=3)
        box.bind("<<ComboboxSelected>>", lambda _event: on_change())
        return box

    def selected_world(self) -> WorldSettings | None:
        if self.snapshot is None:
            return None
        return next((world for world in self.snapshot.worlds if world.name == self.world.get()), None)

    def render(self) -> None:
        snapshot = self.snapshot
        if snapshot is not None:
            self.current_rate.set(f"{snapshot.tick_rate:g} ticks/sec · {'Frozen' if snapshot.frozen else 'Running'}")
            self.freeze_button.configure(text="Resume ticks" if snapshot.frozen else "Freeze ticks")
            names = tuple(world.name for world in snapshot.worlds)
            self.world_box.configure(values=names)
            if names and self.world.get() not in names:
                self.world.set(names[0])
            self.default_mode.set(snapshot.default_game_mode.title())
        selected = self.selected_world()
        if selected is not None:
            self.pvp.set(selected.pvp)
            self.keep_inventory.set(selected.keep_inventory)
            self.weather.set(selected.weather.title())
            self.difficulty.set(selected.difficulty.title())
            self.current_time.configure(text=f"{selected.time} ticks")
        self.spawn_point.set(f"Spawn · {point_label(selected.spawn)}" if selected and selected.spawn else "")
        enabled = snapshot is not None and not self.writing
        for widget in (self.rate_entry, self.apply_rate_button, self.freeze_button):
            widget.configure(state="normal" if enabled else "disabled")
        for widget in (self.world_box, self.weather_box, self.difficulty_box, self.time_box):
            widget.configure(state="readonly" if enabled and selected is not None else "disabled")
        for widget in (self.pvp_check, self.keep_check):
            widget.configure(state="normal" if enabled and selected is not None else "disabled")
        self.default_mode_box.configure(state="readonly" if enabled and snapshot.default_game_mode else "disabled")
        for widget, available in ((self.spawn_button, selected and selected.spawn),
                                  (self.warps_button, self.has_essentials),
                                  (self.entities_button, self.has_entities and selected)):
            widget.configure(state="normal" if enabled and available else "disabled")
        self.show_whitelist(snapshot)

    def poll(self) -> None:
        self.timer = None
        if not self.window.winfo_viewable():
            return
        if not self.writing and not self.reading:
            self.reading = True
            generation = self.change_count
            task = self.io.submit(get_server_settings, self.connection)
            when_finished(self.window, task, lambda done: self.finish_poll(generation, done))
        self.timer = self.window.after(2200, self.poll)

    def finish_poll(self, generation: int, task: Future[ServerSettings]) -> None:
        self.reading = False
        if generation != self.change_count or self.writing:
            return
        try:
            first = self.snapshot is None
            self.snapshot = task.result()
            if first:
                self.rate.set(f"{self.snapshot.tick_rate:g}")
                self.status.set("Live server settings")
        except (BridgeError, SSHError) as error:
            self.status.set(str(error))
        self.render()

    def toggle_ticks(self) -> None:
        if self.snapshot is not None:
            self.change("freeze-ticks", not self.snapshot.frozen)

    def apply_rate(self) -> None:
        try:
            rate = float(self.rate.get().strip())
        except ValueError:
            rate = 0.0
        if not 1 <= rate <= 10_000:
            self.status.set("Enter a tick rate from 1 to 10,000.")
            return
        self.change("tick-rate", rate)

    def change_time(self) -> None:
        if self.time.get() in TIMES:
            self.change("time", TIMES[self.time.get()], True)

    def change_default_mode(self) -> None:
        if self.default_mode.get() in GAME_MODES:
            self.change("default-game-mode", self.default_mode.get().upper())

    def edit_spawn(self) -> None:
        world = self.selected_world()
        if world and world.spawn and not self.writing:
            point_dialog(self.window, "Save Spawn", world.name, (OperatorWorld(world.uuid, world.name),),
                         lambda coordinates: self.apply({"setting": "world-spawn", **coordinates}), world.spawn)

    def open_locations(self) -> None:
        if not self.snapshot or not self.has_essentials:
            return
        if self.locations_window and self.locations_window.window.winfo_exists():
            self.locations_window.window.lift()
            return
        worlds = tuple(OperatorWorld(world.uuid, world.name) for world in self.snapshot.worlds)
        selected = self.selected_world()
        self.locations_window = EssentialsLocationsWindow(self.window, self.io, self.connection, worlds,
                                                          selected.spawn if selected else None)

    def open_entities(self) -> None:
        world = self.selected_world()
        if world is None or not self.has_entities:
            return
        if self.entities_window and self.entities_window.window.winfo_exists():
            if self.entities_window.world.uuid == world.uuid:
                self.entities_window.window.lift()
                return
            self.entities_window.window.destroy()
        self.entities_window = EntityWindow(self.window, self.io, self.connection, OperatorWorld(world.uuid, world.name))

    def change(self, setting: str, value: str | float | bool, per_world: bool = False) -> None:
        if self.writing or self.snapshot is None:
            return
        if setting.startswith("whitelist-") and self.snapshot.whitelist_enabled is None:
            return
        payload = {"setting": setting, "value": value}
        if per_world:
            world = self.selected_world()
            if world is None:
                return
            payload["world"] = world.uuid
        self.apply(payload)

    def apply(self, payload: dict) -> bool:
        if self.writing or self.snapshot is None:
            return False
        self.writing = True
        self.change_count += 1
        self.status.set("Applying setting…")
        self.render()
        task = self.io.submit(get_server_settings, self.connection, payload)
        when_finished(self.window, task, lambda done: self.finish_change(payload["setting"], done))
        return True

    def finish_change(self, setting: str, task: Future[ServerSettings]) -> None:
        self.writing = False
        try:
            self.snapshot = task.result()
            if setting == "whitelist-add":
                self.whitelist_name.set("")
                self.status.set("Player added to the whitelist.")
            elif setting == "whitelist-remove":
                self.status.set("Player removed from the whitelist.")
            elif setting == "whitelist-enabled":
                self.status.set("Whitelist enabled." if self.snapshot.whitelist_enabled else "Whitelist disabled.")
            else:
                self.status.set("Server setting updated.")
        except (BridgeError, SSHError) as error:
            self.status.set(str(error))
        self.render()

    def close(self) -> None:
        if self.timer is not None:
            self.window.after_cancel(self.timer)
        self.window.destroy()


class AttributeWindow:
    def __init__(self, parent: tk.Misc, io: ThreadPoolExecutor, connection: BridgeConnection,
                 player: OperatorPlayer | None) -> None:
        self.io, self.connection, self.player = io, connection, player
        self.rows: dict[str, PlayerAttribute] = {}
        self.busy = False
        self.window = tk.Toplevel(parent)
        self.window.title(f"Attributes — {player.name if player else 'All online players'}")
        self.window.transient(parent)
        self.window.minsize(555, 338)
        self.status = tk.StringVar(self.window, value="Reading attributes…")
        self.value = tk.StringVar(self.window)
        panel = ttk.Frame(self.window, padding=10)
        panel.pack(fill="both", expand=True)
        panel.columnconfigure(0, weight=1)
        panel.rowconfigure(0, weight=1)
        if player is None:
            ttk.Label(panel, text="Values shown are for a sample player. Apply and Reset affect all online players.").grid(
                row=0, column=0, columnspan=2, sticky="w", pady=(0, 6))
            panel.rowconfigure(0, weight=0)
            panel.rowconfigure(1, weight=1)
        table_row = int(player is None)
        self.table = ttk.Treeview(panel, columns=("key", "base", "effective", "default"),
                                  show="headings", selectmode="browse", height=10)
        for column, label, width in (("key", "Attribute", 235), ("base", "Base", 82),
                                      ("effective", "Effective", 92), ("default", "Default", 82)):
            self.table.heading(column, text=label)
            self.table.column(column, width=width, minwidth=50, anchor="w" if column == "key" else "e")
        self.table.grid(row=table_row, column=0, sticky="nsew")
        bar = ttk.Scrollbar(panel, command=self.table.yview)
        bar.grid(row=table_row, column=1, sticky="ns")
        self.table.configure(yscrollcommand=bar.set)
        self.table.bind("<<TreeviewSelect>>", self.select)
        tools = ttk.Frame(panel)
        tools.grid(row=table_row + 1, column=0, columnspan=2, sticky="ew", pady=(7, 0))
        ttk.Label(tools, text="Base value").pack(side="left", padx=(0, 6))
        self.entry = ttk.Entry(tools, textvariable=self.value, width=12)
        self.entry.pack(side="left")
        self.entry.bind("<Return>", lambda _event: self.apply())
        self.apply_button = ttk.Button(tools, text="Apply", command=self.apply)
        self.apply_button.pack(side="left", padx=5)
        self.reset_button = ttk.Button(tools, text="Reset", command=lambda: self.apply(reset=True))
        self.reset_button.pack(side="left")
        self.refresh_button = ttk.Button(tools, text="Refresh", command=self.refresh)
        self.refresh_button.pack(side="left", padx=5)
        ttk.Button(tools, text="Close", command=self.close).pack(side="right")
        ttk.Label(panel, textvariable=self.status, wraplength=522).grid(
            row=table_row + 2, column=0, sticky="ew", pady=(6, 0))
        self.refresh()

    def selected(self) -> PlayerAttribute | None:
        selected = self.table.selection()
        return self.rows.get(selected[0]) if selected else None

    def controls(self) -> None:
        editable = not self.busy and self.selected() is not None
        for widget in (self.entry, self.apply_button, self.reset_button):
            widget.configure(state="normal" if editable else "disabled")
        self.refresh_button.configure(state="disabled" if self.busy else "normal")

    def select(self, _event=None) -> None:
        row = self.selected()
        self.value.set(f"{row.base:.12g}" if row is not None else "")
        self.controls()

    def refresh(self) -> None:
        if not self.busy:
            self.busy = True
            self.controls()
            task = self.io.submit(self.read_attributes)
            when_finished(self.window, task, self.finished)

    def read_attributes(self) -> tuple[PlayerAttribute, ...]:
        if self.player is not None:
            return get_attributes(self.connection, self.player.uuid)
        players = fetch_roster(self.connection).players
        return get_attributes(self.connection, players[0].uuid) if players else ()

    def apply(self, reset: bool = False) -> None:
        row = self.selected()
        if row is None or self.busy:
            return
        try:
            value = row.default if reset else float(self.value.get().strip())
            if not isfinite(value):
                raise ValueError
        except ValueError:
            self.status.set("Enter a finite number for the base value.")
            return
        self.busy = True
        self.status.set(f"Updating {row.key}…")
        self.controls()
        if self.player is None:
            options = {"attribute": row.key, **({"reset": True} if reset else {"value": value})}
            task = self.io.submit(manage_online_players, self.connection, "attribute", options)
            when_finished(self.window, task, self.finish_bulk)
            return

        def update():
            manage_player(self.connection, "attribute", self.player.uuid, {"attribute": row.key, "value": value})
            return get_attributes(self.connection, self.player.uuid)

        when_finished(self.window, self.io.submit(update), self.finished)

    def finish_bulk(self, task: Future[BatchResult]) -> None:
        self.busy = False
        try:
            self.status.set(task.result().summary("Attributes"))
        except (BridgeError, SSHError) as error:
            self.status.set(str(error))
        self.controls()

    def finished(self, task: Future[tuple[PlayerAttribute, ...]]) -> None:
        self.busy = False
        try:
            rows = task.result()
            selection = self.table.selection()
            self.table.delete(*self.table.get_children())
            self.rows = {row.key: row for row in rows}
            for row in rows:
                self.table.insert("", "end", iid=row.key, values=(row.key, f"{row.base:.12g}",
                                  f"{row.effective:.12g}", f"{row.default:.12g}"))
            if selection and selection[0] in self.rows:
                self.table.selection_set(selection[0])
                self.table.see(selection[0])
            self.status.set(f"{len(rows):,} attributes available")
            self.select()
        except (BridgeError, SSHError) as error:
            self.status.set(str(error))
            self.controls()

    def close(self) -> None:
        self.window.destroy()
