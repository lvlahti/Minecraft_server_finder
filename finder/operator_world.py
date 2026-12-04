"""Desktop dialogs for homes, EssentialsX locations, and a world's entity controls."""

from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
import tkinter as tk
from tkinter import ttk

from .minecraft_window import when_finished
from .operator_actions import point_dialog
from .operator_bridge import BridgeConnection, BridgeError, OfflinePlayer, OperatorPlayer, OperatorWorld, WorldPoint
from .operator_ssh import SSHError
from .operator_tools import (
    EntityList, EntityRule, EssentialsLocations, NamedLocation, essentials_locations, player_homes, world_entities,
)


def point_label(point: WorldPoint | None) -> str:
    return f"{point.world_name} · {point.x:g}, {point.y:g}, {point.z:g}" if point else "Unavailable"


def add_scrollbars(parent: tk.Misc, table: ttk.Treeview, row: int, column: int = 0, *, horizontal: bool = False) -> None:
    vertical = ttk.Scrollbar(parent, command=table.yview)
    vertical.grid(row=row, column=column + 1, sticky="ns")
    table.configure(yscrollcommand=vertical.set)
    if horizontal:
        bar = ttk.Scrollbar(parent, orient="horizontal", command=table.xview)
        bar.grid(row=row + 1, column=column, sticky="ew")
        table.configure(xscrollcommand=bar.set)


class LocationsTable:
    def __init__(self, parent: ttk.Frame) -> None:
        parent.columnconfigure(0, weight=1)
        parent.rowconfigure(0, weight=1)
        self.table = ttk.Treeview(parent, columns=("name", "world", "x", "y", "z"), show="headings",
                                  selectmode="browse", height=8)
        for key, label, width in (("name", "Name", 125), ("world", "World", 130),
                                  ("x", "X", 70), ("y", "Y", 60), ("z", "Z", 70)):
            self.table.heading(key, text=label)
            self.table.column(key, width=width, minwidth=45, anchor="e" if key in ("x", "y", "z") else "w")
        self.table.grid(row=0, column=0, sticky="nsew")
        add_scrollbars(parent, self.table, 0)
        self.rows: dict[str, NamedLocation] = {}

    def show(self, locations: tuple[NamedLocation, ...]) -> None:
        self.table.delete(*self.table.get_children())
        self.rows = {str(index): row for index, row in enumerate(locations)}
        for key, row in self.rows.items():
            point = row.point
            coordinates = (point.world_name, f"{point.x:g}", f"{point.y:g}", f"{point.z:g}") if point else ("Unavailable",)
            self.table.insert("", "end", iid=key, values=(row.name, *coordinates))

    def selected(self) -> NamedLocation | None:
        selected = self.table.selection()
        return self.rows.get(selected[0]) if selected else None


class ServerPopup:
    """Use the operator thread pool and ignore results after closing the popup."""

    def __init__(self, parent: tk.Misc, title: str, io: ThreadPoolExecutor, connection: BridgeConnection) -> None:
        self.io, self.connection = io, connection
        self.window = tk.Toplevel(parent)
        self.window.title(title)
        self.window.transient(parent.winfo_toplevel())
        self.window.minsize(450, 265)
        self.panel = ttk.Frame(self.window, padding=9)
        self.panel.pack(fill="both", expand=True)
        self.status = tk.StringVar(self.window)
        self.busy = False
        self.window.bind("<Escape>", lambda _event: self.window.destroy())

    def footer(self) -> None:
        bar = ttk.Frame(self.panel)
        bar.pack(side="bottom", fill="x", pady=(7, 0))
        ttk.Button(bar, text="Close", command=self.window.destroy).pack(side="right")
        ttk.Label(bar, textvariable=self.status, wraplength=390).pack(side="left", fill="x", expand=True)

    def run(self, label: str, receive: Callable, operation: Callable, *args) -> bool:
        if self.busy:
            return False
        self.busy = True
        self.status.set(label)
        self.controls()
        task = self.io.submit(operation, self.connection, *args)
        when_finished(self.window, task, lambda done: self.finished(done, receive))
        return True

    def finished(self, task: Future, receive: Callable) -> None:
        self.busy = False
        try:
            receive(task.result())
        except (BridgeError, SSHError) as error:
            self.status.set(str(error))
        self.controls()

    def controls(self) -> None:
        raise NotImplementedError


