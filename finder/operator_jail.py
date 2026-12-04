"""EssentialsX jail actions and LuckPerms-backed jail permissions."""

from concurrent.futures import ThreadPoolExecutor
import tkinter as tk
from tkinter import ttk

from .operator_actions import ActionDialog, positive_integer
from .operator_bridge import BridgeConnection
from .operator_luckperms import LuckCatalog, jail_rules, luck_catalog
from .operator_tools import JailedPlayer, jailed_players
from .operator_world import ServerPopup, add_scrollbars


class JailWindow(ServerPopup):
    def __init__(self, parent: tk.Misc, io: ThreadPoolExecutor, connection: BridgeConnection) -> None:
        super().__init__(parent, "Online Jailed Players", io, connection)
        self.players: dict[str, JailedPlayer] = {}
        body = ttk.Frame(self.panel)
        body.pack(fill="both", expand=True)
        body.columnconfigure(0, weight=1)
        body.rowconfigure(0, weight=1)
        self.table = ttk.Treeview(body, columns=("player", "jail", "remaining"), show="headings", selectmode="browse")
        for key, title, width in (("player", "Player", 140), ("jail", "Jail", 110), ("remaining", "Remaining", 170)):
            self.table.heading(key, text=title)
            self.table.column(key, width=width)
        self.table.grid(row=0, column=0, sticky="nsew")
        add_scrollbars(body, self.table, 0)
        self.table.bind("<<TreeviewSelect>>", lambda _event: self.controls())
        actions = ttk.Frame(self.panel)
        actions.pack(fill="x", pady=(6, 0))
        self.refresh_button = ttk.Button(actions, text="Refresh", command=self.refresh)
        self.refresh_button.pack(side="left")
        self.release_button = ttk.Button(actions, text="Release", command=self.release)
        self.release_button.pack(side="left", padx=5)
        self.time_button = ttk.Button(actions, text="Set Time…", command=self.set_time)
        self.time_button.pack(side="left")
        self.footer()
        self.refresh()

    def refresh(self) -> None:
        self.run("Reading jailed players…", self.render, jailed_players)

    def render(self, players: tuple[JailedPlayer, ...], message: str = "") -> None:
        selected = self.table.selection()
        self.players = {player.uuid: player for player in players}
        self.table.delete(*self.table.get_children())
        for player in players:
            self.table.insert("", "end", iid=player.uuid, values=(player.name, player.jail, player.remaining))
        if selected and selected[0] in self.players:
            self.table.selection_set(selected[0])
        self.status.set(message or f"{len(players):,} jailed players online.")

    def selected(self) -> JailedPlayer | None:
        selected = self.table.selection()
        return self.players.get(selected[0]) if selected else None

    def controls(self) -> None:
        self.refresh_button.configure(state="disabled" if self.busy else "normal")
        state = "normal" if self.selected() and not self.busy else "disabled"
        self.release_button.configure(state=state)
        self.time_button.configure(state=state)

    def release(self) -> None:
        if player := self.selected():
            self.change(player, "jail-release", "Player released.")

    def set_time(self) -> None:
        player = self.selected()
        if player is None or self.busy:
            return
        dialog = ActionDialog(self.window, "Set Jail Time", player.name,
                              lambda values: self.change(player, "jail-time", "Jail time updated.", **values))
        ttk.Label(dialog.fields, text="Remaining minutes").pack(anchor="w")
        value = tk.StringVar(dialog.window, value="5")
        entry = ttk.Entry(dialog.fields, textvariable=value, width=12)
        entry.pack(anchor="w")
        dialog.finish_layout(lambda: {"minutes": positive_integer(value.get(), "minutes")}, entry)

    def change(self, player: JailedPlayer, action: str, message: str, **options) -> bool:
        return self.run("Updating jail state…", lambda rows: self.render(rows, message), jailed_players,
                        dict(action=action, uuid=player.uuid, jail=player.jail, **options))


JAIL_RULES = {
    "essentials.jail.exempt": "Exempt from jail",
    "essentials.jail.notify": "See jail notifications",
    "essentials.jail.allow-break": "Break blocks",
    "essentials.jail.allow-place": "Place blocks",
    "essentials.jail.allow-block-damage": "Damage blocks",
    "essentials.jail.allow-interact": "Interact with blocks and items",
    "essentials.togglejail.offline": "Jail offline players",
}
COMMAND_PREFIX = "essentials.jail.allow."


