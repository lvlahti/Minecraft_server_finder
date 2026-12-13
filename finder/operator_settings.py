"""Server controls and the live player's numeric attributes."""

from concurrent.futures import Future, ThreadPoolExecutor
from math import isfinite
from pathlib import Path
import re
import tkinter as tk
from tkinter import messagebox, ttk

from PIL import Image, ImageTk

from .confirmation import confirm_reset
from .item_icons import ItemIcons
from .minecraft import default_game_directory
from .minecraft_window import when_finished
from .operator_actions import GAME_MODES, clock_time_dialog, point_dialog
from .operator_bridge import (
    BatchResult, BridgeConnection, BridgeError, OfflinePlayer, OperatorPlayer, OperatorWorld,
    PlayerAttribute, ServerSettings, WorldSettings, fetch_roster, get_attributes, get_server_settings,
    manage_online_players, manage_player,
)
from .operator_ssh import SSHError
from .operator_world import point_label
from .theme import ROW_ALT, refresh_mc_button

TIMES = {"Day": 1000, "Noon": 6000, "Night": 13000, "Midnight": 18000}
JAVA_USERNAME = re.compile(r"[A-Za-z0-9_]{1,16}")


class ServerSettingsPanel:
    def __init__(self, parent: tk.Misc, io: ThreadPoolExecutor, connection: BridgeConnection) -> None:
        self.io, self.connection = io, connection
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
        self.custom_time = ttk.Button(world, text="Custom…", command=self.edit_time)
        self.custom_time.grid(row=4, column=2, padx=(6, 0), sticky="w")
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
        self.build_whitelist(columns)
        startup = ttk.Labelframe(columns, text="Server Startup Settings", padding=8)
        startup.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(8, 0))
        self.cracked = tk.BooleanVar(self.window)
        self.cracked_check = ttk.Checkbutton(startup, text="Allow cracked players", variable=self.cracked,
                                             command=self.change_cracked)
        self.cracked_check.grid(row=0, column=0, columnspan=3, sticky="w")
        self.startup_inputs = {}
        for row, (setting, label, field, minimum, maximum) in enumerate((
            ("view-distance", "View Distance (chunks)", "configured_view_distance", 3, 32),
            ("max-players", "Max Players", "configured_max_players", 1, 2_147_483_647),
        ), start=1):
            ttk.Label(startup, text=label).grid(row=row, column=0, sticky="w", padx=(0, 8), pady=(4, 0))
            value = tk.StringVar(self.window)
            entry = ttk.Entry(startup, textvariable=value, width=12)
            entry.grid(row=row, column=1, sticky="w", pady=(4, 0))
            apply = ttk.Button(startup, text="Save", command=lambda key=setting: self.save_startup_number(key))
            apply.grid(row=row, column=2, padx=(5, 0), pady=(4, 0))
            self.startup_inputs[setting] = (field, value, entry, apply, minimum, maximum)
        self.startup_note = tk.StringVar(self.window)
        ttk.Label(startup, textvariable=self.startup_note, wraplength=350).grid(
            row=0, column=3, rowspan=3, sticky="w", padx=(16, 0))
        self.startup_more = ttk.Button(startup, text="Server Properties…", command=self.edit_startup_properties)
        self.startup_more.grid(row=3, column=0, columnspan=3, sticky="w", pady=(6, 0))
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
            refresh_mc_button(self.freeze_button)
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
        self.spawn_point.set(f"Spawn · {point_label(selected.spawn)}" if selected and selected.spawn else "")
        enabled = snapshot is not None and not self.writing
        for widget in (self.rate_entry, self.apply_rate_button, self.freeze_button):
            widget.configure(state="normal" if enabled else "disabled")
        for widget in (self.world_box, self.weather_box, self.difficulty_box, self.time_box):
            widget.configure(state="readonly" if enabled and selected is not None else "disabled")
        for widget in (self.pvp_check, self.keep_check):
            widget.configure(state="normal" if enabled and selected is not None else "disabled")
        self.custom_time.configure(state="normal" if enabled and selected is not None else "disabled")
        self.default_mode_box.configure(state="readonly" if enabled and snapshot.default_game_mode else "disabled")
        self.spawn_button.configure(state="normal" if enabled and selected and selected.spawn else "disabled")
        self.show_whitelist(snapshot)
        self.show_startup(snapshot)

    def show_startup(self, snapshot: ServerSettings | None) -> None:
        available = snapshot is not None and snapshot.configured_view_distance is not None
        enabled = snapshot is not None and not self.writing
        for field, value, entry, button, _, _ in self.startup_inputs.values():
            configured = getattr(snapshot, field, None)
            if configured is not None and not value.get():
                value.set(str(configured))
            for widget in (entry, button):
                widget.configure(state="normal" if enabled and configured is not None else "disabled")
        cracked = snapshot.allow_cracked if snapshot else None
        self.cracked.set(bool(cracked))
        self.cracked_check.configure(state="normal" if enabled and cracked is not None else "disabled")
        self.startup_more.configure(state="normal" if enabled and snapshot.startup_properties else "disabled")
        if available:
            live = f"Running now: {snapshot.live_view_distance} chunks · {snapshot.live_max_players} players"
            if snapshot.live_allow_cracked is not None:
                live += " · Offline mode" if snapshot.live_allow_cracked else " · Online mode"
            self.startup_note.set(f"{live}\nSaved settings take effect after a server restart.")
        else:
            self.startup_note.set("Startup settings unavailable. Check Bridge version and server.properties access.")

    def save_startup_number(self, setting: str) -> None:
        _, value, _, _, minimum, maximum = self.startup_inputs[setting]
        try:
            number = int(value.get())
        except ValueError:
            number = minimum - 1
        if not minimum <= number <= maximum:
            self.status.set(f"Enter a whole number from {minimum:,} to {maximum:,}.")
            return
        self.change(setting, number)

    def edit_startup_properties(self, initial_key=None) -> None:
        if not self.snapshot or not self.snapshot.startup_properties or self.writing:
            return
        options = {row["key"]: row for row in self.snapshot.startup_properties}
        dialog = tk.Toplevel(self.window)
        dialog.title("Server Properties")
        dialog.transient(self.window.winfo_toplevel())
        panel = ttk.Frame(dialog, padding=10)
        panel.pack(fill="both", expand=True)
        tree = ttk.Treeview(panel, columns=("value",), show=("tree", "headings"), selectmode="browse", height=11)
        tree.heading("#0", text="Setting")
        tree.heading("value", text="Saved Value")
        tree.column("#0", width=260)
        tree.column("value", width=110)
        scrollbar = ttk.Scrollbar(panel, command=tree.yview)
        scrollbar.grid(row=0, column=1, sticky="ns")
        tree.configure(yscrollcommand=scrollbar.set)
        tree.grid(row=0, column=0, sticky="nsew")
        panel.rowconfigure(0, weight=1)
        panel.columnconfigure(0, weight=1)
        for key, row in options.items():
            tree.insert("", "end", iid=key, text=key.replace("-", " ").title(), values=(row["value"],))
        value = tk.StringVar(dialog)
        status = tk.StringVar(dialog, value="Saved changes take effect after a server restart.")
        entry = ttk.Combobox(panel, textvariable=value)
        entry.grid(row=1, column=0, sticky="ew", pady=(6, 0))
        ttk.Label(panel, textvariable=status, wraplength=385).grid(row=3, column=0, sticky="w", pady=(6, 0))

        def select(_event=None):
            if not tree.selection():
                return
            row = options[tree.selection()[0]]
            kind = row["choices"]
            choices = tuple(kind.split(",")) if kind and not kind.startswith("@") else ()
            entry.configure(values=choices, state="readonly" if choices else "normal")
            value.set(row["value"])
            if kind == "@url":
                status.set("Use an HTTP or HTTPS URL. Leave blank to clear. Restart required.")
            elif kind == "@sha1":
                status.set("Use a 40-character SHA-1 hash. Leave blank to clear. Restart required.")
            else:
                status.set("Restart required." if choices else f"Allowed range: {row['min']:,}–{row['max']:,}. Restart required.")

        def save():
            if not tree.selection():
                return
            key = tree.selection()[0]
            row = options[key]
            selected = value.get().strip()
            if not row["choices"]:
                try:
                    if not row["min"] <= int(selected) <= row["max"]:
                        raise ValueError
                except ValueError:
                    status.set(f"Enter a whole number from {row['min']:,} to {row['max']:,}.")
                    return
            if self.apply({"setting": "startup-property", "key": key, "value": selected}):
                dialog.destroy()

        tree.bind("<<TreeviewSelect>>", select)
        if initial_key in options:
            tree.selection_set(initial_key)
            tree.see(initial_key)
        else:
            tree.selection_set(next(iter(options)))
        select()
        ttk.Button(panel, text="Save", command=save).grid(row=2, column=0, sticky="e", pady=(6, 0))

    def change_cracked(self) -> None:
        enabled = self.cracked.get()
        if enabled and not messagebox.askyesno(
            "Allow cracked players",
            "Disable Mojang account checks after restart? Player UUIDs and access permissions may change.",
            parent=self.window,
        ):
            self.show_startup(self.snapshot)
            return
        self.change("allow-cracked", enabled)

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

    def edit_time(self) -> None:
        world = self.selected_world()
        if world and not self.writing:
            clock_time_dialog(self.window, world.name, world.time,
                              lambda ticks: self.apply({"setting": "time", "world": world.uuid, "value": ticks}))

    def change_default_mode(self) -> None:
        if self.default_mode.get() in GAME_MODES:
            self.change("default-game-mode", self.default_mode.get().upper())

    def edit_spawn(self) -> None:
        world = self.selected_world()
        if world and world.spawn and not self.writing:
            point_dialog(self.window, "Save Spawn", world.name, (OperatorWorld(world.uuid, world.name),),
                         lambda coordinates: self.apply({"setting": "world-spawn", **coordinates}), world.spawn)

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
            elif setting in self.startup_inputs or setting in ("allow-cracked", "startup-property"):
                if setting in self.startup_inputs:
                    field, value, *_ = self.startup_inputs[setting]
                    value.set(str(getattr(self.snapshot, field)))
                self.status.set("Saved. Restart the server to apply this setting.")
            else:
                self.status.set("Applied live.")
        except (BridgeError, SSHError) as error:
            self.status.set(str(error))
        self.render()

    def close(self) -> None:
        if self.timer is not None:
            self.window.after_cancel(self.timer)
        self.window.destroy()