class HomesWindow(ServerPopup):
    def __init__(self, parent: tk.Misc, io: ThreadPoolExecutor, connection: BridgeConnection,
                 player: OperatorPlayer | OfflinePlayer, teleport: Callable[[str], bool] | None) -> None:
        super().__init__(parent, f"Homes — {player.name}", io, connection)
        self.player, self.teleport = player, teleport
        table = ttk.Frame(self.panel)
        table.pack(fill="both", expand=True)
        self.locations = LocationsTable(table)
        self.locations.table.bind("<<TreeviewSelect>>", lambda _event: self.controls())
        actions = ttk.Frame(self.panel)
        actions.pack(fill="x", pady=(7, 0))
        self.refresh_button = ttk.Button(actions, text="Refresh", command=self.refresh)
        self.refresh_button.pack(side="left")
        self.teleport_button = ttk.Button(actions, text="Teleport Player", command=self.teleport_selected)
        if teleport:
            self.teleport_button.pack(side="left", padx=(5, 0))
        self.footer()
        self.refresh()

    def refresh(self) -> None:
        self.run("Reading homes…", self.render, player_homes, self.player)

    def render(self, locations: tuple[NamedLocation, ...]) -> None:
        self.locations.show(locations)
        self.status.set(f"{len(locations):,} saved homes." if locations else "This player has no saved homes.")

    def controls(self) -> None:
        self.refresh_button.configure(state="disabled" if self.busy else "normal")
        selected = self.locations.selected()
        enabled = self.teleport and selected and selected.point and not self.busy
        self.teleport_button.configure(state="normal" if enabled else "disabled")

    def teleport_selected(self) -> None:
        point = self.locations.selected()
        if not self.busy and point and point.point and self.teleport:
            self.status.set("Teleport requested." if self.teleport(point.name) else "Player or connection unavailable.")


class EssentialsLocationsWindow(ServerPopup):
    def __init__(self, parent: tk.Misc, io: ThreadPoolExecutor, connection: BridgeConnection,
                 worlds: tuple[OperatorWorld, ...], start: WorldPoint | None) -> None:
        super().__init__(parent, "EssentialsX — Warps & Jails", io, connection)
        self.worlds, self.start = worlds, start
        self.locations: EssentialsLocations | None = None
        tabs = ttk.Notebook(self.panel)
        tabs.pack(fill="both", expand=True)
        self.tables = {}
        self.create_buttons = []
        self.delete_buttons = {}
        for kind in ("Warp", "Jail"):
            tab = ttk.Frame(tabs, padding=6)
            tabs.add(tab, text=f"{kind}s")
            self.tables[kind] = LocationsTable(tab)
            self.tables[kind].table.bind("<<TreeviewSelect>>", lambda _event: self.controls())
            bar = ttk.Frame(tab)
            bar.grid(row=1, column=0, sticky="w", pady=(6, 0))
            button = ttk.Button(bar, text=f"Create {kind}…", command=lambda selected=kind: self.edit(selected))
            button.pack(side="left")
            self.create_buttons.append(button)
            delete = ttk.Button(bar, text=f"Delete {kind}", command=lambda selected=kind: self.delete(selected))
            delete.pack(side="left", padx=(5, 0))
            self.delete_buttons[kind] = delete
        bar = ttk.Frame(self.panel)
        bar.pack(fill="x", pady=(7, 0))
        self.refresh_button = ttk.Button(bar, text="Refresh", command=self.refresh)
        self.refresh_button.pack(side="left")
        self.spawn_button = ttk.Button(bar, text="Set EssentialsSpawn…", command=lambda: self.edit("Spawn"))
        self.spawn_button.pack(side="left", padx=(6, 0))
        self.spawn = tk.StringVar(self.window)
        ttk.Label(self.panel, textvariable=self.spawn).pack(anchor="w", pady=(4, 0))
        self.footer()
        self.refresh()

    def refresh(self) -> None:
        self.run("Reading EssentialsX locations…", self.render, essentials_locations)

    def render(self, result: EssentialsLocations, message: str = "EssentialsX locations loaded.") -> None:
        self.locations = result
        self.tables["Warp"].show(result.warps)
        self.tables["Jail"].show(result.jails)
        self.spawn.set(f"EssentialsSpawn · {point_label(result.spawn)}" if result.spawn_control else "")
        self.status.set(message)

    def controls(self) -> None:
        ready = not self.busy and self.locations is not None and bool(self.worlds)
        self.refresh_button.configure(state="disabled" if self.busy else "normal")
        self.spawn_button.configure(state="normal" if ready and self.locations.spawn_control else "disabled")
        for button in self.create_buttons:
            button.configure(state="normal" if ready else "disabled")
        for kind, button in self.delete_buttons.items():
            enabled = not self.busy and self.can_delete(kind) and self.tables[kind].selected() is not None
            button.configure(state="normal" if enabled else "disabled")

    def can_delete(self, kind: str) -> bool:
        return bool(self.locations and (self.locations.delete_warps if kind == "Warp" else self.locations.delete_jails))

    def delete(self, kind: str) -> None:
        selected = self.tables[kind].selected()
        if selected and self.can_delete(kind):
            self.run(f"Deleting {selected.name}…",
                     lambda result: self.render(result, f"{kind} {selected.name} deleted."),
                     essentials_locations, {"action": f"{kind.lower()}-delete", "name": selected.name})

    def edit(self, kind: str) -> None:
        if self.busy or self.locations is None:
            return
        initial = (self.locations.spawn or self.start) if kind == "Spawn" else self.start
        point_dialog(self.window, "Save" if kind == "Spawn" else "Create", kind, self.worlds,
                     lambda options: self.run("Saving location…", lambda result: self.render(result, f"{kind} saved."),
                                              essentials_locations, {"action": f"{kind.lower()}-set", **options}),
                     initial, named=kind != "Spawn")


