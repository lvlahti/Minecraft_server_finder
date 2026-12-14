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
from .operator_actions import ActionDialog, GAME_MODES, InventoryPicker, TeleportDialog, ban_dialog, duration_dialog, kick_dialog
from .operator_authme import AuthMeWindow
from .operator_bridge import (
    OFFLINE_PAGE_SIZE,
    BatchResult,
    BridgeConnection,
    BridgeError,
    BridgeLoginError,
    OfflinePage,
    OfflinePlayer,
    OperatorBan,
    OperatorPlayer,
    OperatorRoster,
    ban_options,
    connect_ssh,
    fetch_bans,
    request_json,
    fetch_heads,
    fetch_offline,
    fetch_roster,
    manage_online_players,
    manage_player,
    moderate_player,
)
from .operator_inventory import InventoryWindow
from .operator_dimensions import DimensionDialog
from .operator_give_item import GiveItemDialog
from .item_studio import ItemStudio
from .operator_effects import EffectsDialog
from .item_icons import ItemIcons
from .operator_health import ServerHealthPanel
from .operator_login_teleport import LoginTeleportDialog
from .operator_players_table import OnlinePlayersTable
from .operator_plugins import PluginsPanel
from .operator_profile import ServerProfileCard
from .operator_role import RoleWindow
from .operator_map import OperatorMap
from .operator_mobs import MobsPanel
from .operator_rules import PvpRulesPanel
from .operator_search import open_search
from .operator_settings import AttributeWindow, ServerSettingsPanel
from .operator_ssh import SSHError, SSHHostKeyNeeded, SSHLogin, SSHSessionLost
from .operator_ssh_window import SSHConnectionForm
from .operator_tools import (
    EssentialsLocations, JailedPlayer, NamedLocation, archive_profile, ban_timing, essentials_locations,
    jailed_players, player_details, player_homes, remaining_time,
)
from .operator_world import HomesWindow, add_scrollbars
from .storage import atomic_text
from .theme import DirtWorkspace, FACE, ROW_ALT, TEXT, glass_panel, launcher_background, pixel_size, refresh_mc_button, toggle_fullscreen
from .ui_icons import pixel_icon
from .update_window import show_updates

PAGE_SIZE = 40
LIVE_MS = 2000
PLAYER_DETAILS = (("remaining", "Time Left", 94), ("last_login", "Last Login", 127),
                  ("role", "Role", 90), ("playtime", "Playtime", 90))
type LiveView = tuple[OperatorRoster, OfflinePage | tuple[OperatorBan, ...] | None]


def read_live(connection: BridgeConnection, tab: str, offset: int, query: str, archived: bool = False) -> LiveView:
    roster = fetch_roster(connection)
    if tab == "offline" and roster.offline_players:
        return roster, fetch_offline(connection, offset, query, archived and roster.offline_archive)
    if tab == "bans" and roster.moderation:
        return roster, fetch_bans(connection)
    return roster, None


