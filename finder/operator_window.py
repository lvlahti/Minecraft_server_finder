"""The operator bridge window, using the main app's classic theme."""

from collections.abc import Callable
from concurrent.futures import CancelledError, Future, ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
import tkinter as tk
from tkinter import messagebox, simpledialog, ttk

from PIL import Image, ImageDraw, ImageTk

from . import __version__
from .minecraft import default_game_directory
from .minecraft_window import when_finished
from .operator_actions import GAME_MODES, InventoryPicker, TeleportDialog
from .operator_authme import AuthMeWindow
from .operator_bridge import (
    OFFLINE_PAGE_SIZE,
    BatchResult,
    BridgeConnection,
    BridgeError,
    OfflinePage,
    OfflinePlayer,
    OperatorBan,
    OperatorPlayer,
    OperatorRoster,
    connect_ssh,
    fetch_bans,
    fetch_heads,
    fetch_offline,
    fetch_roster,
    manage_online_players,
    manage_player,
    moderate_player,
)
from .operator_inventory import InventoryWindow
from .operator_settings import AttributeWindow, ServerSettingsPanel
from .operator_ssh import SSHError, SSHHostKeyNeeded, SSHLogin
from .operator_ssh_window import SSHConnectionForm
from .storage import atomic_text

PAGE_SIZE = 40
LIVE_MS = 2000
type LiveView = tuple[OperatorRoster, OfflinePage | tuple[OperatorBan, ...] | None]


def read_live(connection: BridgeConnection, tab: str, offset: int, query: str) -> LiveView:
    roster = fetch_roster(connection)
    if tab == "offline" and roster.offline_players:
        return roster, fetch_offline(connection, offset, query)
    if tab == "bans" and roster.moderation:
        return roster, fetch_bans(connection)
    return roster, None


