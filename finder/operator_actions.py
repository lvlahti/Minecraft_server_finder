"""Dialogs for typed Minecraft player actions."""

from collections.abc import Callable
from math import isfinite
import tkinter as tk
from tkinter import simpledialog, ttk

from .operator_bridge import OperatorPlayer, OperatorRoster, OperatorWorld, WorldPoint
from .operator_tools import NamedLocation
from .reason_editor import ReasonEditor

GAME_MODES = ("Survival", "Creative", "Adventure", "Spectator")


def parse_coordinates(values: tuple[tk.StringVar, ...]) -> dict:
    try:
        coordinates = [float(value.get().strip()) for value in values]
    except ValueError:
        coordinates = []
    if len(coordinates) != 3 or any(not isfinite(value) or abs(value) > 29_999_984 for value in coordinates):
        raise ValueError("Enter valid X, Y, and Z coordinates.")
    return dict(zip(("x", "y", "z"), coordinates, strict=True))


def coordinate_entries(parent: ttk.Frame, values: tuple[tk.StringVar, ...]) -> list[ttk.Entry]:
    entries = []
    for axis, value in zip(("X", "Y", "Z"), values, strict=True):
        ttk.Label(parent, text=axis).pack(side="left", padx=(0, 4))
        entry = ttk.Entry(parent, textvariable=value, width=9)
        entry.pack(side="left", padx=(0, 8), fill="x", expand=True)
        entries.append(entry)
    return entries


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
        self.locations: dict[str, tuple[str, ...]] = {}
        self.location_values: dict[str, tk.StringVar] = {}
        self.location_widgets: dict[str, tuple[ttk.Radiobutton, ttk.Combobox]] = {}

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
        self.coord_entries = coordinate_entries(fields, self.coordinates)
        if roster.essentials:
            for row, kind in enumerate(("warp", "home"), start=4):
                label = "To each player's home" if kind == "home" and player is None else f"To {kind}"
                toggle = ttk.Radiobutton(panel, text=label, variable=self.mode, value=kind,
                                         command=self.update_mode, state="disabled")
                toggle.grid(row=row, column=0, sticky="w", pady=3)
                value = self.location_values[kind] = tk.StringVar(self.window)
                choice = ttk.Combobox(panel, textvariable=value, state="disabled")
                choice.grid(row=row, column=1, sticky="ew", pady=3)
                self.location_widgets[kind] = (toggle, choice)
            if player is None:
                self.set_locations("home", ("",))
        ttk.Label(panel, textvariable=self.status, wraplength=370).grid(row=6, column=0, columnspan=2, sticky="ew", pady=(7, 0))
        controls = ttk.Frame(panel)
        controls.grid(row=7, column=0, columnspan=2, sticky="e", pady=(8, 0))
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
        mode = self.mode.get()
        self.player_box.configure(state="readonly" if mode == "player" else "disabled")
        self.world_box.configure(state="readonly" if mode == "coordinates" else "disabled")
        for entry in self.coord_entries:
            entry.configure(state="normal" if mode == "coordinates" else "disabled")
        for kind, (toggle, choice) in self.location_widgets.items():
            names = self.locations.get(kind, ())
            toggle.configure(state="normal" if names else "disabled")
            choice.configure(state="readonly" if mode == kind and names != ("",) else "disabled")

    def set_locations(self, kind: str, names: tuple[str, ...]) -> None:
        if self.closed or kind not in self.location_widgets:
            return
        self.locations[kind] = names
        self.location_widgets[kind][1].configure(values=names)
        self.location_values[kind].set(names[0] if names else "")
        self.update_mode()

    def submit(self) -> None:
        if self.closed:
            return
        mode = self.mode.get()
        if mode == "player":
            target = self.players.get(self.target.get())
            if target is None:
                self.status.set("Choose a player to teleport to.")
                return
            action, options = "teleport-player", {"target": target}
        elif mode in self.location_widgets:
            name = self.location_values[mode].get()
            if name not in self.locations.get(mode, ()):
                self.status.set(f"Choose a {mode} to teleport to.")
                return
            action, options = f"teleport-{mode}", {mode: name} if name else {}
        else:
            world = self.worlds.get(self.world.get())
            if world is None:
                self.status.set("Choose the destination world.")
                return
            try:
                coordinates = parse_coordinates(self.coordinates)
            except ValueError as error:
                self.status.set(str(error))
                return
            action, options = "teleport-coordinate", {"world": world, **coordinates}
        if self.on_teleport(action, options):
            self.close()
        else:
            self.status.set("Wait for the current action to finish or reconnect to the server.")

    def close(self) -> None:
        if not self.closed:
            self.closed = True
            self.window.destroy()