class EntityWindow(ServerPopup):
    def __init__(self, parent: tk.Misc, io: ThreadPoolExecutor, connection: BridgeConnection, world: OperatorWorld) -> None:
        super().__init__(parent, f"Entities — {world.name}", io, connection)
        self.world = world
        self.entries: dict[str, EntityRule] = {}
        ttk.Label(self.panel, text="Clearing a checkbox saves and removes loaded entities of that type.",
                  wraplength=470).pack(anchor="w", pady=(0, 6))
        box = ttk.Frame(self.panel)
        box.pack(fill="both", expand=True)
        box.columnconfigure(0, weight=1)
        box.rowconfigure(0, weight=1)
        self.table = ttk.Treeview(box, columns=("enabled", "loaded", "saved"), show=("tree", "headings"),
                                  selectmode="browse", height=14)
        for key, label, width in (("#0", "Entity type", 230), ("enabled", "Enabled", 75),
                                  ("loaded", "Loaded", 65), ("saved", "Saved", 65)):
            self.table.heading(key, text=label)
            self.table.column(key, width=width, stretch=key == "#0", anchor="w" if key == "#0" else "center")
        self.table.grid(row=0, column=0, sticky="nsew")
        add_scrollbars(box, self.table, 0)
        self.table.bind("<ButtonRelease-1>", self.toggle_checkbox)
        self.table.bind("<space>", lambda _event: self.toggle_selection())
        self.table.bind("<<TreeviewSelect>>", lambda _event: self.controls())
        bar = ttk.Frame(self.panel)
        bar.pack(fill="x", pady=(7, 0))
        self.refresh_button = ttk.Button(bar, text="Refresh", command=self.refresh)
        self.refresh_button.pack(side="left")
        self.toggle_button = ttk.Button(bar, text="Toggle Selected", command=self.toggle_selection)
        self.toggle_button.pack(side="left", padx=(5, 0))
        self.footer()
        self.refresh()

    def refresh(self) -> None:
        self.run("Reading loaded entities…", self.render, world_entities, self.world.uuid)

    def selected(self) -> EntityRule | None:
        selection = self.table.selection()
        return self.entries.get(selection[0]) if selection else None

    def controls(self) -> None:
        self.refresh_button.configure(state="disabled" if self.busy else "normal")
        self.toggle_button.configure(state="disabled" if self.busy or not self.selected() else "normal")

    def render(self, result: EntityList, toggled: EntityRule | None = None) -> None:
        if not self.entries:
            for category in dict.fromkeys(row.category for row in result.rows):
                self.table.insert("", "end", iid=f"group:{category}", text=category, open=True)
        self.entries = {row.kind: row for row in result.rows}
        for row in result.rows:
            values = ("☑" if row.enabled else "☐", row.loaded, row.saved)
            if self.table.exists(row.kind):
                self.table.item(row.kind, values=values)
            else:
                self.table.insert(f"group:{row.category}", "end", iid=row.kind,
                                  text=row.kind.replace("_", " ").title(), values=values)
        if not toggled:
            self.status.set("Loaded entity counts for the selected world.")
        else:
            verb = "restored" if not toggled.enabled else "removed"
            self.status.set(f"{result.changed:,} {verb}, {result.skipped:,} skipped.")

    def toggle_checkbox(self, event: tk.Event) -> None:
        if self.table.identify_region(event.x, event.y) == "cell" and self.table.identify_column(event.x) == "#1":
            self.toggle(self.entries.get(self.table.identify_row(event.y)))

    def toggle_selection(self) -> None:
        self.toggle(self.selected())

    def toggle(self, row: EntityRule | None) -> None:
        if row:
            self.run("Updating entities…", lambda result: self.render(result, row), world_entities, self.world.uuid, row)