ATTRIBUTE_ICONS: dict[str, str] = {
    "max_health": "minecraft:golden_apple",
    "max_absorption": "minecraft:enchanted_golden_apple",
    "follow_range": "minecraft:spyglass",
    "knockback_resistance": "minecraft:shield",
    "explosion_knockback_resistance": "minecraft:obsidian",
    "movement_speed": "minecraft:sugar",
    "flying_speed": "minecraft:elytra",
    "sneaking_speed": "minecraft:leather_boots",
    "movement_efficiency": "minecraft:soul_sand",
    "water_movement_efficiency": "minecraft:heart_of_the_sea",
    "attack_damage": "minecraft:diamond_sword",
    "attack_knockback": "minecraft:stick",
    "attack_speed": "minecraft:golden_sword",
    "sweeping_damage_ratio": "minecraft:netherite_sword",
    "armor": "minecraft:iron_chestplate",
    "armor_toughness": "minecraft:netherite_chestplate",
    "luck": "minecraft:emerald",
    "jump_strength": "minecraft:rabbit_foot",
    "gravity": "minecraft:anvil",
    "safe_fall_distance": "minecraft:feather",
    "fall_damage_multiplier": "minecraft:hay_block",
    "step_height": "minecraft:oak_stairs",
    "scale": "minecraft:slime_ball",
    "block_interaction_range": "minecraft:spyglass",
    "entity_interaction_range": "minecraft:fishing_rod",
    "block_break_speed": "minecraft:iron_pickaxe",
    "mining_efficiency": "minecraft:diamond_pickaxe",
    "submerged_mining_speed": "minecraft:prismarine_shard",
    "oxygen_bonus": "minecraft:turtle_helmet",
    "burning_time": "minecraft:blaze_powder",
    "camera_distance": "minecraft:ender_eye",
    "spawn_reinforcements": "minecraft:zombie_head",
    "tempt_range": "minecraft:wheat",
    "waypoint_transmit_range": "minecraft:compass",
    "waypoint_receive_range": "minecraft:compass",
}