class OperatorDialog:
    def __init__(self, parent: tk.Tk, trust_file: Path, ssh_defaults: SSHLogin, *, standalone: bool = False,
                 game_directory: Path | None = None) -> None:
        self.window = parent if standalone else tk.Toplevel(parent)
        self.window.title(f"Operator Panel — {__version__}")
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
        self.offline: dict[str, OfflinePlayer] = {}
        self.offline_offset = 0
        self.inventory: InventoryWindow | None = None
        self.teleport_dialog: TeleportDialog | None = None
        self.settings: ServerSettingsPanel | None = None
        self.attributes: AttributeWindow | None = None
        self.authme: AuthMeWindow | None = None
        self.live_timer: str | None = None
        self.live_task: Future[LiveView] | None = None
        self.live_failed = False
        self.busy = False
        self.page = 0
        self.ssh_open = True

        self.search = tk.StringVar(self.window)
        self.offline_search = tk.StringVar(self.window)
        self.offline_status = tk.StringVar(self.window, value="Connect to a server to see its offline players.")
        self.summary = tk.StringVar(self.window)
        self.status = tk.StringVar(self.window, value="Choose a saved server or enter its SSH details.")
        self.page_status = tk.StringVar(self.window)
        self.ban_status = tk.StringVar(self.window, value="Connect to a server to see its bans.")

        panel = ttk.Frame(self.window, padding=10)
        panel.pack(fill="both", expand=True)
        panel.columnconfigure(0, weight=1)
        panel.rowconfigure(2, weight=1)
        connection_area = ttk.Frame(panel)
        connection_area.grid(row=0, column=0, sticky="ew")
        connection_area.columnconfigure(0, weight=1)
        self.ssh_header = ttk.Button(connection_area, text="▾ SSH Connection",
                                     command=lambda: self.show_ssh_form(not self.ssh_open))
        self.ssh_header.grid(row=0, column=0, sticky="w")
        settings = self.ssh_form = ttk.Frame(connection_area, padding=8, relief="groove", borderwidth=2)
        settings.grid(row=1, column=0, sticky="ew", pady=(5, 0))
        self.ssh_setup = SSHConnectionForm(
            settings, trust_file.with_name("operator-servers.json"), ssh_defaults, self.status,
            self.start_ssh, self.disconnect,
        )

        ttk.Label(panel, textvariable=self.summary, anchor="w").grid(row=1, column=0, sticky="ew", pady=(7, 0))
        self.tabs = ttk.Notebook(panel)
        self.tabs.grid(row=2, column=0, sticky="nsew", pady=(7, 0))
        self.players_tab = ttk.Frame(self.tabs, padding=5)
        self.tabs.add(self.players_tab, text="Players")
        self.server_tab = ttk.Frame(self.tabs, padding=6)
        self.tabs.add(self.server_tab, text="Server")
        self.server_hint = ttk.Label(self.server_tab, text="Connect to a server to view its settings.")
        self.server_hint.pack(anchor="nw", padx=6, pady=6)
        self.player_tabs = ttk.Notebook(self.players_tab)
        self.player_tabs.pack(fill="both", expand=True)
        players = self.online_tab = ttk.Frame(self.player_tabs, padding=6)
        players.columnconfigure(0, weight=1)
        players.rowconfigure(1, weight=1)
        self.player_tabs.add(players, text="Online")
        self.offline_tab = ttk.Frame(self.player_tabs, padding=6)
        self.player_tabs.add(self.offline_tab, text="Offline")
        self.bans_tab = ttk.Frame(self.player_tabs, padding=6)
        self.player_tabs.add(self.bans_tab, text="Bans")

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
        self.create_offline_tab()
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
        self.offline_actions = tk.Menu(self.window, tearoff=False)
        self.table.bind("<<TreeviewSelect>>", lambda _event: self.update_controls())
        self.table.bind("<<Copy>>", lambda _event: self.copy_uuid())
        self.table.bind("<Button-3>", self.player_menu)
        self.tabs.bind("<<NotebookTabChanged>>", lambda _event: self.schedule_live(0))
        self.player_tabs.bind("<<NotebookTabChanged>>", lambda _event: self.schedule_live(0))
        self.tabs.bind("<Button-3>", self.group_menu)
        self.search.trace_add("write", self.reset_page)
        self.offline_search.trace_add("write", self.reset_offline_page)
        self.show_offline(None)
        self.render()
        if self.ssh_setup.remember.get():
            self.ssh_setup.connect_button.focus_set()
        else:
            self.ssh_setup.host_entry.focus_set()

    def show_ssh_form(self, opened: bool) -> None:
        self.ssh_open = opened
        self.ssh_header.configure(text="▾ SSH Connection" if opened else "▸ SSH Connection")
        if opened:
            self.ssh_form.grid()
        else:
            self.ssh_form.grid_remove()
            self.player_tabs.focus_set()

    def create_offline_tab(self) -> None:
        self.offline_tab.columnconfigure(0, weight=1)
        self.offline_tab.rowconfigure(1, weight=1)
        search = ttk.Frame(self.offline_tab)
        search.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 5))
        ttk.Label(search, text="Search offline players").pack(side="left", padx=(0, 6))
        self.offline_entry = ttk.Entry(search, textvariable=self.offline_search)
        self.offline_entry.pack(side="left", fill="x", expand=True)
        self.offline_table = ttk.Treeview(self.offline_tab, columns=("name", "uuid"), show="headings",
                                         selectmode="browse", height=9)
        self.offline_table.heading("name", text="Player")
        self.offline_table.column("name", width=200, minwidth=110)
        self.offline_table.heading("uuid", text="UUID")
        self.offline_table.column("uuid", width=310, minwidth=250)
        self.offline_table.grid(row=1, column=0, sticky="nsew")
        bar = ttk.Scrollbar(self.offline_tab, command=self.offline_table.yview)
        bar.grid(row=1, column=1, sticky="ns")
        self.offline_table.configure(yscrollcommand=bar.set)
        pager = ttk.Frame(self.offline_tab)
        pager.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(7, 0))
        ttk.Label(pager, textvariable=self.offline_status).pack(side="left", fill="x", expand=True)
        self.offline_next = ttk.Button(pager, text="Next", command=lambda: self.move_offline_page(1))
        self.offline_next.pack(side="right", padx=(5, 0))
        self.offline_previous = ttk.Button(pager, text="Prev", command=lambda: self.move_offline_page(-1))
        self.offline_previous.pack(side="right")
        self.offline_table.bind("<Button-3>", self.offline_menu)
        self.offline_table.bind("<Double-1>", self.open_clicked_offline_inventory)
        self.offline_table.bind("<<Copy>>", self.copy_offline_uuid)

    def reset_offline_page(self, *_args) -> None:
        self.offline_offset = 0
        self.show_offline(None)
        self.schedule_live(250)

    def move_offline_page(self, delta: int) -> None:
        self.offline_offset += delta * OFFLINE_PAGE_SIZE
        self.show_offline(None)
        self.schedule_live(0)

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

    def copy_text(self, value: str) -> None:
        self.window.clipboard_clear()
        self.window.clipboard_append(value)

    def suggest_ssh_host(self, host: str) -> None:
        if not self.busy and self.connection is None and host and host != self.ssh_setup.host.get():
            self.ssh_defaults = SSHLogin(host=host)
            self.ssh_setup.select_defaults(self.ssh_defaults)

    def start_ssh(self, login: SSHLogin, password: str, remember: bool,
                  approval: SSHHostKeyNeeded | None = None) -> None:
        self.busy = True
        self.status.set(f"Connecting to {login.host_key_name} via SSH…")
        self.update_controls()
        self.ssh_task = self.io.submit(connect_ssh, login, password, self.trust_file, approval)
        when_finished(self.window, self.ssh_task, lambda task: self.finish_ssh(login, password, remember, task))

    def confirm_ssh_key(self, approval: SSHHostKeyNeeded) -> bool:
        current = f"{approval.host}\n{approval.key.get_name()} {approval.fingerprint}"
        if approval.previous is None:
            return messagebox.askyesno(
                "Verify SSH Host Key",
                f"{current}\n\nCompare this fingerprint with your hosting console or a trusted SSH client.\n"
                "Trust this server and connect?",
                default=messagebox.NO, parent=self.window,
            )
        previous = approval.fingerprint_for(approval.previous)
        verified = simpledialog.askstring(
            "SSH Host Key Changed",
            f"{current}\nPreviously saved: {previous}\n\n"
            "Enter the new SHA256 fingerprint from your hosting console or trusted SSH client to update this server.",
            parent=self.window,
        )
        return verified is not None and verified.strip() == approval.fingerprint

    def finish_ssh(self, login: SSHLogin, password: str, remember: bool,
                   task: Future[tuple[BridgeConnection, OperatorRoster]]) -> None:
        self.ssh_task = None
        self.busy = False
        try:
            connection, roster = task.result()
        except SSHHostKeyNeeded as approval:
            if self.confirm_ssh_key(approval):
                self.start_ssh(login, password, remember, approval)
                return
            self.status.set("SSH connection cancelled.")
            self.update_controls()
            return
        except (SSHError, BridgeError) as error:
            self.status.set(str(error))
            self.update_controls()
            return
        self.connection = connection
        self.ssh_defaults = replace(login, secret="")
        issue = self.ssh_setup.remember_success(login, password, remember)
        self.show_roster(roster)
        self.show_ssh_form(False)
        self.status.set(f"Connected via SSH · {issue}" if issue else "Connected via SSH · Live")
        self.schedule_live()

    def schedule_live(self, delay: int = LIVE_MS) -> None:
        if self.connection is None or self.live_task is not None:
            return
        if self.live_timer is not None:
            if delay >= LIVE_MS:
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
        view = self.poll_view()
        self.live_task = self.io.submit(read_live, connection, *view)
        when_finished(self.window, self.live_task, lambda task: self.finish_live(connection, view, task))

    def poll_view(self) -> tuple[str, int, str]:
        if self.tabs.select() == str(self.players_tab):
            player_tab = self.player_tabs.select()
            if player_tab == str(self.offline_tab):
                return "offline", self.offline_offset, self.offline_search.get().strip()[:100]
            if player_tab == str(self.bans_tab):
                return "bans", 0, ""
        return "roster", 0, ""

    def finish_live(self, connection: BridgeConnection, view: tuple[str, int, str], task: Future[LiveView]) -> None:
        if connection is not self.connection:
            return
        self.live_task = None
        try:
            roster, data = task.result()
            self.show_roster(roster)
            if view == self.poll_view() and view[0] == "offline":
                self.show_offline(data if isinstance(data, OfflinePage) else None)
            if isinstance(data, tuple):
                self.show_bans(data)
            if self.live_failed:
                self.status.set("Connected via SSH · Live")
            self.live_failed = False
        except (BridgeError, SSHError) as error:
            self.live_failed = True
            self.status.set(f"{error} Showing the last update.")
        self.update_controls()
        self.schedule_live(LIVE_MS if view == self.poll_view() else 0)

    def show_roster(self, roster: OperatorRoster) -> None:
        changed = roster != self.roster
        self.roster = roster
        detected = ", ".join(f"{name} {version}" for name, version in roster.plugins)
        text = f"{roster.server} · {roster.minecraft} · {len(roster.players):,} / {roster.maximum:,} online"
        self.summary.set(text + (f"\nDetected plugins: {detected}" if detected else ""))
        if not roster.moderation:
            self.show_bans(())
        if self.settings is None and roster.server_settings and self.connection is not None:
            self.server_hint.pack_forget()
            self.settings = ServerSettingsPanel(self.server_tab, self.io, self.connection)
        elif not roster.server_settings:
            self.clear_settings("Server settings are disabled in this server's Bridge.")
        if not roster.offline_players:
            self.show_offline(None)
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

    def show_offline(self, page: OfflinePage | None) -> None:
        current = {player.uuid: player for player in page.players} if page else {}
        if current != self.offline:
            removed = self.offline.keys() - current.keys()
            if removed:
                self.offline_table.delete(*removed)
            for uuid, player in current.items():
                values = (player.name or "Unknown name", uuid)
                if self.offline_table.exists(uuid):
                    self.offline_table.item(uuid, values=values)
                else:
                    self.offline_table.insert("", "end", iid=uuid, values=values)
            self.offline_table.set_children("", *current)
        self.offline = current
        if page is not None:
            self.offline_offset = page.offset
            if page.total:
                self.offline_status.set(f"{page.offset + 1:,}–{page.offset + len(page.players):,} / {page.total:,} offline")
            else:
                self.offline_status.set("No matching offline players.")
        elif self.roster and self.roster.offline_players:
            self.offline_status.set("Reading offline players…")
        elif self.connection is not None:
            self.offline_status.set("Update the server's Bridge to view offline players.")
        else:
            self.offline_status.set("Connect to a server to see its offline players.")
        self.offline_previous.configure(state="normal" if page and page.offset > 0 else "disabled")
        more = page is not None and page.offset + len(page.players) < page.total
        self.offline_next.configure(state="normal" if more else "disabled")

    def disconnect(self) -> None:
        if self.live_timer is not None:
            self.window.after_cancel(self.live_timer)
            self.live_timer = None
        if self.live_task is not None:
            self.live_task.cancel()
            self.live_task = None
        if self.teleport_dialog is not None:
            self.teleport_dialog.close()
            self.teleport_dialog = None
        if self.inventory is not None and self.inventory.window.winfo_exists():
            self.inventory.close()
        self.inventory = None
        for window in (self.attributes, self.authme):
            if window is not None and window.window.winfo_exists():
                window.close()
        self.attributes = self.authme = None
        self.clear_settings("Connect to a server to view its settings.")
        if self.connection is not None:
            self.connection.close()
        self.connection = None
        self.roster = None
        self.live_failed = False
        self.avatar_future = None
        self.photos.clear()
        self.ssh_setup.clear_passwords()
        self.show_ssh_form(True)
        self.summary.set("")
        self.status.set("Disconnected.")
        self.show_bans(())
        self.offline_search.set("")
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
            self.copy_player_uuid(player)

    def copy_offline_uuid(self, _event: tk.Event) -> None:
        selected = self.offline_table.selection()
        if selected and (player := self.offline.get(selected[0])) is not None:
            self.copy_player_uuid(player)

    def copy_player_uuid(self, player: OperatorPlayer | OfflinePlayer) -> None:
        self.copy_text(player.uuid)
        self.status.set(f"Copied UUID for {player.name or player.uuid}.")

    def copy_all_uuids(self) -> None:
        if self.roster and self.roster.players:
            self.copy_text("\n".join(player.uuid for player in self.roster.players))
            self.status.set(f"Copied {len(self.roster.players):,} online player UUIDs.")

    def update_controls(self) -> None:
        connected = self.connection is not None
        selected = self.selected_player() is not None
        inventory_enabled = bool(self.roster and self.roster.inventory_read)
        self.ssh_setup.update_state(connected, self.busy)
        for widget, enabled in (
            (self.search_entry, connected),
            (self.offline_entry, connected and bool(self.roster and self.roster.offline_players)),
            (self.copy_button, selected),
            (self.inventory_button, selected and inventory_enabled and not self.busy),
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
        self.online_menu(event, player)

    def group_menu(self, event: tk.Event) -> None:
        if not self.tabs.identify(event.x, event.y):
            return
        try:
            target = self.tabs.tabs()[self.tabs.index(f"@{event.x},{event.y}")]
        except tk.TclError:
            return
        if target == str(self.players_tab):
            self.online_menu(event)

    def online_menu(self, event: tk.Event, player: OperatorPlayer | None = None) -> None:
        menu = self.player_actions
        menu.delete(0, "end")
        roster = self.roster
        group = player is None
        ready = bool(roster and roster.players and not self.busy and not self.live_failed)
        allowed = not group or bool(roster and roster.bulk_actions)
        inventory_state = "normal" if ready and roster.inventory_read else "disabled"
        if group:
            menu.add_command(label="All online players", state="disabled")
            menu.add_separator()
            menu.add_command(label="Browse Inventories…", command=self.browse_inventories, state=inventory_state)
            menu.add_command(label="Copy UUIDs", command=self.copy_all_uuids, state="normal" if ready else "disabled")
        else:
            menu.add_command(label="Open Inventory…", command=lambda: self.view_inventory(player), state=inventory_state)
            menu.add_command(label="Copy UUID", command=lambda: self.copy_player_uuid(player))
        menu.add_separator()
        moderation_state = "normal" if ready and allowed and self.can_moderate() else "disabled"
        for action in ("kick", "ban"):
            label = action.title() + (" All" if group else "")
            menu.add_command(label=label, command=lambda selected=action: self.menu_moderate(selected, player),
                             state=moderation_state)
        management_state = "normal" if ready and allowed and self.can_manage() else "disabled"
        self.mode_actions.delete(0, "end")
        for mode in GAME_MODES:
            self.mode_actions.add_command(label=mode, command=lambda selected=mode: self.manage("gamemode", player, selected))
        menu.add_separator()
        menu.add_cascade(label="Game Mode", menu=self.mode_actions, state=management_state)
        menu.add_command(label="Teleport…", command=lambda: self.manage("teleport", player), state=management_state)
        menu.add_command(label="Heal & Feed", command=lambda: self.manage("heal", player), state=management_state)
        menu.add_command(label="Kill", command=lambda: self.manage("kill", player), state=management_state)
        freeze_actions = ("Freeze", "Unfreeze") if group else (("Unfreeze",) if player.frozen else ("Freeze",))
        for label in freeze_actions:
            menu.add_command(label=label + (" All" if group else ""),
                             command=lambda selected=label: self.manage(selected.lower(), player), state=management_state)
        menu.add_command(label="Attributes…", command=lambda: self.open_attributes(player), state=management_state)
        if player is not None:
            self.add_authme_command(menu, player)
        self.popup(menu, event)

    def open_clicked_offline_inventory(self, event: tk.Event) -> None:
        player = self.offline.get(self.offline_table.identify_row(event.y))
        if player is not None:
            self.view_inventory(player)

    def offline_menu(self, event: tk.Event) -> None:
        uuid = self.offline_table.identify_row(event.y)
        player = self.offline.get(uuid)
        if player is None:
            return
        self.offline_table.selection_set(uuid)
        menu = self.offline_actions
        menu.delete(0, "end")
        enabled = bool(self.roster and self.roster.offline_inventory and not self.busy)
        menu.add_command(label="View Saved Inventory…", command=lambda: self.view_inventory(player),
                         state="normal" if enabled else "disabled")
        menu.add_command(label="Copy UUID", command=lambda: self.copy_player_uuid(player))
        enabled = self.can_moderate() and not self.busy and not self.live_failed
        menu.add_command(label="Ban", command=lambda: self.moderate("ban", player), state="normal" if enabled else "disabled")
        self.add_authme_command(menu, player)
        self.popup(menu, event)

    def add_authme_command(self, menu: tk.Menu, player: OperatorPlayer | OfflinePlayer) -> None:
        if not player.name or not self.roster or "AuthMe" not in dict(self.roster.plugins):
            return
        menu.add_separator()
        if self.roster.authme_admin:
            enabled = not self.busy and not self.live_failed
            menu.add_command(label="AuthMe…", command=lambda: self.open_authme(player),
                             state="normal" if enabled else "disabled")
        else:
            menu.add_command(label="AuthMe Setup…", command=self.show_authme_setup)

    def show_authme_setup(self) -> None:
        messagebox.showinfo(
            "AuthMe Setup",
            "Set authme-admin: true in plugins/MinecraftFinderBridge/config.yml, then restart Minecraft.\n\n"
            "If the menu still shows AuthMe Setup, check the server log for the Bridge's AuthMe API message.",
            parent=self.window,
        )

    @staticmethod
    def popup(menu: tk.Menu, event: tk.Event) -> None:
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
        self.popup(menu, event)

    def menu_moderate(self, action: str, player: OperatorPlayer | None) -> None:
        if player is not None:
            self.moderate(action, player)
        elif self.can_moderate():
            self.submit_batch(action.title(), action, {})

    def moderate(self, action: str, player: OperatorPlayer | OfflinePlayer | OperatorBan | None) -> None:
        connection = self.connection
        if connection is None or player is None or not self.can_moderate() or self.busy or self.live_failed:
            return
        self.submit_action(connection, action.title(), player.name or player.uuid, moderate_player, action, player.uuid)

    def can_manage(self) -> bool:
        return bool(self.roster and self.roster.player_management and not self.busy and not self.live_failed)

    def manage(self, action: str, player: OperatorPlayer | None, mode: str = "") -> None:
        connection, roster = self.connection, self.roster
        if connection is None or roster is None or not self.can_manage():
            return
        if action == "teleport":
            self.open_teleport(connection, player, roster)
            return
        elif action == "gamemode":
            options = {"mode": mode.upper()}
            label = "Game Mode"
        elif action in ("freeze", "unfreeze"):
            options = {"value": action == "freeze"}
            label, action = action.title(), "freeze"
        elif action in ("heal", "kill"):
            options = {}
            label = "Heal & Feed" if action == "heal" else "Kill"
        else:
            return
        self.send_game_action(connection, label, action, player, options)

    def open_teleport(self, connection: BridgeConnection, player: OperatorPlayer | None, roster: OperatorRoster) -> None:
        active = self.teleport_dialog
        if active is not None and not active.closed:
            if active.player_id == (player.uuid if player else None):
                active.window.lift()
                active.window.focus_set()
                return
            active.close()
        self.teleport_dialog = TeleportDialog(
            self.window, player, roster,
            lambda action, options: self.send_game_action(connection, "Teleport", action, player, options),
        )

    def send_game_action(self, connection: BridgeConnection, label: str, action: str,
                         player: OperatorPlayer | None, options: dict) -> bool:
        if self.connection is not connection or not self.can_manage():
            return False
        if player is None:
            if self.roster is None or not self.roster.bulk_actions:
                return False
            self.submit_batch(label, action, options)
        else:
            self.submit_action(connection, label, player.name, manage_player, action, player.uuid, options)
        return True

    def submit_batch(self, label: str, action: str, options: dict) -> None:
        connection, roster = self.connection, self.roster
        if connection is None or not (roster and roster.bulk_actions) or self.busy or self.live_failed:
            return
        self.busy = True
        self.status.set(f"{label} · All online players…")
        self.update_controls()
        task = self.io.submit(manage_online_players, connection, action, options)
        when_finished(self.window, task, lambda done: self.finish_batch(label, done))

    def finish_batch(self, label: str, task: Future[BatchResult]) -> None:
        self.busy = False
        try:
            self.status.set(task.result().summary(label))
        except (BridgeError, SSHError) as error:
            self.status.set(str(error))
        self.update_controls()
        self.schedule_live(0)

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

    def clear_settings(self, message: str) -> None:
        if self.settings is not None and self.settings.window.winfo_exists():
            self.settings.close()
        self.settings = None
        self.server_hint.configure(text=message)
        self.server_hint.pack(anchor="nw", padx=6, pady=6)

    def open_attributes(self, player: OperatorPlayer | None) -> None:
        if self.connection is None or not self.can_manage():
            return
        if player is None and not (self.roster and self.roster.bulk_actions and self.roster.players):
            return
        if self.attributes is not None and self.attributes.window.winfo_exists():
            previous = self.attributes.player
            if previous == player or (previous is not None and player is not None and previous.uuid == player.uuid):
                self.attributes.window.lift()
                return
            self.attributes.close()
        self.attributes = AttributeWindow(self.window, self.io, self.connection, player)

    def open_authme(self, player: OperatorPlayer | OfflinePlayer) -> None:
        if self.connection is None or not (self.roster and self.roster.authme_admin) or self.busy or self.live_failed:
            return
        if self.authme is not None and self.authme.window.winfo_exists():
            if self.authme.player.uuid == player.uuid:
                self.authme.window.lift()
                return
            self.authme.close()
        self.authme = AuthMeWindow(self.window, self.io, self.connection, player)

    def browse_inventories(self) -> None:
        connection, roster = self.connection, self.roster
        if connection is None or not (roster and roster.inventory_read and roster.players) or self.busy:
            return
        player = InventoryPicker(self.window, roster.players).result
        if player is not None and self.connection is connection:
            self.view_inventory(player)

    def view_inventory(self, player: OperatorPlayer | OfflinePlayer | None = None) -> None:
        player = player or self.selected_player()
        if self.busy or player is None or self.connection is None or self.roster is None:
            return
        offline = isinstance(player, OfflinePlayer)
        if not (self.roster.offline_inventory if offline else self.roster.inventory_read):
            return
        if self.inventory is not None and self.inventory.window.winfo_exists():
            if self.inventory.player.uuid == player.uuid and self.inventory.offline == offline:
                self.inventory.window.lift()
                self.inventory.window.focus_set()
                return
            self.inventory.close()
        self.inventory = InventoryWindow(
            self.window, self.io, self.connection, player, writable=self.roster.inventory_write,
            game_directory=self.game_directory, version=self.roster.minecraft,
            exports=self.exports, keep_exports=self.remember_exports, trash=self.roster.inventory_trash,
        )
