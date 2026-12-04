"""Change the primary LuckPerms role for the selected Minecraft UUID."""

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
import tkinter as tk
from tkinter import ttk

from .operator_bridge import BridgeConnection
from .operator_luckperms import LuckCatalog, LuckPage, luck_catalog, luck_page
from .operator_world import ServerPopup


def role_options(connection: BridgeConnection, uuid: str) -> tuple[LuckPage, LuckCatalog]:
    return luck_page(connection, "read-user", {"uuid": uuid}), luck_catalog(connection)


class RoleWindow(ServerPopup):
    def __init__(self, parent: tk.Misc, io: ThreadPoolExecutor, connection: BridgeConnection,
                 uuid: str, name: str, on_changed: Callable[[LuckPage], None]) -> None:
        super().__init__(parent, f"Role — {name}", io, connection)
        self.window.minsize(350, 155)
        self.uuid, self.on_changed = uuid, on_changed
        self.current = ""
        self.groups: tuple[str, ...] = ()
        self.selection = tk.StringVar(self.window)
        self.status.set("Looking up the current role…")
        ttk.Label(self.panel, text=name, style="Section.TLabel").pack(anchor="w")
        row = ttk.Frame(self.panel)
        row.pack(fill="x", pady=(8, 0))
        ttk.Label(row, text="Primary role").pack(side="left", padx=(0, 5))
        self.choice = ttk.Combobox(row, state="disabled", textvariable=self.selection)
        self.choice.pack(side="left", fill="x", expand=True)
        self.choice.bind("<<ComboboxSelected>>", lambda _event: self.controls())
        self.apply_button = ttk.Button(row, text="Apply", command=self.apply)
        self.apply_button.pack(side="left", padx=(5, 0))
        self.footer()
        self.reload()

    def reload(self) -> None:
        self.run("Reading LuckPerms roles…", self.show_role, role_options, self.uuid)

    def show_role(self, result: tuple[LuckPage, LuckCatalog]) -> None:
        player, catalog = result
        self.groups = tuple(group.name for group in catalog.groups)
        self.choice.configure(values=self.groups)
        self.current = player.primary
        self.selection.set(player.primary)
        self.status.set("Choose the player's primary role.")

    def apply(self) -> None:
        group = self.selection.get()
        if group in self.groups and group != self.current:
            self.run("Saving role…", self.applied, luck_page, "set-primary",
                     {"uuid": self.uuid, "expected": self.current, "group": group})

    def applied(self, page: LuckPage) -> None:
        self.current = page.primary
        self.selection.set(page.primary)
        self.status.set(f"Primary role saved as {page.primary}.")
        self.on_changed(page)

    def controls(self) -> None:
        ready = bool(self.groups) and not self.busy
        self.choice.configure(state="readonly" if ready else "disabled")
        usable = ready and self.selection.get() in self.groups and self.selection.get() != self.current
        self.apply_button.configure(state="normal" if usable else "disabled")