def attribute_icon_item(key: str) -> str:
    """Map an attribute key like minecraft:generic.max_health to a fitting Minecraft item ID."""
    short = key.split(":", 1)[-1].lower()
    for prefix in ("generic.", "player.", "zombie.", "horse."):
        short = short.removeprefix(prefix)
    if short in ATTRIBUTE_ICONS:
        return ATTRIBUTE_ICONS[short]
    for pattern, item_id in ATTRIBUTE_ICONS.items():
        if pattern in short:
            return item_id
    return "minecraft:nether_star"


class AttributeWindow:
    def __init__(self, parent: tk.Misc, io: ThreadPoolExecutor, connection: BridgeConnection,
                 player: OperatorPlayer | None, *, game_directory: Path | None = None,
                 version: str = "", exports: Path | None = None,
                 targets: tuple[OperatorPlayer, ...] | None = None) -> None:
        self.io, self.connection, self.player = io, connection, player
        self.targets = targets
        self.artwork = ItemIcons(game_directory or default_game_directory(), version, exports)
        self.attr_photos: dict[str, ImageTk.PhotoImage] = {}
        self.rows: dict[str, PlayerAttribute] = {}
        self.busy = False
        self.window = tk.Toplevel(parent)
        target_name = (
            player.name if player is not None
            else (f"{len(targets)} selected players" if targets else "All online players")
        )
        self.window.title(f"Attributes — {target_name}")
        self.window.transient(parent)
        self.window.minsize(680, 360)
        self.status = tk.StringVar(self.window, value="Reading attributes…")
        self.value = tk.StringVar(self.window)
        panel = ttk.Frame(self.window, padding=10)
        panel.pack(fill="both", expand=True)
        panel.columnconfigure(0, weight=1)
        panel.rowconfigure(0, weight=1)
        if player is None:
            scope = f"{len(targets)} selected players" if targets else "all online players"
            ttk.Label(panel, text=f"Values shown are for a sample player. Apply and Reset affect {scope}.").grid(
                row=0, column=0, columnspan=2, sticky="w", pady=(0, 6))
            panel.rowconfigure(0, weight=0)
            panel.rowconfigure(1, weight=1)
        table_row = int(player is None)
        style = ttk.Style(self.window)
        style.configure("Attribute.Treeview", rowheight=26)
        self.table = ttk.Treeview(panel, style="Attribute.Treeview", columns=("base", "effective", "default"),
                                  show=("tree", "headings"), selectmode="browse", height=10)
        self.table.heading("#0", text="Attribute")
        self.table.column("#0", width=275, minwidth=180, anchor="w", stretch=True)
        for column, label, width in (("base", "Base", 86), ("effective", "Effective", 94), ("default", "Default", 86)):
            self.table.heading(column, text=label)
            self.table.column(column, width=width, minwidth=55, anchor="e")
        self.table.tag_configure("alternate", background=ROW_ALT)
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
        self.reset_all_button = ttk.Button(tools, text="Reset All", command=self.reset_all)
        self.reset_all_button.pack(side="left", padx=(5, 0))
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
        self.reset_all_button.configure(state="normal" if (not self.busy and bool(self.rows)) else "disabled")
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
        if self.targets:
            return get_attributes(self.connection, self.targets[0].uuid)
        players = fetch_roster(self.connection).players
        return get_attributes(self.connection, players[0].uuid) if players else ()

    def _scope_label(self) -> str:
        return f"{len(self.targets)} selected players" if self.targets else "all online players"

    def apply(self, reset: bool = False) -> None:
        row = self.selected()
        if row is None or self.busy:
            return
        if reset and self.player is None and not confirm_reset(
                self.window, f"Reset {row.key} for {self._scope_label()}?"):
            return
        try:
            value = row.default if reset else float(self.value.get().strip())
            if not isfinite(value):
                raise ValueError
        except ValueError:
            self.status.set("Enter a finite number for the base value.")
            return
        self.busy = True
        self.value.set(f"{value:.12g}")
        self.status.set(f"Resetting {row.key}…" if reset else f"Updating {row.key}…")
        self.controls()
        options = {"attribute": row.key, "reset": True, "value": row.default} if reset else {
            "attribute": row.key, "value": value
        }
        if self.player is None:
            target_ids = tuple(p.uuid for p in self.targets) if self.targets else None

            def bulk_update():
                result = manage_online_players(self.connection, "attribute", options, target_ids)
                try:
                    fresh = self.read_attributes()
                except (BridgeError, SSHError):
                    fresh = None
                return result, fresh

            when_finished(self.window, self.io.submit(bulk_update), self.finish_bulk)
            return

        def update():
            manage_player(self.connection, "attribute", self.player.uuid, options)
            return get_attributes(self.connection, self.player.uuid)

        when_finished(self.window, self.io.submit(update),
                      lambda done: self.finished(done, f"Reset {row.key} to default." if reset else f"Updated {row.key}."))

    def reset_all(self) -> None:
        if self.busy or not self.rows:
            return
        if self.player is None:
            if not confirm_reset(self.window, f"Reset ALL attributes to defaults for {self._scope_label()}?"):
                return
        elif not messagebox.askyesno(
            "Reset All Attributes",
            f"Reset all attributes to their default values for {self.player.name}?",
            parent=self.window,
            icon="warning",
        ):
            return
        snapshot = tuple(self.rows.values())
        self.busy = True
        self.status.set("Resetting all attributes…")
        self.controls()
        if self.player is None:
            target_ids = tuple(p.uuid for p in self.targets) if self.targets else None

            def bulk_reset_all():
                try:
                    result = manage_online_players(self.connection, "attribute-reset-all", {}, target_ids)
                    unsupported = bool(result.issue and "rejected the request" in result.issue)
                except BridgeError as error:
                    if error.status != 400:
                        raise
                    unsupported = True
                if unsupported:
                    last = BatchResult(0, 0)
                    for row in snapshot:
                        last = manage_online_players(
                            self.connection,
                            "attribute",
                            {"attribute": row.key, "reset": True, "value": row.default},
                            target_ids,
                        )
                    result = last
                try:
                    fresh = self.read_attributes()
                except (BridgeError, SSHError):
                    fresh = None
                return result, fresh

            when_finished(self.window, self.io.submit(bulk_reset_all), self.finish_bulk)
            return

        def single_reset_all():
            try:
                manage_player(self.connection, "attribute-reset-all", self.player.uuid, {})
            except BridgeError as error:
                if error.status != 400:
                    raise
                changed = [r for r in snapshot if abs(r.base - r.default) > 1e-9] or list(snapshot)
                for row in changed:
                    manage_player(
                        self.connection,
                        "attribute",
                        self.player.uuid,
                        {"attribute": row.key, "reset": True, "value": row.default},
                    )
            return get_attributes(self.connection, self.player.uuid)

        when_finished(self.window, self.io.submit(single_reset_all),
                      lambda done: self.finished(done, "All attributes reset to defaults."))

    def _populate_rows(self, rows: tuple[PlayerAttribute, ...]) -> None:
        selection = self.table.selection()
        self.table.delete(*self.table.get_children())
        self.rows = {row.key: row for row in rows}
        for idx, row in enumerate(rows):
            self.table.insert("", "end", iid=row.key, text=row.key,
                              values=(f"{row.base:.12g}", f"{row.effective:.12g}", f"{row.default:.12g}"),
                              tags=("alternate",) if idx % 2 else ())
        if selection and selection[0] in self.rows:
            self.table.selection_set(selection[0])
            self.table.see(selection[0])
        self.select()
        self._load_icons(rows)

    def finish_bulk(self, task: Future) -> None:
        self.busy = False
        try:
            outcome = task.result()
            if isinstance(outcome, tuple):
                result, fresh = outcome
                if fresh is not None:
                    self._populate_rows(fresh)
            else:
                result = outcome
            self.status.set(result.summary("Attributes"))
        except (BridgeError, SSHError) as error:
            self.status.set(str(error))
        self.controls()

    def finished(self, task: Future[tuple[PlayerAttribute, ...]], message: str = "") -> None:
        self.busy = False
        try:
            rows = task.result()
            self._populate_rows(rows)
            self.status.set(message or f"{len(rows):,} attributes available")
        except (BridgeError, SSHError) as error:
            self.status.set(str(error))
            self.controls()

    def _load_icons(self, rows: tuple[PlayerAttribute, ...]) -> None:
        item_ids = tuple(dict.fromkeys(attribute_icon_item(row.key) for row in rows))
        if item_ids:
            task = self.io.submit(self.artwork.load, item_ids)
            when_finished(self.window, task, lambda done: self._apply_icons(rows, done))

    def _apply_icons(self, rows: tuple[PlayerAttribute, ...], task: Future[dict[str, Image.Image | None]]) -> None:
        if not self.window.winfo_exists():
            return
        try:
            images = task.result()
        except Exception:
            return
        for row in rows:
            if not self.table.exists(row.key):
                continue
            item_id = attribute_icon_item(row.key)
            pil_img = images.get(item_id)
            if pil_img is None:
                continue
            if item_id not in self.attr_photos:
                self.attr_photos[item_id] = ImageTk.PhotoImage(
                    pil_img.resize((20, 20), Image.Resampling.NEAREST), master=self.window
                )
            self.table.item(row.key, image=self.attr_photos[item_id])

    def close(self) -> None:
        self.window.destroy()