class ActionDialog:
    def __init__(self, parent: tk.Misc, title: str, subject: str, on_submit: Callable[[dict], bool]) -> None:
        self.window = tk.Toplevel(parent)
        self.window.title(f"{title} — {subject}")
        self.window.transient(parent)
        self.window.resizable(False, False)
        self.panel = ttk.Frame(self.window, padding=10)
        self.panel.pack(fill="both", expand=True)
        ttk.Label(self.panel, text=subject, style="Section.TLabel").pack(anchor="w", pady=(0, 8))
        self.fields = ttk.Frame(self.panel)
        self.fields.pack(fill="x")
        self.status = tk.StringVar(self.window)
        self.on_submit = on_submit
        self.title = title

    def finish_layout(
        self,
        read: Callable[[], dict],
        focus: tk.Misc,
        *,
        extra_buttons: tuple[tuple[str, Callable[[], bool]], ...] = (),
    ) -> None:
        ttk.Label(self.panel, textvariable=self.status, wraplength=340).pack(fill="x", pady=(6, 0))
        bar = ttk.Frame(self.panel)
        bar.pack(anchor="e", pady=(7, 0))
        self.extra_buttons: list[ttk.Button] = []
        for label, action in extra_buttons:
            btn = ttk.Button(bar, text=label, command=lambda fn=action: self._run_extra(fn))
            btn.pack(side="left", padx=(0, 5))
            self.extra_buttons.append(btn)
        ttk.Button(bar, text=self.title, command=lambda: self.submit(read)).pack(side="left", padx=(0, 5))
        ttk.Button(bar, text="Cancel", command=self.window.destroy).pack(side="left")
        self.window.bind("<Return>", lambda _event: self.submit(read))
        if isinstance(focus, tk.Text):
            def submit_text(_event: tk.Event) -> str:
                self.submit(read)
                return "break"

            focus.bind("<Return>", submit_text)
        self.window.bind("<Escape>", lambda _event: self.window.destroy())
        self.window.bind("<Map>", lambda event: self.activate(event, focus))

    def _run_extra(self, action: Callable[[], bool]) -> None:
        if action():
            self.window.destroy()
        else:
            self.status.set("Reconnect or wait until the current action finishes.")

    def activate(self, event: tk.Event, focus: tk.Misc) -> None:
        if event.widget is self.window and self.window.winfo_viewable():
            self.window.grab_set()
            focus.focus_set()

    def submit(self, read: Callable[[], dict]) -> None:
        try:
            values = read()
        except ValueError as error:
            self.status.set(str(error))
            return
        if self.on_submit(values):
            self.window.destroy()
        else:
            self.status.set("Reconnect or wait until the current action finishes.")


def positive_integer(raw: str, label: str, maximum: int = 2**31 - 1) -> int:
    try:
        number = int(raw.strip())
    except ValueError:
        number = 0
    if not 1 <= number <= maximum:
        raise ValueError(f"Enter {label} from 1 to {maximum:,}.")
    return number


def ban_dialog(parent: tk.Misc, name: str, timed: bool, submit: Callable[[dict], bool]) -> ActionDialog:
    dialog = ActionDialog(parent, "Ban", name, submit)
    mode = tk.StringVar(dialog.window, value="permanent")
    minutes = tk.StringVar(dialog.window, value="60")
    choices = ttk.Frame(dialog.fields)
    choices.pack(fill="x", pady=(0, 5))
    entry = ttk.Entry(choices, textvariable=minutes, width=8, state="disabled")
    ttk.Radiobutton(choices, text="Permanent", variable=mode, value="permanent",
                    command=lambda: entry.configure(state="disabled")).pack(side="left", padx=(0, 8))
    ttk.Radiobutton(choices, text="Timed", variable=mode, value="timed", state="normal" if timed else "disabled",
                    command=lambda: entry.configure(state="normal")).pack(side="left")
    entry.pack(side="left", padx=(5, 4))
    ttk.Label(choices, text="minutes").pack(side="left")
    reason = ReasonEditor(dialog.fields)

    def read() -> dict:
        result = {"reason": reason.get()}
        if timed and mode.get() == "timed":
            result["minutes"] = positive_integer(minutes.get(), "minutes")
        return result

    dialog.finish_layout(read, reason.entry)
    return dialog


def kick_dialog(parent: tk.Misc, name: str, submit: Callable[[dict], bool]) -> ActionDialog:
    dialog = ActionDialog(parent, "Kick", name, submit)
    reason = ReasonEditor(dialog.fields)
    dialog.finish_layout(lambda: {"reason": reason.get()}, reason.entry)
    return dialog


