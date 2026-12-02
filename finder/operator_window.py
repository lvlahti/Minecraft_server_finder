"""The operator bridge window, using the main app's classic theme."""

from collections.abc import Callable
from concurrent.futures import CancelledError, Future, ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
import tkinter as tk
from tkinter import messagebox, ttk

from PIL import Image, ImageDraw, ImageTk

from .minecraft import default_game_directory
from .minecraft_window import when_finished
from .operator_actions import GAME_MODES, TeleportDialog
from .operator_bridge import (
    BridgeConnection,
    BridgeError,
    OperatorBan,
    OperatorPlayer,
    OperatorRoster,
    connect_ssh,
    fetch_bans,
    fetch_heads,
    fetch_roster,
    manage_player,
    moderate_player,
    operator_password,
)
from .operator_inventory import InventoryWindow
from .operator_settings import AttributeWindow, ServerSettingsWindow
from .operator_ssh import SSHError, SSHHostKeyNeeded, SSHLogin
from .operator_ssh_window import SSHLoginDialog
from .storage import atomic_text

PAGE_SIZE = 40
LIVE_MS = 2000


class OperatorDialog:
    def __init__(self, parent: tk.Tk, trust_file: Path, ssh_defaults: SSHLogin, *, standalone: bool = False,
                 game_directory: Path | None = None) -> None:
        self.window = parent if standalone else tk.Toplevel(parent)
        self.window.title("Operator Panel")
        if not standalone:
            self.window.transient(parent)
        self.window.minsize(720, 430)
        self.window.geometry("")
        self.window.protocol("WM_DELETE_WINDOW", self.close)
        self.io = ThreadPoolExecutor(max_workers=4, thread_name_prefix="finder-operator")
        self.trust_file = trust_file
        self.ssh_defaults = ssh_defaults
        self.game_directory = game_directory or default_game_directory()
        self.icons_setting = trust_file.with_name("operator-icons-path.txt")
        try:
            folder = self.icons_setting.read_text(encoding="utf-8").strip()
            self.exports = Path(folder) if folder else None
        except (OSError, ValueError):
            self.exports = None
        self.ssh_task: Future[tuple[BridgeConnection, OperatorRoster]] | None = None
        self.connection: BridgeConnection | None = None
        self.roster: OperatorRoster | None = None
        self.avatar_future: Future[dict[str, Image.Image | None]] | None = None
        self.photos: dict[str, ImageTk.PhotoImage | None] = {}
        self.row_photos: dict[str, ImageTk.PhotoImage] = {}
        self.visible: dict[str, OperatorPlayer] = {}
        self.bans: dict[str, OperatorBan] = {}
        self.inventory: InventoryWindow | None = None
        self.settings: ServerSettingsWindow | None = None
        self.attributes: AttributeWindow | None = None
        self.live_timer: str | None = None
        self.live_task: Future[OperatorRoster | tuple[OperatorBan, ...]] | None = None
        self.live_failed = False
        self.busy = False
        self.page = 0

        self.password = tk.StringVar(self.window)
        self.show_password = tk.BooleanVar(self.window)
        self.search = tk.StringVar(self.window)
        self.summary = tk.StringVar(self.window)
        self.status = tk.StringVar(self.window, value="Enter the operator password from your server and connect via SSH.")
        self.page_status = tk.StringVar(self.window)
        self.ban_status = tk.StringVar(self.window, value="Connect to a server to see its bans.")

        panel = ttk.Frame(self.window, padding=10)
        panel.pack(fill="both", expand=True)
        panel.columnconfigure(0, weight=1)
        panel.rowconfigure(2, weight=1)
        settings = ttk.Labelframe(panel, text="SSH connection", padding=8)
        settings.grid(row=0, column=0, sticky="ew")
        settings.columnconfigure(1, weight=1)
        ttk.Label(settings, text="Operator password").grid(row=0, column=0, sticky="w", padx=(0, 8))
        self.password_entry = ttk.Entry(settings, textvariable=self.password, show="•")
        self.password_entry.grid(row=0, column=1, sticky="ew")
        self.show_check = ttk.Checkbutton(settings, text="Show password", variable=self.show_password, command=self.mask_password)
        self.show_check.grid(row=0, column=2, padx=(6, 0))
        setup = ttk.Frame(settings)
        setup.grid(row=1, column=0, columnspan=3, sticky="ew", pady=(6, 0))
        self.settings_button = ttk.Button(setup, text="Server Settings…", command=self.open_settings)
        self.settings_button.pack(side="left")
        self.ssh_button = ttk.Button(setup, text="Connect via SSH…", command=self.ask_for_ssh)
        self.ssh_button.pack(side="right")
        self.disconnect_button = ttk.Button(setup, text="Disconnect", command=self.disconnect)
        self.disconnect_button.pack(side="right", padx=(0, 5))

        ttk.Label(panel, textvariable=self.summary, anchor="w").grid(row=1, column=0, sticky="ew", pady=(7, 0))
        self.tabs = ttk.Notebook(panel)
        self.tabs.grid(row=2, column=0, sticky="nsew", pady=(7, 0))
        players = ttk.Frame(self.tabs, padding=6)
        players.columnconfigure(0, weight=1)
        players.rowconfigure(1, weight=1)
        self.tabs.add(players, text="Players")
        self.bans_tab = ttk.Frame(self.tabs, padding=6)
        self.tabs.add(self.bans_tab, text="Bans")

        searchbar = ttk.Frame(players)
        searchbar.grid(row=0, column=0, sticky="ew", pady=(0, 5))
        ttk.Label(searchbar, text="Search players").pack(side="left", padx=(0, 6))
        self.search_entry = ttk.Entry(searchbar, textvariable=self.search)
        self.search_entry.pack(side="left", expand=True, fill="x")
        frame = ttk.Frame(players, relief="sunken", borderwidth=1)
        frame.grid(row=1, column=0, sticky="nsew")
        frame.rowconfigure(0, weight=1)
        frame.columnconfigure(0, weight=1)
        style = ttk.Style(self.window)
        style.configure("Operator.Treeview", rowheight=24)
        self.table = ttk.Treeview(frame, style="Operator.Treeview", columns=("name", "uuid", "ping", "mode"),
                                  show=("tree", "headings"), selectmode="browse", height=9)
        for column, title, width, stretch in (
            ("#0", "Avatar", 60, False), ("name", "Player", 130, True),
            ("uuid", "UUID", 255, True), ("ping", "Ping (ms)", 70, False),
            ("mode", "Game Mode", 90, False),
        ):
            self.table.heading(column, text=title)
            self.table.column(column, width=width, minwidth=width, stretch=stretch,
                              anchor="e" if column == "ping" else "w")
        self.table.tag_configure("alternate", background="#f1f5f5")
        self.table.grid(row=0, column=0, sticky="nsew")
        scrollbar = ttk.Scrollbar(frame, command=self.table.yview)
        scrollbar.grid(row=0, column=1, sticky="ns")
        self.table.configure(yscrollcommand=scrollbar.set)

        controls = ttk.Frame(players)
        controls.grid(row=2, column=0, sticky="ew", pady=(7, 0))
        self.copy_button = ttk.Button(controls, text="Copy UUID", command=self.copy_uuid)
        self.copy_button.pack(side="left")
        self.inventory_button = ttk.Button(controls, text="Open Inventory…", command=self.view_inventory)
        self.inventory_button.pack(side="left", padx=(5, 0))
        self.next_button = ttk.Button(controls, text="Next", command=lambda: self.move_page(1))
        self.next_button.pack(side="right", padx=5)
        ttk.Label(controls, textvariable=self.page_status, width=13, anchor="center").pack(side="right")
        self.prev_button = ttk.Button(controls, text="Prev", command=lambda: self.move_page(-1))
        self.prev_button.pack(side="right")
        footer = ttk.Frame(panel)
        footer.grid(row=3, column=0, sticky="ew", pady=(6, 0))
        ttk.Button(footer, text="Close", command=self.close).pack(side="right", padx=(5, 0))
        ttk.Label(footer, textvariable=self.status, wraplength=560).pack(side="left", fill="x", expand=True)
        self.create_bans_tab()

        fallback = Image.new("RGBA", (20, 20), "#bcc5c7")
        draw = ImageDraw.Draw(fallback)
        draw.rectangle((4, 3, 15, 15), fill="#d2dbdc", outline="#4e6265", width=2)
        draw.rectangle((7, 8, 8, 9), fill="#4e6265")
        draw.rectangle((11, 8, 12, 9), fill="#4e6265")
        draw.line((8, 12, 11, 12), fill="#4e6265")
        self.fallback = ImageTk.PhotoImage(fallback, master=self.window)
        self.player_actions = tk.Menu(self.window, tearoff=False)
        self.mode_actions = tk.Menu(self.player_actions, tearoff=False)
        self.ban_actions = tk.Menu(self.window, tearoff=False)
        self.table.bind("<<TreeviewSelect>>", lambda _event: self.update_controls())
        self.table.bind("<<Copy>>", lambda _event: self.copy_uuid())
        self.table.bind("<Button-3>", self.player_menu)
        self.tabs.bind("<<NotebookTabChanged>>", lambda _event: self.schedule_live(0))
        self.password_entry.bind("<Return>", lambda _event: self.ask_for_ssh())
        self.search.trace_add("write", self.reset_page)
        self.render()
        self.password_entry.focus_set()

    def create_bans_tab(self) -> None:
        self.bans_tab.columnconfigure(0, weight=1)
        self.bans_tab.rowconfigure(1, weight=1)
        ttk.Label(self.bans_tab, textvariable=self.ban_status).grid(row=0, column=0, sticky="w", pady=(0, 5))
        self.ban_table = ttk.Treeview(self.bans_tab, columns=("name", "uuid", "reason", "expires"),
                                      show="headings", selectmode="browse", height=9)
        for column, label, width in (("name", "Player", 120), ("uuid", "UUID", 238),
                                      ("reason", "Reason", 155), ("expires", "Expires", 100)):
            self.ban_table.heading(column, text=label)
            self.ban_table.column(column, width=width, minwidth=70)
        self.ban_table.grid(row=1, column=0, sticky="nsew")
        bar = ttk.Scrollbar(self.bans_tab, command=self.ban_table.yview)
        bar.grid(row=1, column=1, sticky="ns")
        self.ban_table.configure(yscrollcommand=bar.set)
        self.unban_button = ttk.Button(self.bans_tab, text="Unban",
                                       command=lambda: self.moderate("unban", self.selected_ban()))
        self.unban_button.grid(row=2, column=0, sticky="w", pady=(7, 0))
        self.ban_table.bind("<<TreeviewSelect>>", lambda _event: self.update_controls())
        self.ban_table.bind("<Button-3>", self.ban_menu)

    def mask_password(self) -> None:
        self.password_entry.configure(show="" if self.show_password.get() else "•")

    def copy_text(self, value: str) -> None:
        self.window.clipboard_clear()
        self.window.clipboard_append(value)

    def suggest_ssh_host(self, host: str) -> None:
        if not self.busy and self.connection is None and host and host != self.ssh_defaults.host:
            self.ssh_defaults = SSHLogin(host=host)

    def ask_for_ssh(self) -> None:
        if self.busy or self.connection is not None:
            return
        try:
            password = operator_password(self.password.get())
        except BridgeError as error:
            self.status.set(str(error))
            self.password_entry.focus_set()
            return
        login = SSHLoginDialog(self.window, self.ssh_defaults).result
        if login is not None and self.window.winfo_exists():
            self.ssh_defaults = replace(login, secret="")
            self.show_password.set(False)
            self.mask_password()
            self.start_ssh(login, password)

    def start_ssh(self, login: SSHLogin, password: str, approval: SSHHostKeyNeeded | None = None) -> None:
        self.busy = True
        self.status.set(f"Connecting to {login.host} via SSH…")
        self.update_controls()
        self.ssh_task = self.io.submit(connect_ssh, login, password, self.trust_file, approval)
        when_finished(self.window, self.ssh_task, lambda task: self.finish_ssh(login, password, task))

    def finish_ssh(self, login: SSHLogin, password: str,
                   task: Future[tuple[BridgeConnection, OperatorRoster]]) -> None:
        self.ssh_task = None
        self.busy = False
        try:
            connection, roster = task.result()
        except SSHHostKeyNeeded as approval:
            verify = (
                f"{approval.host}\n{approval.key.get_name()} {approval.fingerprint}\n\n"
                "Compare this fingerprint with the one shown by your SSH client or hosting provider.\n"
                "Trust this host key?"
            )
            if messagebox.askyesno("Verify SSH Host Key", verify, default=messagebox.NO, parent=self.window):
                self.start_ssh(login, password, approval)
                return
            self.status.set("SSH connection cancelled.")
            self.update_controls()
            return
        except (SSHError, BridgeError) as error:
            self.status.set(str(error))
            self.update_controls()
            return
        self.connection = connection
        self.show_roster(roster)
        self.status.set("Connected via SSH · Live")
        self.schedule_live()

    def schedule_live(self, delay: int = LIVE_MS) -> None:
        if self.connection is None or self.live_task is not None:
            return
        if self.live_timer is not None:
            if delay > 0:
                return
            self.window.after_cancel(self.live_timer)
        self.live_timer = self.window.after(delay, self.poll_live)

    def poll_live(self) -> None:
        self.live_timer = None
        connection = self.connection
        if connection is None:
            return
        if self.busy:
            self.schedule_live()
            return
        watching_bans = self.tabs.select() == str(self.bans_tab) and self.can_moderate()
        self.live_task = self.io.submit(fetch_bans if watching_bans else fetch_roster, connection)
        when_finished(self.window, self.live_task, lambda task: self.finish_live(connection, watching_bans, task))

    def finish_live(self, connection: BridgeConnection, watching_bans: bool,
                    task: Future[OperatorRoster | tuple[OperatorBan, ...]]) -> None:
        if connection is not self.connection:
            return
        self.live_task = None
        try:
            data = task.result()
            if isinstance(data, OperatorRoster):
                self.show_roster(data)
            else:
                self.show_bans(data)
            if self.live_failed:
                self.status.set("Connected via SSH · Live")
            self.live_failed = False
        except (BridgeError, SSHError) as error:
            self.live_failed = True
            self.status.set(f"{error} Showing the last update.")
        self.update_controls()
        bans_visible = self.tabs.select() == str(self.bans_tab) and self.can_moderate()
        self.schedule_live(LIVE_MS if bans_visible == watching_bans else 0)

    def show_roster(self, roster: OperatorRoster) -> None:
        changed = roster != self.roster
        self.roster = roster
        detected = ", ".join(f"{name} {version}" for name, version in roster.plugins)
        text = f"{roster.server} · {roster.minecraft} · {len(roster.players):,} / {roster.maximum:,} online"
        self.summary.set(text + (f"\nDetected plugins: {detected}" if detected else ""))
        if not roster.moderation:
            self.show_bans(())
        if changed:
            self.render()
        else:
            self.update_controls()

    def show_bans(self, bans: tuple[OperatorBan, ...]) -> None:
        current = {entry.uuid: entry for entry in bans}
        if current != self.bans:
            removed = self.bans.keys() - current.keys()
            if removed:
                self.ban_table.delete(*removed)
            for uuid, entry in current.items():
                values = (entry.name, uuid, entry.reason, entry.expires or "Permanent")
                if self.ban_table.exists(uuid):
                    self.ban_table.item(uuid, values=values)
                else:
                    self.ban_table.insert("", "end", iid=uuid, values=values)
            self.ban_table.set_children("", *current)
        self.bans = current
        if self.connection is None:
            self.ban_status.set("Connect to a server to see its bans.")
        elif self.can_moderate():
            self.ban_status.set(f"{len(bans):,} banned players")
        else:
            self.ban_status.set("Enable moderation in the server's Bridge settings to manage bans.")

    def disconnect(self) -> None:
        if self.live_timer is not None:
            self.window.after_cancel(self.live_timer)
            self.live_timer = None
        if self.live_task is not None:
            self.live_task.cancel()
            self.live_task = None
        if self.inventory is not None and self.inventory.window.winfo_exists():
            self.inventory.close()
        self.inventory = None
        for window in (self.settings, self.attributes):
            if window is not None and window.window.winfo_exists():
                window.close()
        self.settings = self.attributes = None
        if self.connection is not None:
            self.connection.close()
        self.connection = None
        self.roster = None
        self.live_failed = False
        self.avatar_future = None
        self.photos.clear()
        self.password.set("")
        self.summary.set("")
        self.status.set("Disconnected.")
        self.show_bans(())
        self.search.set("")

    def close(self) -> None:
        if self.ssh_task is not None:
            self.ssh_task.add_done_callback(self.close_ssh_result)
        self.disconnect()
        self.io.shutdown(wait=False, cancel_futures=True)
        self.window.destroy()

    @staticmethod
    def close_ssh_result(task: Future[tuple[BridgeConnection, OperatorRoster]]) -> None:
        try:
            connection, _ = task.result()
        except (BridgeError, SSHError, CancelledError):
            return
        connection.close()

    def selected_player(self) -> OperatorPlayer | None:
        selected = self.table.selection()
        return self.visible.get(selected[0]) if selected else None

    def selected_ban(self) -> OperatorBan | None:
        selected = self.ban_table.selection()
        return self.bans.get(selected[0]) if selected else None

    def can_moderate(self) -> bool:
        return bool(self.roster and self.roster.moderation)

    def copy_uuid(self) -> None:
        if (player := self.selected_player()) is not None:
            self.copy_text(player.uuid)
            self.status.set(f"Copied UUID for {player.name}.")

    def update_controls(self) -> None:
        connected = self.connection is not None
        editing = not connected and not self.busy
        selected = self.selected_player() is not None
        inventory_enabled = bool(self.roster and self.roster.inventory_read)
        for widget in (self.password_entry, self.show_check, self.ssh_button):
            widget.configure(state="normal" if editing else "disabled")
        for widget, enabled in (
            (self.disconnect_button, connected and not self.busy),
            (self.search_entry, connected),
            (self.copy_button, selected),
            (self.inventory_button, selected and inventory_enabled and not self.busy),
            (self.settings_button, connected and bool(self.roster and self.roster.server_settings) and not self.busy),
            (self.unban_button, self.selected_ban() is not None and self.can_moderate()
             and not self.busy and not self.live_failed),
        ):
            widget.configure(state="normal" if enabled else "disabled")

    def reset_page(self, *_args) -> None:
        self.page = 0
        self.render()

    def move_page(self, delta: int) -> None:
        self.page += delta
        self.render()

    def render(self) -> None:
        term = self.search.get().strip().casefold()
        players = self.roster.players if self.roster is not None else ()
        matches = [player for player in players if term in player.name.casefold() or term in player.uuid]
        pages = (len(matches) + PAGE_SIZE - 1) // PAGE_SIZE
        self.page = max(0, min(self.page, pages - 1))
        self.page_status.set(f"{self.page + 1} / {pages}" if pages else "")
        self.prev_button.configure(state="normal" if self.page > 0 else "disabled")
        self.next_button.configure(state="normal" if self.page + 1 < pages else "disabled")
        offset = self.page * PAGE_SIZE
        current = {player.uuid: player for player in matches[offset:offset + PAGE_SIZE]}
        removed = self.visible.keys() - current.keys()
        if removed:
            self.table.delete(*removed)
            for uuid in removed:
                self.row_photos.pop(uuid, None)
        for index, player in enumerate(current.values()):
            image = self.photos.get(player.texture) or self.fallback
            self.row_photos[player.uuid] = image
            values = (player.name, player.uuid, player.ping, player.mode.title() if player.mode else "—")
            tags = ("alternate",) if index % 2 else ()
            if self.table.exists(player.uuid):
                self.table.item(player.uuid, image=image, values=values, tags=tags)
            else:
                self.table.insert("", "end", iid=player.uuid, image=image, values=values, tags=tags)
        if tuple(current) != tuple(self.visible):
            self.table.set_children("", *current)
        self.visible = current
        self.update_controls()
        self.request_avatars()

    def request_avatars(self) -> None:
        if self.avatar_future is not None:
            return
        textures = tuple(dict.fromkeys(
            player.texture for player in self.visible.values() if player.texture and player.texture not in self.photos
        ))
        if textures:
            self.avatar_future = self.io.submit(fetch_heads, textures)
            when_finished(self.window, self.avatar_future, self.finish_avatars)

    def finish_avatars(self, task: Future[dict[str, Image.Image | None]]) -> None:
        if task is not self.avatar_future:
            return
        self.avatar_future = None
        for texture, image in task.result().items():
            photo = ImageTk.PhotoImage(image, master=self.window) if image is not None else None
            self.photos[texture] = photo
        while len(self.photos) > 256:
            del self.photos[next(iter(self.photos))]
        for uuid, player in self.visible.items():
            image = self.photos.get(player.texture) or self.fallback
            self.row_photos[uuid] = image
            self.table.item(uuid, image=image)
        self.request_avatars()

    def player_menu(self, event: tk.Event) -> None:
        uuid = self.table.identify_row(event.y)
        player = self.visible.get(uuid)
        if player is None:
            return
        self.table.selection_set(uuid)
        menu = self.player_actions
        menu.delete(0, "end")
        menu.add_command(label="Open Inventory…", command=self.view_inventory,
                         state="normal" if self.roster and self.roster.inventory_read and not self.busy else "disabled")
        menu.add_command(label="Copy UUID", command=self.copy_uuid)
        menu.add_separator()
        moderation_state = "normal" if self.can_moderate() and not self.busy and not self.live_failed else "disabled"
        menu.add_command(label="Kick", command=lambda: self.moderate("kick", player), state=moderation_state)
        menu.add_command(label="Ban", command=lambda: self.moderate("ban", player), state=moderation_state)
        management_state = "normal" if self.can_manage() else "disabled"
        self.mode_actions.delete(0, "end")
        for mode in GAME_MODES:
            self.mode_actions.add_command(label=mode, command=lambda selected=mode: self.manage("gamemode", player, selected))
        menu.add_separator()
        menu.add_cascade(label="Game Mode", menu=self.mode_actions, state=management_state)
        menu.add_command(label="Teleport…", command=lambda: self.manage("teleport", player), state=management_state)
        menu.add_command(label="Heal & Feed", command=lambda: self.manage("heal", player), state=management_state)
        menu.add_command(label="Kill", command=lambda: self.manage("kill", player), state=management_state)
        menu.add_command(label="Unfreeze" if player.frozen else "Freeze", command=lambda: self.manage("freeze", player),
                         state=management_state)
        menu.add_command(label="Attributes…", command=lambda: self.open_attributes(player), state=management_state)
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()

    def ban_menu(self, event: tk.Event) -> None:
        uuid = self.ban_table.identify_row(event.y)
        entry = self.bans.get(uuid)
        if entry is None:
            return
        self.ban_table.selection_set(uuid)
        menu = self.ban_actions
        menu.delete(0, "end")
        menu.add_command(label="Unban", command=lambda: self.moderate("unban", entry),
                         state="normal" if self.can_moderate() and not self.busy and not self.live_failed else "disabled")
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()

    def moderate(self, action: str, player: OperatorPlayer | OperatorBan | None) -> None:
        connection = self.connection
        if connection is None or player is None or not self.can_moderate() or self.busy or self.live_failed:
            return
        self.submit_action(connection, action.title(), player.name, moderate_player, action, player.uuid)

    def can_manage(self) -> bool:
        return bool(self.roster and self.roster.player_management and not self.busy and not self.live_failed)

    def manage(self, action: str, player: OperatorPlayer, mode: str = "") -> None:
        connection, roster = self.connection, self.roster
        if connection is None or roster is None or not self.can_manage():
            return
        if action == "teleport":
            choice = TeleportDialog(self.window, player, roster).result
            if choice is None:
                return
            action, options = choice
            label = "Teleport"
        elif action == "gamemode":
            options = {"mode": mode.upper()}
            label = "Game Mode"
        elif action == "freeze":
            options = {"value": not player.frozen}
            label = "Unfreeze" if player.frozen else "Freeze"
        elif action in ("heal", "kill"):
            options = {}
            label = "Heal & Feed" if action == "heal" else "Kill"
        else:
            return
        if self.connection is connection:
            self.submit_action(connection, label, player.name, manage_player, action, player.uuid, options)

    def submit_action(self, connection: BridgeConnection, label: str, name: str,
                      send: Callable[..., None], *arguments) -> None:
        self.busy = True
        self.status.set(f"Sending {label} for {name}…")
        self.update_controls()
        future = self.io.submit(send, connection, *arguments)
        when_finished(self.window, future, lambda task: self.finish_action(label, name, task))

    def finish_action(self, action: str, name: str, task: Future[None]) -> None:
        self.busy = False
        try:
            task.result()
            self.status.set(f"{action} confirmed for {name}.")
        except (BridgeError, SSHError) as error:
            self.status.set(str(error))
        self.update_controls()
        self.schedule_live(0)

    def remember_exports(self, path: Path) -> None:
        self.exports = path
        try:
            self.icons_setting.parent.mkdir(parents=True, exist_ok=True)
            with atomic_text(self.icons_setting, "utf-8", None) as file:
                file.write(str(path))
        except OSError:
            self.status.set("The icon folder is available for this session.")

    def open_settings(self) -> None:
        if self.connection is None or self.roster is None or not self.roster.server_settings:
            return
        if self.settings is not None and self.settings.window.winfo_exists():
            self.settings.window.lift()
            return
        self.settings = ServerSettingsWindow(self.window, self.io, self.connection)

    def open_attributes(self, player: OperatorPlayer) -> None:
        if self.connection is None or not self.can_manage():
            return
        if self.attributes is not None and self.attributes.window.winfo_exists():
            if self.attributes.player.uuid == player.uuid:
                self.attributes.window.lift()
                return
            self.attributes.close()
        self.attributes = AttributeWindow(self.window, self.io, self.connection, player)

    def view_inventory(self) -> None:
        player = self.selected_player()
        if (self.busy or player is None or self.connection is None
                or self.roster is None or not self.roster.inventory_read):
            return
        if self.inventory is not None and self.inventory.window.winfo_exists():
            if self.inventory.player.uuid == player.uuid:
                self.inventory.window.lift()
                self.inventory.window.focus_set()
                return
            self.inventory.close()
        self.inventory = InventoryWindow(
            self.window, self.io, self.connection, player, writable=self.roster.inventory_write,
            game_directory=self.game_directory, version=self.roster.minecraft,
            exports=self.exports, keep_exports=self.remember_exports,
        )