class OperatorDialog:
    def __init__(self, parent: tk.Tk, trust_file: Path, ssh_defaults: SSHLogin, *, standalone: bool = False,
                 game_directory: Path | None = None) -> None:
        self.window = parent if standalone else tk.Toplevel(parent)
        self.window.configure(background=FACE)
        self.window.title(f"Operator Panel — {__version__}")
        if not standalone:
            self.window.transient(parent)
        self.window.minsize(720, 430)
        screen_width, screen_height = self.window.winfo_screenwidth(), self.window.winfo_screenheight()
        width = min(pixel_size(self.window, 1120), screen_width - 32)
        height = min(pixel_size(self.window, 715), screen_height - 98)
        self.window.geometry(f"{width}x{height}+{(screen_width - width) // 2}+{(screen_height - height) // 2}")
        self.window.protocol("WM_DELETE_WINDOW", self.close)
        self.window.bind("<F11>", self.fullscreen_key)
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
        self.give_item_dialog: GiveItemDialog | None = None
        self.teleport_dialog: TeleportDialog | None = None
        self.action_dialog: ActionDialog | None = None
        self.homes: HomesWindow | None = None
        self.settings: ServerSettingsPanel | None = None
        self.plugins: PluginsPanel | None = None
        self.attributes: AttributeWindow | None = None
        self.authme: AuthMeWindow | None = None
        self.role_window: RoleWindow | None = None
        self.live_timer: str | None = None
        self.live_task: Future[LiveView] | None = None
        self.live_failed = False
        self.busy = False
        self.page = 0
        self.ssh_open = True

        self.search = tk.StringVar(self.window)
        self.offline_search = tk.StringVar(self.window)
        self.archived = tk.BooleanVar(self.window)
        self.offline_status = tk.StringVar(self.window, value="Connect to a server to see its offline players.")
        self.summary = tk.StringVar(self.window)
        self.status = tk.StringVar(self.window, value="Choose a saved server or enter its SSH details.")
        self.page_status = tk.StringVar(self.window)
        self.ban_status = tk.StringVar(self.window, value="Connect to a server to see its bans.")

        shell = DirtWorkspace(self.window, inset=14)
        shell.pack(fill="both", expand=True)
        panel = shell.content
        panel.columnconfigure(0, weight=1)
        panel.rowconfigure(3, weight=1)
        titlebar = tk.Canvas(panel, height=pixel_size(panel, 50), highlightthickness=0, background=FACE)
        titlebar.grid(row=0, column=0, sticky="ew")
        header_background = titlebar.create_image(0, 0, anchor="nw")
        titlebar.create_text(pixel_size(panel, 12), pixel_size(panel, 25), anchor="w",
                             text="Operator Panel", fill=TEXT,
                             font=ttk.Style(panel).lookup("Title.TLabel", "font"))
        connection_area = self.connection_area = ttk.Frame(panel)
        connection_area.grid(row=1, column=0, sticky="ew")
        connection_area.columnconfigure(0, weight=1)
        self.ssh_header = ttk.Button(titlebar, text="▾ SSH Connection",
                                     image=pixel_icon(titlebar, "connection"), compound="left",
                                     command=lambda: self.show_ssh_form(not self.ssh_open))
        ssh_control = titlebar.create_window(0, 0, window=self.ssh_header, anchor="e")

        def redraw_titlebar(event: tk.Event) -> None:
            background = launcher_background(None, (event.width, event.height), tile=shell.tile)
            titlebar.glass_photo = ImageTk.PhotoImage(glass_panel(background, pixel_size(panel, 3)), master=titlebar)
            titlebar.itemconfigure(header_background, image=titlebar.glass_photo)
            titlebar.coords(ssh_control, event.width - pixel_size(panel, 12), event.height // 2)

        titlebar.bind("<Configure>", redraw_titlebar)
        settings = self.ssh_form = ttk.Frame(connection_area, padding=8, relief="groove", borderwidth=2)
        settings.grid(row=1, column=0, sticky="ew", pady=(5, 0))
        self.ssh_setup = SSHConnectionForm(
            settings, trust_file.with_name("operator-servers.json"), ssh_defaults, self.status,
            self.start_ssh, self.disconnect,
        )

        heading = self.server_heading = ttk.Frame(panel)
        heading.columnconfigure(0, weight=1)
        strip = tk.Canvas(heading, width=1, height=1, highlightthickness=0, background=FACE)
        strip.grid(row=0, column=0, columnspan=2, sticky="nsew")
        strip_background = strip.create_image(0, 0, anchor="nw")
        inset = pixel_size(panel, 12)
        summary_text = strip.create_text(inset, inset, anchor="nw", fill=TEXT,
                                         font="TkDefaultFont")
        self.profile_card = ServerProfileCard(heading, self.io, self.game_directory)
        profile = self.profile_card.frame
        profile.grid(row=0, column=1, sticky="e", padx=inset, pady=pixel_size(panel, 6))

        def layout_summary(_event=None) -> None:
            width = profile.winfo_x() - 2 * inset
            if width <= 0:
                return
            strip.itemconfigure(summary_text, text=self.summary.get(), width=width)
            bounds = strip.bbox(summary_text)
            if bounds:
                height = bounds[3] + inset
                if int(strip.cget("height")) != height:
                    strip.configure(height=height)

        def redraw_strip(event: tk.Event) -> None:
            background = launcher_background(None, (event.width, event.height), tile=shell.tile)
            strip.glass_photo = ImageTk.PhotoImage(glass_panel(background, pixel_size(panel, 3)), master=strip)
            strip.itemconfigure(strip_background, image=strip.glass_photo)
            layout_summary()

        strip.bind("<Configure>", redraw_strip)
        profile.bind("<Configure>", layout_summary, add="+")
        summary_trace = self.summary.trace_add("write", lambda *_: layout_summary())
        strip.bind("<Destroy>", lambda _event: self.summary.trace_remove("write", summary_trace))
        self.tabs = ttk.Notebook(panel, style="Workspace.TNotebook")
        self.tabs.grid(row=3, column=0, sticky="nsew", pady=(7, 0))
        self.players_tab = ttk.Frame(self.tabs, padding=5)
        self.tabs.add(self.players_tab, text="Players", image=pixel_icon(self.tabs, "players"), compound="left")
        server_page = ttk.Frame(self.tabs, padding=6)
        self.tabs.add(server_page, text="Server", image=pixel_icon(self.tabs, "operator"), compound="left")
        server_pages = ttk.Notebook(server_page)
        self.server_pages = server_pages
        server_pages.pack(fill="both", expand=True)
        self.server_tab = ttk.Frame(server_pages)
        server_pages.add(self.server_tab, text="Settings")
        self.rules = PvpRulesPanel(server_pages, self.io, lambda: self.connection)
        server_pages.add(self.rules, text="Rules")
        self.mobs = MobsPanel(server_pages, self.io, lambda: self.connection,
                              lambda: self.tabs.select() == str(server_page)
                              and server_pages.select() == str(self.mobs))
        server_pages.add(self.mobs, text="Mobs")
        server_pages.bind("<<NotebookTabChanged>>", lambda _event: self.sync_mobs())
        self.server_hint = ttk.Label(self.server_tab, text="Connect to a server to view its settings.")
        self.server_hint.pack(anchor="nw", padx=6, pady=6)
        self.login_destination = None
        self.dimension_dialog = None
        self.server_tools = ttk.Frame(self.server_tab)
        ttk.Button(self.server_tools, text="Teleport after login…", command=self.open_login_destination).pack(side="left")
        ttk.Button(self.server_tools, text="Dimension access…", command=self.open_dimensions).pack(side="left", padx=(5, 0))
        self.map_panel = OperatorMap(self.tabs, self.io, lambda: self.connection, trust_file.with_name("operator-map.sqlite3"))
        self.tabs.add(self.map_panel, text="Map", image=pixel_icon(self.tabs, "map"), compound="left")
        self.health_tab = ttk.Frame(self.tabs)
        self.tabs.add(self.health_tab, text="Health", image=pixel_icon(self.tabs, "health"), compound="left")
        self.health = ServerHealthPanel(self.health_tab, self.io, lambda: self.connection,
                                       lambda: self.tabs.select() == str(self.health_tab))
        self.health.pack(fill="both", expand=True)
        self.plugins_tab = ttk.Frame(self.tabs, padding=6)
        self.tabs.add(self.plugins_tab, text="Plugins", image=pixel_icon(self.tabs, "plugins"), compound="left")
        self.plugins_hint = ttk.Label(self.plugins_tab, text="Connect to a server to view its plugins.")
        self.plugins_hint.pack(anchor="nw", padx=6, pady=6)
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

        fallback = Image.new("RGBA", (20, 20), "#2B2B2B")
        draw = ImageDraw.Draw(fallback)
        draw.rectangle((4, 3, 15, 15), fill="#4E4E4E", outline="#1A1A1A", width=2)
        draw.rectangle((7, 8, 8, 9), fill="#E0E0E0")
        draw.rectangle((11, 8, 12, 9), fill="#E0E0E0")
        draw.line((8, 12, 11, 12), fill="#A0A0A0")
        self.fallback = ImageTk.PhotoImage(fallback, master=self.window)

        self.players_table = OnlinePlayersTable(
            players,
            self.game_directory,
            self.fallback,
            on_action=self.handle_player_icon_action,
            on_select=lambda _player: self.update_controls(),
            on_role=self.open_role,
            on_menu=self.online_menu,
        )
        self.players_table.grid(row=1, column=0, sticky="nsew")
        self.search_dialog = None

        controls = ttk.Frame(players)
        controls.grid(row=2, column=0, sticky="ew", pady=(7, 0))
        self.copy_button = ttk.Button(controls, text="Copy UUID", command=self.copy_uuid)
        self.copy_button.pack(side="left")
        self.inventory_button = ttk.Button(controls, text="Open Inventory…", command=self.view_inventory,
                                           image=pixel_icon(controls, "inventory"), compound="left")
        self.inventory_button.pack(side="left", padx=(5, 0))
        self.next_button = ttk.Button(controls, text="Next", command=lambda: self.move_page(1))
        self.next_button.pack(side="right", padx=5)
        ttk.Label(controls, textvariable=self.page_status, width=13, anchor="center").pack(side="right")
        self.prev_button = ttk.Button(controls, text="Prev", command=lambda: self.move_page(-1))
        self.prev_button.pack(side="right")
        footer = ttk.Frame(panel)
        footer.grid(row=4, column=0, sticky="ew", pady=(6, 0))
        ttk.Button(footer, text="Close", command=self.close).pack(side="right", padx=(5, 0))
        ttk.Button(footer, text="Find Tool… (Ctrl+K)", command=self.find_tool).pack(side="right", padx=(5, 0))
        self.window.bind("<Control-k>", self.find_tool, add="+")
        if standalone:
            ttk.Button(footer, text="Automatic Update…", image=pixel_icon(footer, "refresh"), compound="left",
                       command=lambda: show_updates(
                self.window, self.close, self.update_restart_blocker)).pack(side="right", padx=(5, 0))
        ttk.Label(footer, textvariable=self.status, wraplength=560).pack(side="left", fill="x", expand=True)
        self.create_offline_tab()
        self.create_bans_tab()

        self.player_actions = tk.Menu(self.window, tearoff=False)
        self.mode_actions = tk.Menu(self.player_actions, tearoff=False)
        self.ban_actions = tk.Menu(self.window, tearoff=False)
        self.offline_actions = tk.Menu(self.window, tearoff=False)
        self.tabs.bind("<<NotebookTabChanged>>", lambda _event: self.schedule_live(0))
        self.tabs.bind("<<NotebookTabChanged>>", lambda _event: self.health.refresh(), add="+")
        self.tabs.bind("<<NotebookTabChanged>>", lambda _event: self.sync_mobs(), add="+")
        self.player_tabs.bind("<<NotebookTabChanged>>", lambda _event: self.schedule_live(0))
        self.tabs.bind("<Button-3>", self.group_menu)
        self.search.trace_add("write", self.reset_page)
        self.offline_search.trace_add("write", self.reset_offline_page)
        self.show_offline(None)
        self.render()
        if self.ssh_setup.selected():
            self.ssh_setup.password_entry.focus_set()
        else:
            self.ssh_setup.host_entry.focus_set()

    def fullscreen_key(self, _event):
        if self.tabs.select() == str(self.map_panel):
            return self.map_panel.toggle_map()
        return toggle_fullscreen(self.window)

    def find_tool(self, _event=None):
        if self.map_panel.fullscreen:
            self.map_panel.toggle_map()
        if self.search_dialog and self.search_dialog.winfo_exists():
            self.search_dialog.lift()
            self.search_dialog.focus_set()
            return "break"
        roster = self.roster if self.connection else None
        connection_required = "" if roster else "Connect to a server first."
        settings_required = connection_required or ("" if self.settings else "Enable server-settings in Bridge.")
        startup_required = settings_required or ("" if self.settings.snapshot and
                            self.settings.snapshot.startup_properties else "Wait for settings or update Bridge.")

        def server(page, action=lambda: None):
            self.tabs.select(self.server_pages.master)
            self.server_pages.select(page)
            action()

        def players(page, entry=None):
            self.tabs.select(self.players_tab)
            self.player_tabs.select(page)
            if entry:
                entry.focus_set()

        entries = [
            ("Online Players", "بازیکن بازیکنان پلیر آنلاین player", lambda: players(self.online_tab, self.search_entry), connection_required),
            ("Offline Players", "بازیکن بازیکنان پلیر آفلاین player", lambda: players(self.offline_tab, self.offline_entry),
             connection_required or ("" if roster.offline_players else "Update Bridge for offline players.")),
            ("Bans", "بن رفع unban", lambda: players(self.bans_tab), connection_required),
            ("Whitelist", "وایت لیست سفید allowlist", lambda: server(self.server_tab, self.settings.whitelist_check.focus_set), settings_required),
            ("Spawn Protection", "spawn-protection محافظت اسپاون اسپان", lambda: server(self.server_tab,
             lambda: self.settings.edit_startup_properties("spawn-protection")), startup_required),
            ("Server Properties", "server.properties تنظیمات سرور max-players view-distance render چانک ظرفیت",
             lambda: server(self.server_tab, self.settings.edit_startup_properties), startup_required),
            ("Set Spawn", "اسپاون اسپان نقطه شروع", lambda: server(self.server_tab, self.settings.spawn_button.invoke), settings_required),
            ("Teleport After Login", "تلپورت ورود", lambda: server(self.server_tab, self.open_login_destination), settings_required),
            ("Dimension Access", "دیمنشن ندر اندر", lambda: server(self.server_tab, self.open_dimensions), connection_required),
            ("Mob Settings", "ماب موجودات spawn", lambda: server(self.mobs), settings_required),
            ("Server Rules", "قانون قوانین پی وی پی pvp", lambda: server(self.rules), connection_required),
            ("Live Map", "نقشه مپ", lambda: self.tabs.select(self.map_panel), connection_required),
            ("Server Health", "سلامت عملکرد tps لگ", lambda: self.tabs.select(self.health_tab), connection_required),
            ("Plugins", "پلاگین افزونه", lambda: self.tabs.select(self.plugins_tab), connection_required),
        ]
        if self.plugins:
            entries.extend(self.plugins.search_destinations(lambda: self.tabs.select(self.plugins_tab)))
        self.search_dialog = open_search(self.window, entries)
        return "break"

    def show_ssh_form(self, opened: bool) -> None:
        self.ssh_open = opened
        self.ssh_header.configure(text="▾ SSH Connection" if opened else "▸ SSH Connection")
        refresh_mc_button(self.ssh_header)
        if opened:
            self.connection_area.grid()
            self.ssh_form.grid()
        else:
            self.ssh_form.grid_remove()
            self.connection_area.grid_remove()
            self.player_tabs.focus_set()

    def group_menu(self, event: tk.Event) -> None:
        if not self.tabs.identify(event.x, event.y):
            return
        try:
            target = self.tabs.tabs()[self.tabs.index(f"@{event.x},{event.y}")]
        except tk.TclError:
            return
        if target == str(self.players_tab):
            self.online_menu(event, None)

    def create_offline_tab(self) -> None:
        self.offline_tab.columnconfigure(0, weight=1)
        self.offline_tab.rowconfigure(1, weight=1)
        search = ttk.Frame(self.offline_tab)
        search.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 5))
        ttk.Label(search, text="Search offline players").pack(side="left", padx=(0, 6))
        self.offline_entry = ttk.Entry(search, textvariable=self.offline_search)
        self.offline_entry.pack(side="left", fill="x", expand=True)
        self.archived_check = ttk.Checkbutton(search, text="Archived", variable=self.archived,
                                              command=self.reset_offline_page)
        self.archived_check.pack(side="right", padx=(8, 0))
        actions = (("inventory", "Inventory", 100), ("ban", "Ban", 85), ("jail", "Jail", 85))
        columns = ("name", *(key for key, _, _ in actions), "uuid", *(key for key, _, _ in PLAYER_DETAILS))
        self.offline_table = ttk.Treeview(self.offline_tab, columns=columns, show="headings",
                                         selectmode="extended", height=9)
        for key, label, width in (("name", "Player", 140), *actions, ("uuid", "UUID", 242), *PLAYER_DETAILS):
            self.offline_table.heading(key, text=label)
            self.offline_table.column(key, width=width, minwidth=width, stretch=key == "name")
        self.offline_table.grid(row=1, column=0, sticky="nsew")
        add_scrollbars(self.offline_tab, self.offline_table, 1, horizontal=True)
        pager = ttk.Frame(self.offline_tab)
        pager.grid(row=3, column=0, columnspan=2, sticky="ew", pady=(7, 0))
        self.offline_inventory_action = ttk.Button(pager, text="Inventory", command=lambda: self.offline_action("inventory"))
        self.offline_ban_action = ttk.Button(pager, text="Ban", command=lambda: self.offline_action("ban"))
        self.offline_jail_action = ttk.Button(pager, text="Jail", command=lambda: self.offline_action("jail"))
        self.offline_archive_action = ttk.Button(pager, text="Remove from Offline", command=self.change_selected_offline)
        for button in (self.offline_inventory_action, self.offline_ban_action,
                       self.offline_jail_action, self.offline_archive_action):
            button.pack(side="left", padx=(0, 5))
        ttk.Label(pager, textvariable=self.offline_status).pack(side="left", fill="x", expand=True)
        self.offline_next = ttk.Button(pager, text="Next", command=lambda: self.move_offline_page(1))
        self.offline_next.pack(side="right", padx=(5, 0))
        self.offline_previous = ttk.Button(pager, text="Prev", command=lambda: self.move_offline_page(-1))
        self.offline_previous.pack(side="right")
        self.offline_table.bind("<Button-3>", self.offline_menu)
        self.offline_table.bind("<Double-1>", self.open_clicked_offline_inventory)
        self.offline_table.bind("<ButtonRelease-1>", self.offline_role_cell)
        self.offline_table.bind("<<TreeviewSelect>>", lambda _event: self.update_offline_actions())
        self.offline_table.tag_configure("restricted", foreground="#E0B422")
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
        self.ban_table = ttk.Treeview(self.bans_tab, columns=("name", "uuid", "reason", "type", "remaining"),
                                      show="headings", selectmode="browse", height=9)
        for column, label, width in (("name", "Player", 120), ("uuid", "UUID", 238),
                                      ("reason", "Reason", 155), ("type", "Type", 85), ("remaining", "Remaining", 110)):
            self.ban_table.heading(column, text=label)
            self.ban_table.column(column, width=width, minwidth=70)
        self.ban_table.grid(row=1, column=0, sticky="nsew")
        add_scrollbars(self.bans_tab, self.ban_table, 1, horizontal=True)
        self.unban_button = ttk.Button(self.bans_tab, text="Unban",
                                       command=lambda: self.moderate("unban", self.selected_ban()))
        self.unban_button.grid(row=3, column=0, sticky="w", pady=(7, 0))
        self.ban_table.bind("<<TreeviewSelect>>", lambda _event: self.update_controls())
        self.ban_table.bind("<Button-3>", self.ban_menu)

    def copy_text(self, value: str) -> None:
        self.window.clipboard_clear()
        self.window.clipboard_append(value)

    def suggest_ssh_host(self, host: str) -> None:
        if not self.busy and self.connection is None and host and host != self.ssh_setup.host.get():
            self.ssh_defaults = SSHLogin(host=host)
            self.ssh_setup.select_defaults(self.ssh_defaults)

    def start_ssh(self, login: SSHLogin, password: str,
                  approval: SSHHostKeyNeeded | None = None) -> None:
        self.busy = True
        self.status.set(f"Connecting to {login.host_key_name} via SSH…")
        self.update_controls()
        self.ssh_task = self.io.submit(connect_ssh, login, password, self.trust_file, approval)
        when_finished(self.window, self.ssh_task, lambda task: self.finish_ssh(login, password, task))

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

    def finish_ssh(self, login: SSHLogin, password: str,
                   task: Future[tuple[BridgeConnection, OperatorRoster]]) -> None:
        self.ssh_task = None
        self.busy = False
        try:
            connection, roster = task.result()
        except SSHHostKeyNeeded as approval:
            if self.confirm_ssh_key(approval):
                self.start_ssh(login, password, approval)
                return
            self.status.set("SSH connection cancelled.")
            self.update_controls()
            return
        except (SSHError, BridgeError) as error:
            issue = self.ssh_setup.remember_success(login) if isinstance(error, BridgeLoginError) else ""
            self.status.set(f"{error} {issue}".strip())
            self.update_controls()
            return
        self.connection = connection
        self.ssh_defaults = replace(login, secret="")
        issue = self.ssh_setup.remember_success(login)
        self.server_heading.grid(row=2, column=0, sticky="ew", pady=(7, 0))
        self.profile_card.connected(connection, roster.server_profile, roster.minecraft)
        self.show_roster(roster)
        self.health.refresh()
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

    def poll_view(self) -> tuple[str, int, str, bool]:
        if self.tabs.select() == str(self.players_tab):
            player_tab = self.player_tabs.select()
            if player_tab == str(self.offline_tab):
                return "offline", self.offline_offset, self.offline_search.get().strip()[:100], self.archived.get()
            if player_tab == str(self.bans_tab):
                return "bans", 0, "", False
        return "roster", 0, "", False

    def finish_live(self, connection: BridgeConnection, view: tuple[str, int, str, bool], task: Future[LiveView]) -> None:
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
        except SSHSessionLost as error:
            self.disconnect()
            self.status.set(f"Disconnected · {error}")
            return
        except (BridgeError, SSHError) as error:
            self.live_failed = True
            self.status.set(f"Live data unavailable · {error} Showing the last update.")
        if self.roster is not None:
            self.profile_card.live(not self.live_failed, len(self.roster.players), self.roster.maximum)
        self.update_controls()
        self.schedule_live(LIVE_MS if view == self.poll_view() else 0)

    def show_map_event(self, event, label):
        self.tabs.select(self.map_panel)
        self.map_panel.focus_event(event, label)

    def show_roster(self, roster: OperatorRoster) -> None:
        changed = roster != self.roster
        self.roster = roster
        self.sync_mobs()
        self.update_map_heads()
        self.rules.sync()
        if self.tabs.select() == str(self.map_panel):
            self.map_panel.sync()
            self.request_avatars()
        detected = ", ".join(f"{name} {version}" for name, version in roster.plugins)
        text = f"{roster.server} · {roster.minecraft} · {len(roster.players):,} / {roster.maximum:,} online"
        self.summary.set(text + (f"\nDetected plugins: {detected}" if detected else ""))
        self.profile_card.live(True, len(roster.players), roster.maximum)
        if not roster.moderation:
            self.show_bans(())
        if self.settings is None and roster.server_settings and self.connection is not None:
            self.server_hint.pack_forget()
            self.server_tools.pack(anchor="w", padx=6, pady=(6, 0))
            self.settings = ServerSettingsPanel(self.server_tab, self.io, self.connection)
        elif not roster.server_settings:
            self.clear_settings("Server settings are disabled in this server's Bridge.")
        if (roster.plugin_controls or roster.entity_controls or roster.luckperms_admin or roster.player_status or roster.config_plugins
                or roster.world_guard or roster.world_edit):
            if self.plugins is None and self.connection is not None:
                self.plugins_hint.pack_forget()
                self.plugins = PluginsPanel(self.plugins_tab, self.io, self.connection, roster, self.disconnect,
                                            self.show_map_event, self.navigate_world_tools, self.refresh_regions)
            elif self.plugins is not None and changed:
                self.plugins.update_roster(roster)
        else:
            self.clear_plugins("No plugin controls are available on this server.")
        if changed:
            self.map_panel.regions.setup(roster.world_guard, self.edit_map_region)
        if not roster.offline_archive and self.archived.get():
            self.archived.set(False)
            self.reset_offline_page()
        if not roster.offline_players:
            self.show_offline(None)
        if changed:
            self.render()
        else:
            self.update_controls()

    def show_bans(self, bans: tuple[OperatorBan, ...]) -> None:
        current = {entry.uuid: entry for entry in bans}
        removed = self.bans.keys() - current.keys()
        if removed:
            self.ban_table.delete(*removed)
        for uuid, entry in current.items():
            values = (entry.name, uuid, entry.reason, *ban_timing(entry))
            if self.ban_table.exists(uuid):
                self.ban_table.item(uuid, values=values)
            else:
                self.ban_table.insert("", "end", iid=uuid, values=values)
        if tuple(current) != tuple(self.bans):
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
                actions = ("—", "—", "—") if self.archived.get() else (
                    "Open" if self.roster and self.roster.offline_inventory else "—",
                    ("Unban" if player.banned else "Ban") if self.can_moderate() else "—",
                    ("Release" if player.jailed else "Jail") if self.roster and self.roster.jail_admin else "—",
                )
                values = (player.name or "Unknown name", *actions, uuid, remaining_time(player), *player_details(player))
                tags = ("restricted",) if player.banned or player.jailed else ()
                if self.offline_table.exists(uuid):
                    self.offline_table.item(uuid, values=values, tags=tags)
                else:
                    self.offline_table.insert("", "end", iid=uuid, values=values, tags=tags)
            self.offline_table.set_children("", *current)
        self.offline = current
        self.update_offline_actions()
        if page is not None:
            self.offline_offset = page.offset
            label = "archived" if self.archived.get() else "offline"
            if page.total:
                self.offline_status.set(f"{page.offset + 1:,}–{page.offset + len(page.players):,} / {page.total:,} {label}")
            else:
                self.offline_status.set(f"No matching {label} players.")
        elif self.roster and self.roster.offline_players:
            self.offline_status.set("Reading offline players…")
        elif self.connection is not None:
            self.offline_status.set("Update the server's Bridge to view offline players.")
        else:
            self.offline_status.set("Connect to a server to see its offline players.")
        self.offline_previous.configure(state="normal" if page and page.offset > 0 else "disabled")
        more = page is not None and page.offset + len(page.players) < page.total
        self.offline_next.configure(state="normal" if more else "disabled")

    def sync_mobs(self) -> None:
        self.mobs.sync(self.roster.worlds if self.roster and self.connection else ())

    def navigate_world_tools(self, world, *, points=None, selection=None, callback=None, preview=None) -> None:
        previous = self.tabs.select()
        self.tabs.select(self.map_panel)
        self.map_panel.sync()

        def return_selection(result):
            if previous in self.tabs.tabs():
                self.tabs.select(previous)
            callback(result)

        self.map_panel.regions.navigate(world, points=points, selection=selection,
                                       callback=return_selection if callback else None, preview=preview)

    def refresh_regions(self) -> None:
        self.map_panel.regions.invalidate(clear=True)
        self.map_panel.draw()
        self.map_panel.schedule(0)

    def edit_map_region(self, world, region) -> None:
        if self.plugins and self.roster.world_guard:
            self.plugins.guard.open(world, (region,))

    def disconnect(self) -> None:
        if self.map_panel.fullscreen:
            self.map_panel.toggle_map()
        self.health.reset()
        if self.live_timer is not None:
            self.window.after_cancel(self.live_timer)
            self.live_timer = None
        if self.live_task is not None:
            self.live_task.cancel()
            self.live_task = None
        if self.give_item_dialog is not None and self.give_item_dialog.window.winfo_exists():
            self.give_item_dialog.close()
        self.give_item_dialog = None
        if self.teleport_dialog is not None:
            self.teleport_dialog.close()
            self.teleport_dialog = None
        for popup in (self.homes, self.action_dialog, self.role_window):
            if popup is not None and popup.window.winfo_exists():
                popup.window.destroy()
        self.homes = self.action_dialog = None
        self.role_window = None
        if self.inventory is not None and self.inventory.window.winfo_exists():
            self.inventory.close()
        self.inventory = None
        for window in (self.attributes, self.authme):
            if window is not None and window.window.winfo_exists():
                window.close()
        self.attributes = self.authme = None
        self.clear_settings("Connect to a server to view its settings.")
        self.clear_plugins("Connect to a server to view its plugins.")
        if self.connection is not None:
            self.connection.close()
        self.connection = None
        self.map_panel.regions.setup(False, None)
        self.sync_mobs()
        self.rules.sync(disconnected=True)
        self.map_panel.sync()
        self.roster = None
        self.profile_card.disconnected()
        self.server_heading.grid_remove()
        self.live_failed = False
        self.avatar_future = None
        self.photos.clear()
        self.map_panel.set_player_heads({})
        self.ssh_setup.clear_passwords()
        self.show_ssh_form(True)
        self.summary.set("")
        self.status.set("Disconnected.")
        self.show_bans(())
        self.show_offline(None)
        self.archived.set(False)
        self.offline_search.set("")
        self.search.set("")

    def update_restart_blocker(self) -> str:
        if self.busy or self.profile_card.pending or (self.inventory is not None and self.inventory.move_task is not None):
            return "Wait for the current operator action to finish before updating."
        return ""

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
        return self.players_table.selected_player()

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

    def selected_offline_players(self) -> tuple[OfflinePlayer, ...]:
        return tuple(self.offline[uuid] for uuid in self.offline_table.selection() if uuid in self.offline)

    def update_offline_actions(self) -> None:
        selected = self.selected_offline_players()
        player = selected[0] if len(selected) == 1 else None
        archived = self.archived.get()
        ready = bool(self.connection and self.roster and not self.busy and not self.live_failed)
        single = bool(player and ready and not archived)
        self.offline_inventory_action.configure(state="normal" if single and self.roster.offline_inventory else "disabled")
        self.offline_ban_action.configure(text="Unban" if player and player.banned else "Ban",
                                          state="normal" if single and self.can_moderate() else "disabled")
        self.offline_jail_action.configure(text="Release" if player and player.jailed else "Jail",
                                           state="normal" if single and self.can_manage() and self.roster.jail_admin else "disabled")
        label = "Restore to Offline" if archived else "Remove from Offline"
        if len(selected) > 1:
            label += f" ({len(selected)})"
        self.offline_archive_action.configure(text=label, state="normal" if selected and ready and
                                              self.can_manage() and self.roster.offline_archive else "disabled")

    def offline_action(self, action: str, player: OfflinePlayer | None = None) -> None:
        if player is None:
            selected = self.selected_offline_players()
            if len(selected) != 1:
                return
            player = selected[0]
        if self.archived.get() or self.busy or self.live_failed:
            return
        if action == "inventory":
            self.view_inventory(player)
        elif action == "ban":
            self.moderate("unban" if player.banned else "ban", player)
        elif action == "jail":
            self.open_offline_jail(player)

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
        self.update_offline_actions()
        for widget, enabled in (
            (self.search_entry, connected),
            (self.offline_entry, connected and bool(self.roster and self.roster.offline_players)),
            (self.archived_check, connected and bool(self.roster and self.roster.offline_archive) and not self.busy),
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

    def _online_action_states(self) -> dict[str, bool]:
        roster = self.roster
        ready = bool(roster and roster.players and not self.busy and not self.live_failed)
        mod = ready and self.can_moderate()
        mgmt = ready and self.can_manage()
        inv = ready and bool(roster and roster.inventory_read)
        jail = mgmt and bool(roster and roster.essentials)
        return {
            "op": mgmt,
            "ban": mod,
            "kick": mod,
            "jail": jail,
            "inventory": inv,
            "teleport": mgmt,
            "give_item": mgmt,
            "effects": mgmt,
            "attribute": mgmt,
        }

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
        page_players = tuple(matches[offset:offset + PAGE_SIZE])
        current = {player.uuid: player for player in page_players}
        for uuid in list(self.row_photos):
            if uuid not in current:
                self.row_photos.pop(uuid, None)
        for player in page_players:
            self.row_photos[player.uuid] = self.photos.get(player.texture) or self.fallback
        self.visible = current
        self.players_table.set_players(page_players, self.row_photos, self._online_action_states())
        self.update_controls()
        self.request_avatars()

    def request_avatars(self) -> None:
        if self.avatar_future is not None:
            return
        players = self.visible.values()
        if self.roster and self.tabs.select() == str(self.map_panel):
            visible_ids = {marker.get("uuid") for marker in self.map_panel.markers if marker["type"] == "player"}
            players = (player for player in self.roster.players if player.uuid in visible_ids)
        textures = tuple(dict.fromkeys(
            player.texture for player in players if player.texture and player.texture not in self.photos
        ))[:64]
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
        self.players_table.update_avatars(self.row_photos)
        self.update_map_heads()

    def update_map_heads(self) -> None:
        if self.roster:
            self.map_panel.set_player_heads({
                player.name.casefold(): self.photos.get(player.texture) or self.fallback
                for player in self.roster.players
            })

    def handle_player_icon_action(
        self, action: str, target: OperatorPlayer | tuple[OperatorPlayer, ...] | None
    ) -> None:
        connection, roster = self.connection, self.roster
        if connection is None or roster is None or self.busy or self.live_failed:
            return
        if action == "op":
            if isinstance(target, OperatorPlayer):
                new_value = not target.op
                label = "Make Operator" if new_value else "Remove Operator"
                self.send_game_action(connection, label, "op", target, {"value": new_value})
            else:
                scope = self._target_label(target)
                if messagebox.askyesno(
                    "Make Operator", f"Grant Operator status to {scope}?", parent=self.window
                ):
                    self.send_game_action(connection, "Make Operator", "op", target, {"value": True})
        elif action in ("ban", "kick"):
            if self.can_moderate():
                if isinstance(target, OperatorPlayer) or (roster.bulk_actions):
                    self.open_moderation(connection, action, target)
        elif action == "jail":
            if self.can_manage() and roster.essentials:
                if isinstance(target, OperatorPlayer) and target.jailed:
                    self.unjail_player(target)
                else:
                    self.open_duration(connection, "jail", target)
        elif action == "inventory":
            if isinstance(target, OperatorPlayer):
                self.view_inventory(target)
            else:
                self.browse_inventories(target if isinstance(target, tuple) else None)
        elif action == "teleport":
            if self.can_manage():
                self.open_teleport(connection, target, roster)
        elif action == "give_item":
            if self.can_manage():
                self.open_give_item(connection, target)
        elif action == "attribute":
            if self.can_manage():
                self.open_attributes(target)
        elif action == "effects" and self.can_manage():
            artwork = ItemIcons(self.game_directory, roster.minecraft, self.exports)
            EffectsDialog(self.window, self.io, connection, artwork, {},
                          lambda effects: bool(effects) and self.send_game_action(
                              connection, "Potion Effects", "effects", target, {"effects": effects}
                          ), on_clear=lambda: self.send_game_action(
                              connection, "Clear All Effects", "clear-effects", target, {}
                          ))

    @staticmethod
    def _target_label(target: OperatorPlayer | tuple[OperatorPlayer, ...] | None) -> str:
        if isinstance(target, OperatorPlayer):
            return target.name or target.uuid
        if isinstance(target, tuple):
            return f"{len(target)} selected players"
        return "All online players"

    def online_menu(
        self, event: tk.Event, player: OperatorPlayer | tuple[OperatorPlayer, ...] | None = None
    ) -> None:
        if player is None:
            player = self.players_table.bulk_target()
        menu = self.player_actions
        menu.delete(0, "end")
        roster = self.roster
        group = not isinstance(player, OperatorPlayer)
        label_suffix = " Selected" if isinstance(player, tuple) else (" All" if player is None else "")
        ready = bool(roster and roster.players and not self.busy and not self.live_failed)
        allowed = not group or bool(roster and roster.bulk_actions)
        inventory_state = "normal" if ready and roster.inventory_read else "disabled"
        if group:
            menu.add_command(label=self._target_label(player), state="disabled")
            menu.add_separator()
            menu.add_command(
                label="Browse Inventories…",
                command=lambda: self.browse_inventories(player if isinstance(player, tuple) else None),
                state=inventory_state,
            )
            menu.add_command(label="Copy UUIDs", command=self.copy_all_uuids, state="normal" if ready else "disabled")
        else:
            menu.add_command(label="Open Inventory…", command=lambda: self.view_inventory(player), state=inventory_state)
            menu.add_command(label="Copy UUID", command=lambda: self.copy_player_uuid(player))
            if self.can_edit_roles():
                menu.add_command(label="Change Role…", command=lambda: self.open_role(player))
        menu.add_separator()
        moderation_state = "normal" if ready and allowed and self.can_moderate() else "disabled"
        for action in ("kick", "ban"):
            label = action.title() + label_suffix + "…"
            menu.add_command(label=label, command=lambda selected=action: self.menu_moderate(selected, player),
                             state=moderation_state)
        management_state = "normal" if ready and allowed and self.can_manage() else "disabled"
        self.mode_actions.delete(0, "end")
        for mode in GAME_MODES:
            self.mode_actions.add_command(label=mode, command=lambda selected=mode: self.manage("gamemode", player, selected))
        menu.add_separator()
        menu.add_cascade(label="Game Mode", menu=self.mode_actions, state=management_state)
        if isinstance(player, OperatorPlayer):
            op_label = "Remove Operator" if player.op else "Make Operator"
            menu.add_command(
                label=op_label,
                command=lambda: self.handle_player_icon_action("op", player),
                state=management_state,
            )
        else:
            menu.add_command(
                label=f"Make{label_suffix} Operator…",
                command=lambda: self.handle_player_icon_action("op", player),
                state=management_state,
            )
        menu.add_command(label="Give Item…", command=lambda: self.manage("give-item", player), state=management_state)
        menu.add_command(label="Teleport…", command=lambda: self.manage("teleport", player), state=management_state)
        menu.add_command(label="Heal & Feed", command=lambda: self.manage("heal", player), state=management_state)
        menu.add_command(label="Kill", command=lambda: self.manage("kill", player), state=management_state)
        if roster and roster.extended_actions:
            menu.add_command(label="Burn…", command=lambda: self.manage("burn", player), state=management_state)
        if roster and roster.essentials:
            menu.add_command(label="Jail…", command=lambda: self.manage("jail", player), state=management_state)
            if isinstance(player, OperatorPlayer) and player.jailed:
                menu.add_command(
                    label="Unjail",
                    command=lambda: self.unjail_player(player),
                    state=management_state,
                )
            if isinstance(player, OperatorPlayer):
                menu.add_command(label="Homes…", command=lambda: self.open_homes(player), state=management_state)
        freeze_actions = ("Freeze", "Unfreeze") if group else (("Unfreeze",) if player.frozen else ("Freeze",))
        for label in freeze_actions:
            menu.add_command(label=label + label_suffix,
                             command=lambda selected=label: self.manage(selected.lower(), player), state=management_state)
        menu.add_command(label="Attributes…", command=lambda: self.open_attributes(player), state=management_state)
        if isinstance(player, OperatorPlayer):
            self.add_authme_command(menu, player)
        self.popup(menu, event)

    def open_clicked_offline_inventory(self, event: tk.Event) -> None:
        player = self.offline.get(self.offline_table.identify_row(event.y))
        if self.offline_table.identify_column(event.x) in ("#2", "#3", "#4"):
            return
        if self.can_edit_roles() and self.is_role_cell(self.offline_table, event):
            return
        if player is not None and not self.archived.get():
            self.view_inventory(player)

    @staticmethod
    def is_role_cell(table: ttk.Treeview, event: tk.Event) -> bool:
        if table.identify_region(event.x, event.y) != "cell":
            return False
        bounds = table.bbox(table.identify_row(event.y), "role")
        return bool(bounds and bounds[0] <= event.x < bounds[0] + bounds[2])

    def online_role_cell(self, event: tk.Event) -> None:
        if self.can_edit_roles() and self.is_role_cell(self.table, event):
            self.open_role(self.visible.get(self.table.identify_row(event.y)))

    def offline_role_cell(self, event: tk.Event) -> None:
        if event.state & 0x5:  # Shift or Ctrl are reserved for extending the selection.
            return
        if self.offline_table.identify_region(event.x, event.y) == "cell" and not self.archived.get():
            player = self.offline.get(self.offline_table.identify_row(event.y))
            if player is not None:
                column = self.offline_table.identify_column(event.x)
                if column and self.offline_table.column(column, "id") in ("inventory", "ban", "jail"):
                    self.offline_action(self.offline_table.column(column, "id"), player)
                    return
        if self.can_edit_roles() and not self.archived.get() and self.is_role_cell(self.offline_table, event):
            self.open_role(self.offline.get(self.offline_table.identify_row(event.y)))

    def can_edit_roles(self) -> bool:
        return bool(self.roster and self.roster.luckperms_admin and not self.busy and not self.live_failed)

    def open_role(self, player: OperatorPlayer | OfflinePlayer | None) -> None:
        if player is None or self.connection is None or not self.can_edit_roles():
            return
        if self.role_window and self.role_window.window.winfo_exists():
            if self.role_window.uuid == player.uuid:
                self.role_window.window.lift()
                return
            self.role_window.window.destroy()
        self.role_window = RoleWindow(self.window, self.io, self.connection, player.uuid, player.name or player.uuid,
                                      lambda _result: self.schedule_live(0))

    def offline_menu(self, event: tk.Event) -> None:
        uuid = self.offline_table.identify_row(event.y)
        player = self.offline.get(uuid)
        if player is None:
            return
        if uuid not in self.offline_table.selection():
            self.offline_table.selection_set(uuid)
        menu = self.offline_actions
        menu.delete(0, "end")
        archived = self.archived.get()
        if not archived:
            enabled = bool(self.roster and self.roster.offline_inventory and not self.busy)
            menu.add_command(label="View Saved Inventory…", command=lambda: self.view_inventory(player),
                             state="normal" if enabled else "disabled")
        menu.add_command(label="Copy UUID", command=lambda: self.copy_player_uuid(player))
        if not archived:
            if self.can_edit_roles():
                menu.add_command(label="Change Role…", command=lambda: self.open_role(player))
            enabled = self.can_moderate() and not self.busy and not self.live_failed
            menu.add_command(label="Unban" if player.banned else "Ban…",
                             command=lambda: self.moderate("unban" if player.banned else "ban", player),
                             state="normal" if enabled else "disabled")
            if self.roster and self.roster.jail_admin:
                menu.add_command(label="Release from Jail" if player.jailed else "Jail…",
                                 command=lambda: self.open_offline_jail(player))
            if self.roster and self.roster.essentials:
                menu.add_command(label="Homes…", command=lambda: self.open_homes(player),
                                 state="normal" if self.can_manage() else "disabled")
            self.add_authme_command(menu, player)
        if self.roster and self.roster.offline_archive:
            menu.add_separator()
            menu.add_command(label="Restore to Offline" if archived else "Remove from Offline",
                             command=self.change_selected_offline,
                             state="normal" if self.can_manage() else "disabled")
        self.popup(menu, event)

    def open_offline_jail(self, player: OfflinePlayer) -> None:
        connection = self.connection
        if connection is None or not self.can_manage() or not self.roster or not self.roster.jail_admin:
            return
        if player.jailed:
            def release(conn):
                match = next((entry for entry in jailed_players(conn) if entry.uuid == player.uuid), None)
                if match is None:
                    raise BridgeError("The player is no longer jailed.")
                return jailed_players(conn, {"action": "jail-release", "uuid": player.uuid, "jail": match.jail})

            self.submit_action(connection, "Release from Jail", player.name, release)
        else:
            self.open_duration(connection, "jail", player)

    def change_selected_offline(self) -> None:
        connection = self.connection
        players = self.selected_offline_players()
        if not players or connection is None or not self.can_manage() or not self.roster.offline_archive:
            return
        archive = not self.archived.get()
        label = "Remove from Offline" if archive else "Restore to Offline"
        if archive and len(players) > 1 and not messagebox.askyesno(
            label, f"Remove {len(players)} selected profiles from the Offline list?", parent=self.window
        ):
            return
        if self.connection is not connection or not self.can_manage():
            return
        self.busy = True
        self.status.set(f"{label} · {len(players)} selected")
        self.update_controls()

        def change():
            changed, errors = 0, []
            for player in players:
                try:
                    archive_profile(connection, player, archive)
                    changed += 1
                except (BridgeError, SSHError) as error:
                    errors.append(f"{player.name or player.uuid}: {error}")
            return changed, errors

        def finished(job):
            if self.connection is not connection:
                return
            changed, errors = job.result()
            self.busy = False
            summary = f"{label} · {changed}/{len(players)} confirmed."
            self.status.set(f"{summary} {errors[0]}" if errors else summary)
            self.update_controls()
            self.schedule_live(0)

        when_finished(self.window, self.io.submit(change), finished)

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

    def menu_moderate(self, action: str, player: OperatorPlayer | tuple[OperatorPlayer, ...] | None) -> None:
        if isinstance(player, OperatorPlayer):
            self.moderate(action, player)
        elif self.connection is not None and self.can_moderate() and not self.busy and not self.live_failed:
            self.open_moderation(self.connection, action, player)

    def moderate(self, action: str, player: OperatorPlayer | OfflinePlayer | OperatorBan | None) -> None:
        connection = self.connection
        if connection is None or player is None or not self.can_moderate() or self.busy or self.live_failed:
            return
        if action in ("kick", "ban"):
            self.open_moderation(connection, action, player)
            return
        self.submit_action(connection, action.title(), player.name or player.uuid, moderate_player, action, player.uuid)

    def open_moderation(self, connection: BridgeConnection, action: str,
                        player: OperatorPlayer | OfflinePlayer | OperatorBan | tuple[OperatorPlayer, ...] | None) -> None:
        if isinstance(player, tuple):
            name = self._target_label(player)
        elif player is not None:
            name = player.name or player.uuid
        else:
            name = "All online players"
        label = action.title()

        def submit(values: dict) -> bool:
            if self.connection is not connection or not self.can_moderate() or self.busy or self.live_failed:
                return False
            reason, minutes = values.get("reason", ""), values.get("minutes")
            if player is None or isinstance(player, tuple):
                if not self.roster or not self.roster.bulk_actions:
                    return False
                self.submit_batch(label, action, ban_options(reason, minutes), player)
            else:
                self.submit_action(connection, label, name, moderate_player, action, player.uuid, reason, minutes)
            return True

        self.close_action_dialog()
        if action == "ban":
            self.action_dialog = ban_dialog(self.window, name, bool(self.roster and self.roster.extended_actions), submit)
        else:
            self.action_dialog = kick_dialog(self.window, name, submit)

    def close_action_dialog(self) -> None:
        if self.action_dialog is not None and self.action_dialog.window.winfo_exists():
            self.action_dialog.window.destroy()

    def can_manage(self) -> bool:
        return bool(self.roster and self.roster.player_management and not self.busy and not self.live_failed)

    def manage(
        self,
        action: str,
        player: OperatorPlayer | tuple[OperatorPlayer, ...] | None,
        mode: str = "",
    ) -> None:
        connection, roster = self.connection, self.roster
        if connection is None or roster is None or not self.can_manage():
            return
        if action == "teleport":
            self.open_teleport(connection, player, roster)
            return
        elif action == "give-item":
            self.open_give_item(connection, player)
            return
        elif action in ("burn", "jail"):
            self.open_duration(connection, action, player)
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

    def unjail_player(self, player: OperatorPlayer) -> bool:
        connection = self.connection
        if connection is None or not self.can_manage():
            return False

        def worker(conn: BridgeConnection) -> None:
            try:
                manage_player(conn, "unjail", player.uuid, {})
            except BridgeError as error:
                if error.status != 400 or not (self.roster and self.roster.jail_admin):
                    raise
                rows = [jp for jp in jailed_players(conn) if jp.uuid == player.uuid]
                if not rows:
                    raise BridgeError("This player is no longer jailed.", 409) from None
                jailed_players(conn, {"action": "jail-release", "uuid": player.uuid, "jail": rows[0].jail})

        self.submit_action(connection, "Unjail", player.name or player.uuid, worker)
        return True

    def release_jailed(self, connection: BridgeConnection, targets: tuple[JailedPlayer, ...]) -> bool:
        if self.connection is not connection or not self.can_manage() or not targets:
            return False
        if len(targets) == 1:
            target = targets[0]
            self.submit_action(
                connection,
                "Unjail",
                target.name or target.uuid,
                lambda conn: jailed_players(
                    conn, {"action": "jail-release", "uuid": target.uuid, "jail": target.jail}
                ),
            )
            return True
        self.busy = True
        self.status.set(f"Unjailing {len(targets)} players…")
        self.update_controls()

        def release_all() -> tuple[int, int]:
            released = failed = 0
            for jp in targets:
                try:
                    jailed_players(connection, {"action": "jail-release", "uuid": jp.uuid, "jail": jp.jail})
                    released += 1
                except (BridgeError, SSHError):
                    failed += 1
            return released, failed

        def done(task: Future[tuple[int, int]]) -> None:
            self.busy = False
            try:
                released, failed = task.result()
                msg = f"Unjailed {released} player(s)."
                if failed:
                    msg += f" ({failed} failed)"
                self.status.set(msg)
            except (BridgeError, SSHError) as error:
                self.status.set(str(error))
            self.update_controls()
            self.schedule_live(0)

        when_finished(self.window, self.io.submit(release_all), done)
        return True

    def open_duration(
        self,
        connection: BridgeConnection,
        action: str,
        player: OperatorPlayer | OfflinePlayer | tuple[OperatorPlayer, ...] | None,
    ) -> None:
        def show(jails: tuple[NamedLocation, ...] = (), jailed_list: tuple[JailedPlayer, ...] = ()) -> None:
            if self.connection is not connection or not self.can_manage():
                return
            self.close_action_dialog()
            jailed_info = ""
            unjail_label = "Unjail"
            on_unjail: Callable[[], bool] | None = None
            matched: tuple[JailedPlayer, ...] = ()
            if action == "jail":
                if isinstance(player, OperatorPlayer):
                    matched = tuple(jp for jp in jailed_list if jp.uuid == player.uuid)
                    if matched:
                        jailed_info = f"Currently jailed in {matched[0].jail} ({matched[0].remaining})."
                        on_unjail = lambda: self.release_jailed(connection, matched)
                    elif player.jailed:
                        jailed_info = f"{player.name} is currently jailed."
                        on_unjail = lambda: self.unjail_player(player)
                else:
                    if isinstance(player, tuple):
                        target_ids = {p.uuid for p in player}
                        matched = tuple(jp for jp in jailed_list if jp.uuid in target_ids)
                    else:
                        matched = jailed_list
                    if matched:
                        jailed_info = f"{len(matched)} player(s) currently jailed."
                        unjail_label = f"Unjail ({len(matched)})"
                        on_unjail = lambda: self.release_jailed(connection, matched)

            def submit(options: dict) -> bool:
                if isinstance(player, OfflinePlayer):
                    if self.connection is not connection or not self.can_manage():
                        return False
                    self.submit_action(connection, "Jail", player.name, jailed_players,
                                       {"action": "jail-offline", "uuid": player.uuid, **options})
                    return True
                if (
                    action == "jail"
                    and isinstance(player, OperatorPlayer)
                    and matched
                    and options.get("jail") == matched[0].jail
                ):
                    if self.connection is not connection or not self.can_manage():
                        return False
                    self.submit_action(
                        connection,
                        "Set Jail Time",
                        player.name or player.uuid,
                        lambda conn: jailed_players(
                            conn,
                            {
                                "action": "jail-time",
                                "uuid": player.uuid,
                                "jail": matched[0].jail,
                                "minutes": options["minutes"],
                            },
                        ),
                    )
                    return True
                return self.send_game_action(connection, action.title(), action, player, options)

            self.action_dialog = duration_dialog(
                self.window,
                action.title(),
                player.name if isinstance(player, OfflinePlayer) else self._target_label(player),
                submit,
                jails,
                jailed_info=jailed_info,
                on_unjail=on_unjail,
                unjail_label=unjail_label,
            )

        if action == "jail":
            self.status.set("Reading EssentialsX jails…")
            read_jailed = bool(self.roster and self.roster.jail_admin)

            def load_jail_state() -> tuple[EssentialsLocations, tuple[JailedPlayer, ...]]:
                locations = essentials_locations(connection)
                current: tuple[JailedPlayer, ...] = ()
                if read_jailed:
                    try:
                        current = jailed_players(connection)
                    except (BridgeError, SSHError):
                        current = ()
                return locations, current

            task = self.io.submit(load_jail_state)

            def received(done: Future[tuple[EssentialsLocations, tuple[JailedPlayer, ...]]]) -> None:
                if self.connection is connection:
                    try:
                        locations, current = done.result()
                    except (BridgeError, SSHError) as error:
                        self.status.set(str(error))
                    else:
                        self.status.set("Choose a jail and duration, or release with Unjail.")
                        show(locations.jails, current)

            when_finished(self.window, task, received)
        else:
            show()

    def open_teleport(
        self,
        connection: BridgeConnection,
        player: OperatorPlayer | tuple[OperatorPlayer, ...] | None,
        roster: OperatorRoster,
    ) -> None:
        single = player if isinstance(player, OperatorPlayer) else None
        active = self.teleport_dialog
        if active is not None and not active.closed:
            if active.player_id == (single.uuid if single else None) and not isinstance(player, tuple):
                active.window.lift()
                active.window.focus_set()
                return
            active.close()
        dialog = self.teleport_dialog = TeleportDialog(
            self.window, single, roster,
            lambda action, options: self.send_game_action(connection, "Teleport", action, player, options),
        )
        if isinstance(player, tuple):
            dialog.window.title(f"Teleport — {self._target_label(player)}")
        if roster.essentials:
            task = self.io.submit(essentials_locations, connection)
            when_finished(dialog.window, task, lambda done: self.load_teleport_options(dialog, "warp", done))
            if single is not None:
                task = self.io.submit(player_homes, connection, single)
                when_finished(dialog.window, task, lambda done: self.load_teleport_options(dialog, "home", done))

    def edit_inventory_item(self, player, slot, revision):
        connection = self.connection
        if not self.studio_enabled() or not self.can_manage() or not revision:
            return
        request = {"action":"studio-read", "editSlot":slot.index, "revision":revision, "uuid":player.uuid}
        def received(task):
            if self.connection is not connection:
                return
            try:
                data = task.result()
                if data["uuid"] != player.uuid:
                    raise ValueError
                initial = {"item":slot.item, "amount":slot.amount, "studio":data["studio"],
                           "editSlot":slot.index, "revision":revision}
                self.open_give_item(connection, player, initial)
            except (BridgeError, SSHError, KeyError, ValueError) as exc:
                self.status.set(str(exc))
        when_finished(self.window, self.io.submit(request_json,connection,"/v1/player-action",131072,request),received)

    def studio_enabled(self):
        return self.roster and "lvl_CustomItems" in dict(self.roster.plugins)

    def open_give_item(
        self,
        connection: BridgeConnection,
        target: OperatorPlayer | tuple[OperatorPlayer, ...] | None,
        initial=None,
    ) -> None:
        if self.connection is not connection or not self.can_manage():
            return
        if self.give_item_dialog is not None and self.give_item_dialog.window.winfo_exists():
            self.give_item_dialog.close()
        version = self.roster.minecraft if self.roster else ""
        if self.studio_enabled():
            by_name = {player.name:player for player in self.roster.players}
            def give(options, recipient):
                chosen = target if recipient == "Original selection" else by_name[recipient]
                return self.send_game_action(connection, "Item Studio", "give-item", chosen, options)
            self.give_item_dialog = ItemStudio(
                self.window, self.io, self._target_label(target), self.game_directory, version, self.exports, give,
                connection=connection, library=self.trust_file.with_name("item-library.json"),
                players=tuple(by_name), initial=initial)
            return
        self.give_item_dialog = GiveItemDialog(
            self.window,
            self.io,
            self._target_label(target),
            self.game_directory,
            version,
            self.exports,
            lambda options: self.send_game_action(connection, "GiveItem", "give-item", target, options),
            connection=connection,
            managed_items=bool(self.roster and self.roster.managed_items),
            item_customization=bool(self.roster and self.roster.item_customization),
        )

    @staticmethod
    def load_teleport_options(dialog: TeleportDialog, kind: str, task: Future) -> None:
        try:
            result = task.result()
        except (BridgeError, SSHError) as error:
            dialog.status.set(str(error))
        else:
            locations = result.warps if kind == "warp" else result
            dialog.set_locations(kind, tuple(row.name for row in locations if row.point is not None))

    def open_homes(self, player: OperatorPlayer | OfflinePlayer) -> None:
        connection = self.connection
        if connection is None or not self.roster or not self.roster.essentials or not self.can_manage():
            return
        if self.homes and self.homes.window.winfo_exists():
            if self.homes.player.uuid == player.uuid:
                self.homes.window.lift()
                return
            self.homes.window.destroy()
        self.homes = HomesWindow(self.window, self.io, connection, player, (
            lambda name: self.send_game_action(connection, "Teleport", "teleport-home", player, {"home": name})
        ) if isinstance(player, OperatorPlayer) else None)

    def send_game_action(self, connection: BridgeConnection, label: str, action: str,
                         player: OperatorPlayer | tuple[OperatorPlayer, ...] | None, options: dict) -> bool:
        if self.connection is not connection or not self.can_manage():
            return False
        if player is None or isinstance(player, tuple):
            if self.roster is None or not self.roster.bulk_actions:
                return False
            self.submit_batch(label, action, options, player)
        else:
            self.submit_action(connection, label, player.name, manage_player, action, player.uuid, options)
        return True

    def submit_batch(
        self,
        label: str,
        action: str,
        options: dict,
        targets: tuple[OperatorPlayer, ...] | None = None,
    ) -> None:
        connection, roster = self.connection, self.roster
        if connection is None or not (roster and roster.bulk_actions) or self.busy or self.live_failed:
            return
        self.busy = True
        scope = self._target_label(targets)
        self.status.set(f"{label} · {scope}…")
        self.update_controls()
        target_ids = tuple(p.uuid for p in targets) if targets else None
        task = self.io.submit(manage_online_players, connection, action, options, target_ids)
        batch_label = "Jail requests" if action == "jail" else label
        when_finished(self.window, task, lambda done: self.finish_batch(batch_label, done))

    def finish_batch(self, label: str, task: Future[BatchResult]) -> None:
        self.busy = False
        try:
            result = task.result()
            self.status.set(result.summary(label, "submitted" if label == "Jail requests" else "applied"))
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
            self.status.set(f"{action} {'submitted' if action == 'Jail' else 'confirmed'} for {name}.")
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
        self.server_tools.pack_forget()
        for dialog in (self.login_destination, self.dimension_dialog):
            if dialog and dialog.window.winfo_exists():
                dialog.window.destroy()
        self.login_destination = self.dimension_dialog = None
        if self.settings is not None and self.settings.window.winfo_exists():
            self.settings.close()
        self.settings = None
        self.server_hint.configure(text=message)
        self.server_hint.pack(anchor="nw", padx=6, pady=6)

    def open_login_destination(self) -> None:
        if not self.connection or not self.roster:
            return
        if self.login_destination and self.login_destination.window.winfo_exists():
            self.login_destination.window.lift()
        else:
            self.login_destination = LoginTeleportDialog(self.window, self.io, self.connection, self.roster)

    def open_dimensions(self) -> None:
        if not self.connection:
            return
        if self.dimension_dialog and self.dimension_dialog.window.winfo_exists():
            self.dimension_dialog.window.lift()
        else:
            self.dimension_dialog = DimensionDialog(self.window, self.io, self.connection)

    def clear_plugins(self, message: str) -> None:
        if self.plugins is not None and self.plugins.window.winfo_exists():
            self.plugins.close()
        self.plugins = None
        self.plugins_hint.configure(text=message)
        self.plugins_hint.pack(anchor="nw", padx=6, pady=6)

    def open_attributes(self, player: OperatorPlayer | tuple[OperatorPlayer, ...] | None) -> None:
        if self.connection is None or not self.can_manage():
            return
        single = player if isinstance(player, OperatorPlayer) else None
        targets = player if isinstance(player, tuple) else None
        if single is None and not (self.roster and self.roster.bulk_actions and self.roster.players):
            return
        if self.attributes is not None and self.attributes.window.winfo_exists():
            previous = self.attributes.player
            if previous == single and self.attributes.targets == targets:
                self.attributes.window.lift()
                return
            self.attributes.close()
        version = self.roster.minecraft if self.roster else ""
        self.attributes = AttributeWindow(
            self.window, self.io, self.connection, single,
            game_directory=self.game_directory, version=version, exports=self.exports, targets=targets,
        )

    def open_authme(self, player: OperatorPlayer | OfflinePlayer) -> None:
        if self.connection is None or not (self.roster and self.roster.authme_admin) or self.busy or self.live_failed:
            return
        if self.authme is not None and self.authme.window.winfo_exists():
            if self.authme.player.uuid == player.uuid:
                self.authme.window.lift()
                return
            self.authme.close()
        self.authme = AuthMeWindow(self.window, self.io, self.connection, player)

    def browse_inventories(self, subset: tuple[OperatorPlayer, ...] | None = None) -> None:
        connection, roster = self.connection, self.roster
        choices = subset if subset else (roster.players if roster else ())
        if connection is None or not (roster and roster.inventory_read and choices) or self.busy:
            return
        player = InventoryPicker(self.window, choices).result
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
            clear=self.roster.inventory_clear,
            edit_item=self.edit_inventory_item if self.studio_enabled() and self.can_manage() else None,
        )
