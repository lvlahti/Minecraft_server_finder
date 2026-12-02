"""Dialogs for typed Minecraft player actions."""

from collections.abc import Callable
from math import isfinite
import tkinter as tk
from tkinter import simpledialog, ttk

from .operator_bridge import OperatorPlayer, OperatorRoster

GAME_MODES = ("Survival", "Creative", "Adventure", "Spectator")


class TeleportDialog:
    def __init__(self, parent: tk.Misc, player: OperatorPlayer | None, roster: OperatorRoster,
                 on_teleport: Callable[[str, dict], bool]) -> None:
        self.player_id = player.uuid if player else None
        self.on_teleport = on_teleport
        self.closed = False
        self.players = {entry.name: entry.uuid for entry in roster.players if player is None or entry.uuid != player.uuid}
        self.worlds = {entry.name: entry.uuid for entry in roster.worlds}
        self.window = tk.Toplevel(parent)
        name = player.name if player else "All online players"
        self.window.title(f"Teleport — {name}")
        self.window.transient(parent)
        self.window.minsize(395, 230)
        self.mode = tk.StringVar(self.window, value="player" if self.players else "coordinates")
        self.target = tk.StringVar(self.window)
        self.world = tk.StringVar(self.window)
        self.coordinates = tuple(tk.StringVar(self.window) for _ in range(3))
        self.status = tk.StringVar(self.window, value="")

        panel = ttk.Frame(self.window, padding=10)
        panel.pack(fill="both", expand=True)
        panel.columnconfigure(1, weight=1)
        ttk.Label(panel, text=f"Teleport {name}", style="Section.TLabel").grid(row=0, column=0, sticky="w", columnspan=2)
        ttk.Radiobutton(panel, text="To player", variable=self.mode, value="player",
                        command=self.update_mode, state="normal" if self.players else "disabled").grid(
            row=1, column=0, sticky="w", pady=(8, 3))
        self.player_box = ttk.Combobox(panel, textvariable=self.target, values=tuple(self.players), state="readonly")
        self.player_box.grid(row=1, column=1, sticky="ew", pady=(8, 3))
        ttk.Radiobutton(panel, text="Coordinates", variable=self.mode, value="coordinates",
                        command=self.update_mode, state="normal" if self.worlds else "disabled").grid(
            row=2, column=0, sticky="w", pady=(0, 3))
        self.world_box = ttk.Combobox(panel, textvariable=self.world, values=tuple(self.worlds), state="readonly")
        self.world_box.grid(row=2, column=1, sticky="ew", pady=(0, 3))
        if len(self.worlds) == 1:
            self.world_box.current(0)
        fields = ttk.Frame(panel)
        fields.grid(row=3, column=0, columnspan=2, sticky="ew", pady=(4, 0))
        self.coord_entries = []
        for axis, value in zip(("X", "Y", "Z"), self.coordinates):
            ttk.Label(fields, text=axis).pack(side="left", padx=(0, 4))
            entry = ttk.Entry(fields, textvariable=value, width=9)
            entry.pack(side="left", padx=(0, 8), fill="x", expand=True)
            self.coord_entries.append(entry)
        ttk.Label(panel, textvariable=self.status, wraplength=370).grid(row=4, column=0, columnspan=2, sticky="ew", pady=(7, 0))
        controls = ttk.Frame(panel)
        controls.grid(row=5, column=0, columnspan=2, sticky="e", pady=(8, 0))
        ttk.Button(controls, text="Teleport", command=self.submit).pack(side="left", padx=(0, 5))
        ttk.Button(controls, text="Cancel", command=self.close).pack(side="left")
        self.window.bind("<Return>", lambda _event: self.submit())
        self.window.bind("<Escape>", lambda _event: self.close())
        self.window.protocol("WM_DELETE_WINDOW", self.close)
        self.window.bind("<Map>", self.focus_on_open)
        self.update_mode()

    def focus_on_open(self, event: tk.Event) -> None:
        if event.widget is self.window and not self.closed and self.window.winfo_viewable():
            self.window.grab_set()
            (self.player_box if self.players else self.world_box).focus_set()

    def update_mode(self) -> None:
        to_player = self.mode.get() == "player"
        self.player_box.configure(state="readonly" if to_player else "disabled")
        self.world_box.configure(state="disabled" if to_player else "readonly")
        for entry in self.coord_entries:
            entry.configure(state="disabled" if to_player else "normal")

    def submit(self) -> None:
        if self.closed:
            return
        if self.mode.get() == "player":
            target = self.players.get(self.target.get())
            if target is None:
                self.status.set("Choose a player to teleport to.")
                return
            action, options = "teleport-player", {"target": target}
        else:
            world = self.worlds.get(self.world.get())
            if world is None:
                self.status.set("Choose the destination world.")
                return
            try:
                coordinates = [float(value.get().strip()) for value in self.coordinates]
            except ValueError:
                coordinates = []
            if len(coordinates) != 3 or any(not isfinite(value) or abs(value) > 29_999_984 for value in coordinates):
                self.status.set("Enter valid X, Y, and Z coordinates.")
                return
            x, y, z = coordinates
            action, options = "teleport-coordinate", {"world": world, "x": x, "y": y, "z": z}
        if self.on_teleport(action, options):
            self.close()
        else:
            self.status.set("Wait for the current action to finish or reconnect to the server.")

    def close(self) -> None:
        if not self.closed:
            self.closed = True
            self.window.destroy()


class InventoryPicker(simpledialog.Dialog):
    def __init__(self, parent: tk.Misc, players: tuple[OperatorPlayer, ...]) -> None:
        self.players = players
        self.result: OperatorPlayer | None = None
        super().__init__(parent, "Online Inventories")

    def body(self, parent: tk.Misc) -> ttk.Combobox:
        ttk.Label(parent, text="Choose an online player's inventory.").pack(anchor="w", pady=(0, 6))
        self.player_box = ttk.Combobox(parent, state="readonly", values=tuple(player.name for player in self.players),
                                       width=25)
        self.player_box.pack(fill="x")
        self.player_box.current(0)
        return self.player_box

    def buttonbox(self) -> None:
        bar = ttk.Frame(self, padding=(10, 0, 10, 8))
        bar.pack(anchor="e")
        ttk.Button(bar, text="Open", command=self.ok).pack(side="left", padx=(0, 5))
        ttk.Button(bar, text="Cancel", command=self.cancel).pack(side="left")
        self.bind("<Return>", self.ok)
        self.bind("<Escape>", self.cancel)

    def apply(self) -> None:
        self.result = self.players[self.player_box.current()]