def duration_dialog(parent: tk.Misc, title: str, name: str, submit: Callable[[dict], bool],
                    jails: tuple[NamedLocation, ...] = (), *,
                    jailed_info: str = "",
                    on_unjail: Callable[[], bool] | None = None,
                    unjail_label: str = "Unjail") -> ActionDialog:
    dialog = ActionDialog(parent, title, name, submit)
    jail = tk.StringVar(dialog.window)
    has_jail = title == "Jail"
    target = None
    available = tuple(row.name for row in jails if row.point is not None)
    if has_jail and jailed_info:
        ttk.Label(dialog.fields, text=jailed_info, style="Section.TLabel", wraplength=320).pack(anchor="w", pady=(0, 6))
    if has_jail:
        ttk.Label(dialog.fields, text="Jail").pack(anchor="w")
        target = ttk.Combobox(dialog.fields, state="readonly", values=available, textvariable=jail)
        target.pack(fill="x", pady=(0, 6))
        if available:
            target.current(0)
    field = "minutes" if has_jail else "seconds"
    amount = tk.StringVar(dialog.window, value="5")
    ttk.Label(dialog.fields, text=f"Duration ({field})").pack(anchor="w")
    entry = ttk.Entry(dialog.fields, textvariable=amount, width=12)
    entry.pack(fill="x")

    def read() -> dict:
        if has_jail and jail.get() not in available:
            raise ValueError("Choose a jail. You can create one in Plugins → EssentialsX → Warps & Jails.")
        maximum = 2**31 - 1 if has_jail else (2**31 - 1) // 20
        options = {field: positive_integer(amount.get(), field, maximum)}
        if has_jail:
            options["jail"] = jail.get()
        return options

    extra = ((unjail_label, on_unjail),) if has_jail and on_unjail is not None else ()
    dialog.finish_layout(read, target or entry, extra_buttons=extra)
    dialog.unjail_button = dialog.extra_buttons[0] if dialog.extra_buttons else None
    return dialog


def point_dialog(parent: tk.Misc, title: str, subject: str, worlds: tuple[OperatorWorld, ...],
                 submit: Callable[[dict], bool], initial: WorldPoint | None = None, *, named: bool = False) -> ActionDialog:
    dialog = ActionDialog(parent, title, subject, submit)
    world_name = tk.StringVar(dialog.window)
    worlds_by_name = {world.name: world.uuid for world in worlds}
    name = tk.StringVar(dialog.window)
    focus = None
    if named:
        ttk.Label(dialog.fields, text="Name").pack(anchor="w")
        focus = ttk.Entry(dialog.fields, textvariable=name)
        focus.pack(fill="x", pady=(0, 5))
    ttk.Label(dialog.fields, text="World").pack(anchor="w")
    choice = ttk.Combobox(dialog.fields, textvariable=world_name, values=tuple(worlds_by_name),
                         state="readonly" if len(worlds) > 1 else "disabled")
    choice.pack(fill="x", pady=(0, 5))
    if worlds:
        world_name.set(initial.world_name if initial and initial.world_name in worlds_by_name else worlds[0].name)
    fields = ttk.Frame(dialog.fields)
    fields.pack(fill="x")
    values = tuple(tk.StringVar(dialog.window, value=f"{value:g}" if value is not None else "")
                   for value in ((initial.x, initial.y, initial.z) if initial else (None, None, None)))
    entries = coordinate_entries(fields, values)

    def read() -> dict:
        world = worlds_by_name.get(world_name.get())
        if world is None:
            raise ValueError("Choose a world.")
        values_by_key = {"world": world, **parse_coordinates(values)}
        if named:
            if not name.get().strip():
                raise ValueError("Enter a name for this location.")
            values_by_key["name"] = name.get().strip()
        return values_by_key

    dialog.finish_layout(read, focus or entries[0])
    return dialog


def clock_to_ticks(hour: int, minute: int, period: str) -> int:
    if not 1 <= hour <= 12 or not 0 <= minute <= 59 or period not in ("AM", "PM"):
        raise ValueError("Enter an hour from 1 to 12 and minutes from 00 to 59.")
    hours = hour % 12 + (12 if period == "PM" else 0)
    elapsed = (hours * 60 + minute - 360) % 1440
    return (elapsed * 50 + 1) // 3


def clock_time_dialog(parent: tk.Misc, world: str, ticks: int, submit: Callable[[int], bool]) -> ActionDialog:
    dialog = ActionDialog(parent, "Set Time", world, lambda values: submit(values["ticks"]))
    hours, minutes = divmod(((ticks % 24000 * 3 + 25) // 50 + 360) % 1440, 60)
    hour = tk.StringVar(dialog.window, value=str(hours % 12 or 12))
    minute = tk.StringVar(dialog.window, value=f"{minutes:02d}")
    period = tk.StringVar(dialog.window, value="AM" if hours < 12 else "PM")
    row = ttk.Frame(dialog.fields)
    row.pack(anchor="w")
    ttk.Label(row, text="Hour").pack(side="left", padx=(0, 4))
    entry = ttk.Spinbox(row, from_=1, to=12, wrap=True, width=4, textvariable=hour)
    entry.pack(side="left", padx=(0, 8))
    ttk.Label(row, text="Minute").pack(side="left", padx=(0, 4))
    ttk.Spinbox(row, from_=0, to=59, wrap=True, width=4, textvariable=minute).pack(side="left", padx=(0, 8))
    ttk.Combobox(row, values=("AM", "PM"), state="readonly", width=5, textvariable=period).pack(side="left")

    def read() -> dict:
        try:
            value = clock_to_ticks(int(hour.get()), int(minute.get()), period.get())
        except ValueError:
            raise ValueError("Enter a valid clock time, such as 5:20 PM.") from None
        return {"ticks": value}

    dialog.finish_layout(read, entry)
    return dialog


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