class JailPolicyWindow(ServerPopup):
    def __init__(self, parent: tk.Misc, io: ThreadPoolExecutor, connection: BridgeConnection) -> None:
        super().__init__(parent, "Jail Permissions — LuckPerms", io, connection)
        self.groups: tuple[str, ...] = ()
        self.group = tk.StringVar(self.window)
        self.rules: dict[str, bool] = {}
        self.mode = tk.StringVar(self.window, value="Inherit")
        row = ttk.Frame(self.panel)
        row.pack(fill="x", pady=(0, 6))
        ttk.Label(row, text="Group").pack(side="left", padx=(0, 5))
        self.choice = ttk.Combobox(row, textvariable=self.group, state="readonly")
        self.choice.pack(side="left", fill="x", expand=True)
        self.choice.bind("<<ComboboxSelected>>", lambda _event: self.load())
        body = ttk.Frame(self.panel)
        body.pack(fill="both", expand=True)
        body.columnconfigure(0, weight=1)
        body.rowconfigure(0, weight=1)
        self.table = ttk.Treeview(body, columns=("rule", "value"), show="headings", selectmode="browse")
        self.table.heading("rule", text="Jail permission")
        self.table.heading("value", text="Direct value")
        self.table.column("rule", width=270)
        self.table.column("value", width=95)
        self.table.grid(row=0, column=0, sticky="nsew")
        add_scrollbars(body, self.table, 0)
        self.table.bind("<<TreeviewSelect>>", self.select_rule)
        bar = ttk.Frame(self.panel)
        bar.pack(fill="x", pady=(6, 0))
        self.mode_box = ttk.Combobox(bar, textvariable=self.mode, values=("Inherit", "Allow", "Deny"),
                                     state="readonly", width=9)
        self.mode_box.pack(side="left", padx=(0, 5))
        self.apply_button = ttk.Button(bar, text="Apply", command=self.apply_selected)
        self.apply_button.pack(side="left")
        self.add_button = ttk.Button(bar, text="Add Allowed Command…", command=self.add_command)
        self.add_button.pack(side="left", padx=5)
        self.footer()
        self.run("Reading LuckPerms groups…", self.load_catalog, luck_catalog)

    def load_catalog(self, catalog: LuckCatalog) -> None:
        self.groups = tuple(group.name for group in catalog.groups)
        self.choice.configure(values=self.groups)
        if self.groups:
            self.group.set(self.groups[0])
            self.load()

    def load(self) -> None:
        if self.group.get() in self.groups:
            self.run("Reading direct permissions…", self.render, jail_rules, self.group.get())

    def render(self, rules: dict[str, bool], message: str = "") -> None:
        self.rules = rules
        self.table.delete(*self.table.get_children())
        rows = JAIL_RULES | {key: "/" + key.removeprefix(COMMAND_PREFIX)
                             for key in rules if key.startswith(COMMAND_PREFIX)}
        for key, label in rows.items():
            value = "Inherit" if key not in rules else ("Allow" if rules[key] else "Deny")
            self.table.insert("", "end", iid=key, values=(label, value))
        self.status.set(message or "Permissions apply to the selected group through LuckPerms.")

    def select_rule(self, _event: tk.Event) -> None:
        if selected := self.table.selection():
            self.mode.set(self.table.set(selected[0], "value"))
        self.controls()

    def controls(self) -> None:
        ready = bool(self.groups) and not self.busy
        self.choice.configure(state="readonly" if ready else "disabled")
        selected = ready and bool(self.table.selection())
        self.mode_box.configure(state="readonly" if selected else "disabled")
        self.apply_button.configure(state="normal" if selected else "disabled")
        self.add_button.configure(state="normal" if ready else "disabled")

    def apply_selected(self) -> None:
        if selected := self.table.selection():
            self.save(selected[0], self.mode.get().lower())

    def add_command(self) -> None:
        dialog = ActionDialog(self.window, "Allow Command", self.group.get(),
                              lambda values: self.save(COMMAND_PREFIX + values["command"], "allow"))
        ttk.Label(dialog.fields, text="Command name").pack(anchor="w")
        value = tk.StringVar(dialog.window)
        entry = ttk.Entry(dialog.fields, textvariable=value)
        entry.pack(fill="x")

        def read() -> dict:
            command = value.get().strip().removeprefix("/").lower()
            if not command or " " in command:
                raise ValueError("Enter one command name, such as msg.")
            return {"command": command}

        dialog.finish_layout(read, entry)

    def save(self, key: str, mode: str) -> bool:
        return self.run("Saving permission…", lambda rules: self.render(rules, "Jail permission saved."),
                        jail_rules, self.group.get(), (key, mode))
