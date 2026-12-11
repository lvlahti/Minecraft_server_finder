from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, replace
from datetime import datetime
from functools import lru_cache
from pathlib import Path
import os
import sqlite3
from threading import Event
import time
import tkinter as tk
from tkinter import filedialog, font, messagebox, ttk

from PIL import Image, ImageDraw, ImageTk

from . import __version__
from .images import server_images
from .inspection_window import PlayersDialog
from .library import JavaSignature, ServerLibrary, ServerNotes, saved_java_addresses
from .minecraft import default_game_directory, java_address
from .minecraft_window import MinecraftImportDialog, SavedServersDialog
from .models import (
    DEFAULT_BEDROCK_PORT,
    DEFAULT_JAVA_PORT,
    DEFAULT_TIMEOUT_MS,
    DEFAULT_WORKERS,
    Endpoint,
    PlayerList,
    ScanOptions,
    ServerStatus,
)
from .monitor_window import MonitorDialog, display_time, show_alert
from .monitoring import Monitor
from .operator_ssh import SSHLogin
from .operator_window import OperatorDialog
from .results import SORT_KEYS, PageKey, ResultFilters, ResultRow, ResultStore
from .results_window import show_filters, show_notes
from .scanner import ScanProgress, ScanSession
from .snapshots import LoadedScan, load_scan, save_scan
from .storage import ScanRecord, export_csv, load_records, save_record
from .theme import (
    FACE,
    LIGHT,
    ROW_ALT,
    ROW_BG,
    SELECTED,
    SHADOW,
    TEXT,
    apply_minecraft_theme,
    DirtWorkspace,
    load_minecraft_font,
    pixel_size,
    refresh_mc_button,
    register_icon_pil,
    toggle_fullscreen,
)
from .update_window import show_updates
from .usage import format_bytes, working_set_bytes

SERVER_ROW_SIZE = 36
RESULT_COLUMNS = (
    ("address", "Address", 168, "w"),
    ("edition", "Edition", 76, "w"),
    ("favorite", "★", 38, "center"),
    ("saved", "In Java", 74, "center"),
    ("version", "Version", 112, "w"),
    ("players", "Players", 84, "e"),
    ("ping", "Ping (ms)", 88, "e"),
    ("motd", "Server message", 218, "w"),
    ("checked", "Last Checked", 161, "w"),
)


@dataclass(frozen=True, slots=True)
class ResultPage:
    total: int = 0
    offset: int = 0
    rows: tuple[ResultRow, ...] = ()
    sort: str | None = None
    reverse: bool = False
    live: bool = True
    through: int = 0
    filters: ResultFilters = ResultFilters()


def toolbar_icons(root: tk.Tk) -> dict[str, ImageTk.PhotoImage]:
    pil_icons: dict[str, Image.Image] = {}
    start_img = Image.new("RGBA", (16, 16), (0, 0, 0, 0))
    sd = ImageDraw.Draw(start_img)
    for col in range(9):
        inset = (col + 1) // 2
        sd.line((4 + col, 4 + inset, 4 + col, 13 - inset), fill="#006600")
        sd.line((3 + col, 3 + inset, 3 + col, 12 - inset), fill="#55FF55")
    pil_icons["start"] = start_img

    pause_img = Image.new("RGBA", (16, 16), (0, 0, 0, 0))
    pd = ImageDraw.Draw(pause_img)
    pd.rectangle((5, 4, 7, 13), fill="#553300")
    pd.rectangle((10, 4, 12, 13), fill="#553300")
    pd.rectangle((4, 3, 6, 12), fill="#FFFF55")
    pd.rectangle((9, 3, 11, 12), fill="#FFFF55")
    pil_icons["pause"] = pause_img

    stop_img = Image.new("RGBA", (16, 16), (0, 0, 0, 0))
    std = ImageDraw.Draw(stop_img)
    std.rectangle((4, 4, 13, 13), fill="#550000")
    std.rectangle((3, 3, 12, 12), fill="#FF5555")
    pil_icons["stop"] = stop_img

    exp_img = Image.new("RGBA", (16, 16), (0, 0, 0, 0))
    ed = ImageDraw.Draw(exp_img)
    ed.rectangle((3, 3, 14, 14), fill="#003333")
    ed.rectangle((2, 2, 13, 13), fill="#00AAAA")
    ed.rectangle((4, 3, 11, 6), fill="#55FFFF")
    ed.rectangle((5, 9, 10, 12), fill="#FFFFFF")
    pil_icons["export"] = exp_img

    icons: dict[str, ImageTk.PhotoImage] = {}
    for name, pil_img in pil_icons.items():
        photo = ImageTk.PhotoImage(pil_img, master=root)
        register_icon_pil(root, photo, pil_img)
        icons[name] = photo
    return icons


class FinderWindow:
    def __init__(self, root: tk.Tk, history_path: Path) -> None:
        self.root = root
        self.history_path = history_path
        self.session: ScanSession | None = None
        self.last_scan_options: ScanOptions | None = None
        self.result_store: ResultStore | None = None
        self.page = ResultPage()
        self.page_future: Future[ResultPage] | None = None
        self.export_future: Future[None] | None = None
        self.open_future: Future[LoadedScan] | None = None
        self.saved_future: Future[tuple[JavaSignature, frozenset[Endpoint]] | None] | None = None
        self.saved_signature: JavaSignature | None = None
        self.saved_addresses: frozenset[Endpoint] = frozenset()
        self.next_saved_read = 0.0
        self.filters = ResultFilters()
        self.filters_due: float | None = None
        self.library: ServerLibrary | None = None
        self.notes: dict[str, ServerNotes] = {}
        self.alert_popup: tk.Toplevel | None = None
        self.io = ThreadPoolExecutor(max_workers=2, thread_name_prefix="finder-disk")
        self.cancel_io = Event()
        self.failed_page_at = None
        self.results: dict[str, ServerStatus] = {}
        self.row_photos: dict[str, tuple[ImageTk.PhotoImage, ImageTk.PhotoImage]] = {}
        self.icon_photos = lru_cache(maxsize=256)(self.create_server_photos)
        self.records: list[ScanRecord] = []
        self.state = "Ready"
        self.closing = False
        self.checked = 0
        self.found = 0
        self.total = 0
        self.progress_unit = "IPs"
        self.elapsed = 0
        self.sent = self.received = 0
        self.next_memory_sample = 0.0
        self.monitor: Monitor | None = None
        self.operator_dialog: OperatorDialog | None = None

        root.title("Minecraft Server Finder")
        screen_width, screen_height = root.winfo_screenwidth(), root.winfo_screenheight()
        self.compact = screen_height < 780
        width = min(pixel_size(root, 1140), screen_width - 32)
        height = min(pixel_size(root, 745), screen_height - 98)
        left = (screen_width - width) // 2
        top = (screen_height - height - 80) // 2
        root.configure(background=FACE)
        root.protocol("WM_DELETE_WINDOW", self.close)
        self.configure_styles(root, self.compact)
        self.game_directory = tk.StringVar(master=root, value=str(default_game_directory()))

        self.first_ip = tk.StringVar(value="127.0.0.1")
        self.last_ip = tk.StringVar(value="127.0.0.1")
        self.use_java = tk.BooleanVar(value=True)
        self.use_bedrock = tk.BooleanVar(value=True)
        self.use_custom_port = tk.BooleanVar(value=False)
        self.java_port = tk.StringVar(value=str(DEFAULT_JAVA_PORT))
        self.bedrock_port = tk.StringVar(value=str(DEFAULT_BEDROCK_PORT))
        self.custom_port = tk.StringVar()
        self.timeout = tk.StringVar(value=str(DEFAULT_TIMEOUT_MS))
        self.workers = tk.StringVar(value=str(DEFAULT_WORKERS))
        self.message = tk.StringVar()
        self.search = tk.StringVar()
        self.progress_text = tk.StringVar()
        self.status_text = tk.StringVar()
        self.servers_text = tk.StringVar()
        self.elapsed_text = tk.StringVar()
        self.ram_text = tk.StringVar()
        self.traffic_text = tk.StringVar()
        self.page_text = tk.StringVar()
        self.detailed_results = tk.BooleanVar(master=root, value=False)
        self.settings_controls: list[ttk.Widget] = []

        shell = DirtWorkspace(root, inset=12 if self.compact else 18)
        shell.pack(fill="both", expand=True)
        self.workspace = shell.content
        self.create_toolbar()
        self.create_menu()
        self.create_status_bar()
        body = ttk.Frame(self.workspace, padding=(6, 5, 6, 5) if self.compact else (8, 8, 8, 6))
        body.pack(fill="both", expand=True)
        body.grid_columnconfigure(1, weight=1)
        body.grid_rowconfigure(0, weight=1)
        self.create_settings(body)
        self.create_tabs(body)
        self.create_log(body)
        self.first_ip.trace_add("write", self.update_end_entry)
        self.search.trace_add("write", lambda *_: self.change_filters(self.filters))

        try:
            self.monitor = Monitor(history_path.with_name("monitoring.sqlite3"))
        except (OSError, sqlite3.Error):
            self.write_log("Could not open the monitoring database.")
        try:
            self.library = ServerLibrary(history_path.with_name("server-notes.sqlite3"))
        except (OSError, sqlite3.Error):
            self.write_log("Could not open the server notes database.")
        self.load_history()
        self.update_controls()
        self.update_status()
        self.first_entry.focus_set()
        root.update_idletasks()
        root.minsize(min(820, width), min(root.winfo_reqheight(), height))
        root.geometry(f"{width}x{height}+{left}+{top}")
        self.poll_id = root.after(120, self.poll)

    @staticmethod
    def configure_styles(root: tk.Tk, compact: bool) -> None:
        apply_minecraft_theme(root, compact)

    def create_menu(self) -> None:
        bar = ttk.Frame(self.workspace, padding=(8, 4))
        bar.pack(fill="x")

        self.file_menu = tk.Menu(bar, tearoff=False)
        self.file_menu.add_command(label="Export CSV…", accelerator="Ctrl+E", command=self.export)
        self.file_menu.add_command(label="Save Scan…", accelerator="Ctrl+S", command=self.save_current_scan)
        self.file_menu.add_command(label="Open Scan…", accelerator="Ctrl+O", command=self.open_scan)
        self.file_menu.add_separator()
        self.file_menu.add_command(label="Exit", command=self.close)

        self.scan_menu = tk.Menu(bar, tearoff=False)
        self.scan_menu.add_command(label="Start", accelerator="Ctrl+R", command=self.start)
        self.scan_menu.add_command(label="Pause", accelerator="Ctrl+P", command=self.pause)
        self.scan_menu.add_command(label="Stop", accelerator="Esc", command=self.stop)
        self.scan_menu.add_command(label="Refresh Servers", command=self.refresh)
        self.scan_menu.add_command(label="Refresh Selected", accelerator="F5", command=self.refresh_selected)

        self.tools_menu = tk.Menu(bar, tearoff=False)
        self.tools_menu.add_command(label="Copy server address", command=self.copy_server)
        self.tools_menu.add_command(label="Open scan history", command=lambda: self.tabs.select(self.history_tab))
        self.tools_menu.add_command(label="Saved Servers…", command=self.open_saved_servers)
        self.tools_menu.add_command(label="Add to Minecraft…", command=self.add_to_minecraft)
        self.tools_menu.add_command(label="Online Players…", command=self.open_players)
        self.tools_menu.add_command(label="Server Notes…", command=self.edit_server_notes)
        self.tools_menu.add_command(label="Monitoring…", command=self.monitor_result)
        self.tools_menu.add_separator()
        self.tools_menu.add_command(label="Operator Panel…", command=self.open_operator_panel)

        self.settings_menu = tk.Menu(bar, tearoff=False)
        self.settings_menu.add_command(label="Restore default settings", command=self.reset_settings)

        help_menu = tk.Menu(bar, tearoff=False)
        help_menu.add_command(label="How to scan", accelerator="F1", command=self.help)
        help_menu.add_command(label="Automatic Update…",
                              command=lambda: show_updates(self.root, self.close, self.update_restart_blocker))
        help_menu.add_command(label="About", command=self.about)
        for label, menu in (("File", self.file_menu), ("Scan", self.scan_menu), ("Tools", self.tools_menu),
                            ("Settings", self.settings_menu), ("Help", help_menu)):
            ttk.Menubutton(bar, text=label, menu=menu, takefocus=True).pack(side="left", padx=(0, 5))

        self.root.bind("<Control-r>", lambda _: self.start())
        self.root.bind("<Control-p>", lambda _: self.pause())
        self.root.bind("<Escape>", lambda _: self.stop())
        self.root.bind("<Control-e>", lambda _: self.export())
        self.root.bind("<Control-s>", lambda _: self.save_current_scan())
        self.root.bind("<Control-o>", lambda _: self.open_scan())
        self.root.bind("<Control-f>", lambda _: self.focus_search())
        self.root.bind("<F5>", lambda _: self.refresh_selected())
        self.root.bind("<F1>", lambda _: self.help())

    def create_toolbar(self) -> None:
        heading = ttk.Frame(self.workspace, padding=(9, 4, 9, 7))
        heading.pack(fill="x")
        ttk.Label(heading, text="Server Finder", style="Title.TLabel").pack(side="left")
        self.settings_button = ttk.Button(heading, text="Hide scan setup", command=self.toggle_scan_setup)
        self.settings_button.pack(side="right")
        ttk.Button(heading, text="Saved servers…", command=self.open_saved_servers).pack(side="right", padx=(0, 6))
        ttk.Separator(self.workspace).pack(fill="x", padx=7)
        self.icons = toolbar_icons(self.root)
        self.root.bind("<F11>", lambda _event: toggle_fullscreen(self.root))

    def toggle_scan_setup(self) -> None:
        if self.settings_box.winfo_manager():
            self.settings_box.grid_remove()
            self.settings_button.configure(text="Show scan setup")
            self.search_entry.focus_set()
        else:
            self.settings_box.grid()
            self.settings_button.configure(text="Hide scan setup")
            self.first_entry.focus_set()
        refresh_mc_button(self.settings_button)

    def create_status_bar(self) -> None:
        bar = ttk.Frame(self.workspace, padding=(4, 3, 4, 2))
        bar.pack(side="bottom", fill="x")
        bar.grid_columnconfigure(0, weight=1)
        for index, (variable, width) in enumerate((
            (self.status_text, 12), (self.progress_text, 24), (self.servers_text, 13), (self.elapsed_text, 8),
            (self.ram_text, 13), (self.traffic_text, 19),
        )):
            ttk.Label(bar, textvariable=variable, width=width, padding=(8, 3), style="Status.TLabel").grid(
                row=0, column=index, sticky="ew", padx=2
            )

    def create_settings(self, parent: ttk.Frame) -> None:
        gap = 2 if self.compact else 12
        row_gap = 1 if self.compact else 3
        box = self.settings_box = ttk.LabelFrame(parent, text="Scan setup", padding=6 if self.compact else 12)
        box.grid(row=0, column=0, sticky="ns", padx=(0, 10))
        box.grid_columnconfigure(0, weight=1)
        ttk.Label(box, text="IPv4 range", style="Section.TLabel").grid(row=0, column=0, columnspan=2, sticky="w")
        ttk.Label(box, text="Start IP or CIDR").grid(row=1, column=0, columnspan=2, sticky="w", pady=(4 if self.compact else 8, 2))
        self.first_entry = ttk.Entry(box, textvariable=self.first_ip, width=22)
        self.first_entry.grid(row=2, column=0, columnspan=2, sticky="ew")
        ttk.Label(box, text="End IP").grid(row=3, column=0, columnspan=2, sticky="w", pady=(4 if self.compact else 7, 2))
        self.last_entry = ttk.Entry(box, textvariable=self.last_ip, width=22)
        self.last_entry.grid(row=4, column=0, columnspan=2, sticky="ew")
        self.settings_controls.append(self.first_entry)

        ttk.Separator(box).grid(row=5, column=0, columnspan=2, sticky="ew", pady=gap)
        ttk.Label(box, text="Edition", style="Section.TLabel").grid(row=6, column=0, sticky="w", pady=(0, 5))
        ttk.Label(box, text="Port", style="Section.TLabel").grid(row=6, column=1, sticky="w", pady=(0, 5))
        self.port_controls = []
        for row, label, enabled, port in (
            (7, "Java Edition", self.use_java, self.java_port),
            (8, "Bedrock Edition", self.use_bedrock, self.bedrock_port),
            (9, "Custom port", self.use_custom_port, self.custom_port),
        ):
            check = ttk.Checkbutton(box, text=label, variable=enabled, command=self.update_controls)
            check.grid(row=row, column=0, sticky="w", padx=(0, 11), pady=row_gap)
            entry = ttk.Entry(box, textvariable=port, width=6, justify="right")
            entry.grid(row=row, column=1, sticky="ew", pady=row_gap)
            self.settings_controls.append(check)
            self.port_controls.append((enabled, entry))

        ttk.Separator(box).grid(row=10, column=0, columnspan=2, sticky="ew", pady=gap)
        for row, label, variable in ((11, "Timeout (ms)", self.timeout), (12, "Parallel IPs", self.workers)):
            ttk.Label(box, text=label).grid(row=row, column=0, sticky="w", padx=(0, 11), pady=row_gap)
            entry = ttk.Entry(box, textvariable=variable, width=6, justify="right")
            entry.grid(row=row, column=1, sticky="ew", pady=row_gap)
            self.settings_controls.append(entry)
        ttk.Separator(box).grid(row=13, column=0, columnspan=2, sticky="ew", pady=gap)
        self.start_button = ttk.Button(box, text="Start scan", image=self.icons["start"], compound="left",
                                       command=self.start)
        self.start_button.grid(row=14, column=0, columnspan=2, sticky="ew")
        self.pause_button = ttk.Button(box, text="Pause", image=self.icons["pause"], compound="left", command=self.pause)
        self.pause_button.grid(row=15, column=0, sticky="ew", padx=(0, 4), pady=(4, 0))
        self.stop_button = ttk.Button(box, text="Stop", image=self.icons["stop"], compound="left", command=self.stop)
        self.stop_button.grid(row=15, column=1, sticky="ew", pady=(4, 0))

    def create_tabs(self, parent: ttk.Frame) -> None:
        self.tabs = ttk.Notebook(parent)
        self.tabs.grid(row=0, column=1, sticky="nsew")
        self.tabs.enable_traversal()
        self.results_tab = ttk.Frame(self.tabs, padding=7)
        self.history_tab = ttk.Frame(self.tabs, padding=7)
        self.tabs.add(self.results_tab, text="Servers", underline=0)
        self.tabs.add(self.history_tab, text="History", underline=0)

        searchbar = ttk.Frame(self.results_tab)
        searchbar.grid(row=0, column=0, sticky="ew", pady=(0, 5))
        ttk.Label(searchbar, text="Search").pack(side="left", padx=(0, 5))
        self.search_entry = ttk.Entry(searchbar, textvariable=self.search)
        self.search_entry.pack(side="left", fill="x", expand=True)
        self.filters_button = ttk.Button(searchbar, text="Filters…",
                                         command=lambda: show_filters(self.root, self.filters, self.change_filters))
        self.filters_button.pack(side="left", padx=(5, 0))
        ttk.Button(searchbar, text="Clear", command=self.clear_filters).pack(side="left", padx=(4, 0))
        ttk.Checkbutton(searchbar, text="Full table", variable=self.detailed_results,
                        command=self.apply_result_layout).pack(side="left", padx=(7, 0))

        self.table = self.create_table(self.results_tab, RESULT_COLUMNS, stretch=("version", "motd"), icons=True, row=1)
        self.apply_result_layout()
        self.result_menu = tk.Menu(self.root, tearoff=False)
        self.table.bind("<Button-3>", self.show_server_menu)
        self.table.bind("<<TreeviewSelect>>", self.select_server)
        self.table.bind("<Double-1>", self.copy_row)
        self.table.bind("<ButtonRelease-1>", self.open_result_cell)
        self.table.bind("<Motion>", self.result_cursor)
        self.table.bind("<<Copy>>", lambda _: self.copy_server())
        for name, label, _, _ in RESULT_COLUMNS:
            if name in SORT_KEYS:
                self.table.heading(name, text=label, command=lambda column=name: self.sort_results(column))

        result_actions = ttk.Frame(self.results_tab)
        result_actions.grid(row=2, column=0, sticky="ew", pady=(6, 0))
        self.refresh_button = ttk.Button(result_actions, text="Refresh", command=self.refresh)
        self.refresh_button.pack(side="left", padx=(0, 5))
        self.add_button = ttk.Button(result_actions, text="Add to Minecraft…", command=self.add_to_minecraft)
        self.add_button.pack(side="left", padx=(0, 5))
        self.export_button = ttk.Button(result_actions, text="Export CSV", image=self.icons["export"],
                                        compound="left", command=self.export)
        self.export_button.pack(side="right")

        detail = ttk.Frame(self.results_tab, padding=(5, 5, 5, 0), relief="solid", borderwidth=1)
        detail.grid(row=3, column=0, sticky="ew", pady=(8, 0))
        detail.columnconfigure(2, weight=1)
        self.empty_preview = ImageTk.PhotoImage(Image.new("RGBA", (64, 64), ROW_BG), master=self.root)
        self.server_preview = ttk.Label(detail, image=self.empty_preview, relief="sunken")
        self.server_preview.grid(row=0, column=0, padx=(0, 8), sticky="w")
        ttk.Label(detail, text="Message", padding=(0, 0, 8, 0)).grid(row=0, column=1, sticky="w")
        ttk.Entry(detail, textvariable=self.message, state="readonly").grid(row=0, column=2, sticky="ew")
        actions = ttk.Frame(detail)
        actions.grid(row=1, column=0, columnspan=3, sticky="ew", pady=(5, 0))
        self.notes_button = ttk.Button(actions, text="Notes…", command=self.edit_server_notes)
        self.notes_button.pack(side="left")
        self.live_button = ttk.Button(actions, text="Live", command=self.follow_results)
        self.next_button = ttk.Button(actions, text="Next", command=lambda: self.move_page(False))
        self.prev_button = ttk.Button(actions, text="Prev", command=lambda: self.move_page(True))
        for button in (self.live_button, self.next_button, self.prev_button):
            button.pack(side="right", padx=(4, 0))
        ttk.Label(actions, textvariable=self.page_text, padding=(6, 0, 4, 0)).pack(side="right")

        self.history_table = self.create_table(self.history_tab, (
            ("date", "Started", 139, "w"), ("range", "IPv4 range", 214, "w"),
            ("checked", "Checked", 82, "e"), ("found", "Found", 59, "e"), ("outcome", "Status", 82, "w"),
        ), stretch=("range",))
        self.history_table.bind("<<TreeviewSelect>>", lambda _: self.update_controls())
        self.history_button = ttk.Button(self.history_tab, text="Use settings", command=self.restore_history_settings)
        self.history_button.grid(row=1, column=0, sticky="w", pady=(7, 0))

    def apply_result_layout(self) -> None:
        if self.detailed_results.get():
            self.table.configure(displaycolumns="#all", style="ServerDetails.Treeview")
            self.table.heading("#0", text="Icon", anchor="center", command=self.sort_results_by_address)
            self.table.column("#0", width=48, minwidth=46, stretch=False, anchor="center")
        else:
            self.table.configure(displaycolumns=("players", "ping"), style="Server.Treeview")
            self.table.heading("#0", text="Server", anchor="w", command=self.sort_results_by_address)
            self.table.column("#0", width=340, minwidth=170, stretch=True, anchor="w")
        self.table.xview_moveto(0)

    def sort_results_by_address(self) -> None:
        self.sort_results("address")

    @staticmethod
    def server_card(server: ServerStatus, favorite: bool = False) -> str:
        title = f"{'★ ' if favorite else ''}{server.address}  ·  {server.edition}"
        description = " ".join(server.motd.split()) or server.version or " "
        return f"{title}\n{description if server.responding else 'No reply'}"

    def create_table(self, tab: ttk.Frame, columns: tuple, stretch: tuple[str, ...], *, icons=False, row=0) -> ttk.Treeview:
        tab.grid_rowconfigure(row, weight=1)
        tab.grid_columnconfigure(0, weight=1)
        frame = ttk.Frame(tab, relief="sunken", borderwidth=1)
        frame.grid(row=row, column=0, sticky="nsew")
        frame.grid_rowconfigure(0, weight=1)
        frame.grid_columnconfigure(0, weight=1)
        height = (2 if self.compact else 6) if icons else (5 if self.compact else 10)
        table = ttk.Treeview(frame, columns=[name for name, _, _, _ in columns], show="tree headings" if icons else "headings",
                             style="Server.Treeview" if icons else "Treeview",
                             selectmode="extended" if icons else "browse", height=height)
        table.grid(row=0, column=0, sticky="nsew")
        if icons:
            table.heading("#0", text="Icon", anchor="center")
            table.column("#0", width=58, minwidth=58, stretch=False, anchor="center")
        heading_font = font.Font(root=self.root, font=ttk.Style(self.root).lookup("Treeview.Heading", "font"))
        for name, label, width, anchor in columns:
            width = max(width, heading_font.measure(label + " ▲") + pixel_size(self.root, 14))
            table.heading(name, text=label, anchor="w")
            table.column(name, width=width, minwidth=width if name not in stretch else 82,
                         stretch=name in stretch, anchor=anchor)
        vertical = ttk.Scrollbar(frame, orient="vertical", command=table.yview)
        horizontal = ttk.Scrollbar(frame, orient="horizontal", command=table.xview)
        vertical.grid(row=0, column=1, sticky="ns")
        horizontal.grid(row=1, column=0, sticky="ew")
        table.configure(yscrollcommand=vertical.set, xscrollcommand=horizontal.set)
        table.tag_configure("alternate", background=ROW_ALT)
        return table

    def create_log(self, parent: ttk.Frame) -> None:
        padding = (6, 3, 6, 4) if self.compact else (8, 6, 8, 8)
        box = ttk.Frame(parent, padding=padding)
        box.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(5 if self.compact else 9, 0))
        box.columnconfigure(0, weight=1)
        frame = self.log_frame = ttk.Frame(box)
        frame.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(6, 0))
        self.log = tk.Text(frame, height=1 if self.compact else 2, wrap="word", state="disabled", relief="sunken", borderwidth=2,
                           background=ROW_BG, foreground="#E0E0E0", insertbackground=TEXT, selectbackground=SELECTED,
                           font=(load_minecraft_font(), 8 if self.compact else 9), padx=5, pady=3)
        self.log.pack(side="left", fill="both", expand=True)
        scroll = ttk.Scrollbar(frame, orient="vertical", command=self.log.yview)
        scroll.pack(side="right", fill="y")
        self.log.configure(yscrollcommand=scroll.set)
        self.progress = ttk.Progressbar(box, maximum=1, mode="determinate")
        self.progress.grid(row=0, column=0, sticky="ew", padx=(0, 8))
        self.log_button = ttk.Button(box, text="Show scan log", command=self.toggle_scan_log)
        self.log_button.grid(row=0, column=1, sticky="e")
        frame.grid_remove()

    def toggle_scan_log(self) -> None:
        opened = bool(self.log_frame.winfo_manager())
        if opened:
            self.log_frame.grid_remove()
        else:
            self.log_frame.grid()
            self.log.see("end")
        self.log_button.configure(text="Show scan log" if opened else "Hide scan log")
        refresh_mc_button(self.log_button)

    def write_log(self, message: str) -> None:
        self.log.configure(state="normal")
        self.log.insert("end", f"{datetime.now():%H:%M:%S}  {message}\n")
        lines = int(self.log.index("end-1c").split(".")[0]) - 1
        if lines > 200:
            self.log.delete("1.0", f"{lines - 199}.0")
        self.log.see("end")
        self.log.configure(state="disabled")

    def start(self) -> None:
        if self.closing or any((self.session, self.page_future, self.export_future, self.open_future)):
            return
        try:
            options = ScanOptions.parse(
                self.first_ip.get(), self.last_ip.get(),
                self.java_port.get() if self.use_java.get() else None,
                self.bedrock_port.get() if self.use_bedrock.get() else None,
                self.timeout.get(), self.workers.get(),
                custom_port=self.custom_port.get() if self.use_custom_port.get() else None,
            )
        except ValueError as error:
            messagebox.showerror("Scan settings", str(error), parent=self.root)
            return

        try:
            store = ResultStore(self.library)
        except (OSError, sqlite3.Error) as error:
            messagebox.showerror("Scan results", str(error), parent=self.root)
            return
        if self.result_store is not None:
            self.result_store.close()
        self.result_store = store
        self.last_scan_options = options
        self.found = 0
        self.failed_page_at = None
        self.render_page(ResultPage())
        self.started_at = datetime.now().strftime("%Y-%m-%d %H:%M")
        self.start_session(ScanSession(options, store), options.size, "Scanning", "IPs",
                           f"Checking {options.first} through {options.last} ({options.size:,} IPs).")

    @property
    def refreshing(self) -> bool:
        return self.session is not None and self.session.refresh_count is not None

    def refresh(self, selected: tuple[int, ...] = ()) -> None:
        if self.closing or not self.found or any((self.session, self.page_future, self.export_future, self.open_future)):
            return
        options, store = self.last_scan_options, self.result_store
        if options is None or store is None:
            return
        session = ScanSession(options, store, refresh_count=self.found, refresh_rows=selected)
        count = len(selected) or self.found
        self.start_session(session, count, "Refreshing", "servers", f"Refreshing {count:,} servers.")

    def refresh_selected(self) -> None:
        if selected := self.table.selection():
            self.refresh(tuple(int(row) for row in selected))

    def start_session(self, session: ScanSession, total: int, state: str, unit: str, message: str) -> None:
        self.checked, self.total, self.elapsed = 0, total, 0
        self.sent = self.received = 0
        self.started = time.monotonic()
        self.progress_unit = unit
        self.progress.configure(value=0, maximum=self.total)
        self.tabs.select(self.results_tab)
        self.state = state
        self.session = session
        self.write_log(message)
        self.update_controls()
        self.update_status()
        session.start()

    def pause(self) -> None:
        if self.session is None or self.state == "Stopping":
            return
        paused = self.state != "Paused"
        self.session.pause(paused)
        operation = "Refresh" if self.refreshing else "Scan"
        self.state = "Paused" if paused else ("Refreshing" if self.refreshing else "Scanning")
        self.write_log("Paused. Checks already in progress can finish." if paused else f"{operation} resumed.")
        self.update_controls()
        self.update_status()

    def stop(self) -> None:
        if self.session is None or self.state == "Stopping":
            return
        self.session.stop()
        self.state = "Stopping"
        self.update_controls()
        self.update_status()

    def poll(self) -> None:
        self.poll_id = None
        controls_changed = False
        if self.session is not None:
            progress = self.session.progress()
            self.checked = progress.checked
            if not self.refreshing:
                controls_changed = controls_changed or (self.found == 0 and progress.found > 0)
                self.found = progress.found
            self.sent, self.received = progress.sent, progress.received
            if progress.outcome is not None:
                self.finish(progress)
                controls_changed = True

        if self.page_future is not None and self.page_future.done():
            future, self.page_future = self.page_future, None
            try:
                page = future.result()
            except (OSError, sqlite3.Error) as error:
                self.failed_page_at = self.found
                if not self.closing:
                    self.write_log(f"Could not read results. {error}")
            else:
                if not self.closing and page.filters == self.filters:
                    self.render_page(page)
            controls_changed = True

        if self.export_future is not None and self.export_future.done():
            future, self.export_future = self.export_future, None
            try:
                future.result()
            except (OSError, sqlite3.Error) as error:
                if not self.closing:
                    messagebox.showerror(self.export_title, str(error), parent=self.root)
            else:
                self.write_log(f"{self.export_verb} {self.export_count:,} results to {self.export_path.name}.")
            controls_changed = True

        if self.open_future is not None and self.open_future.done():
            self.finish_open_scan()
            controls_changed = True

        if not self.closing:
            self.poll_saved_servers()
            if self.monitor is not None and (messages := self.monitor.poll()):
                for message in messages:
                    self.write_log(message)
                if self.alert_popup is not None and self.alert_popup.winfo_exists():
                    self.alert_popup.destroy()
                self.alert_popup = show_alert(self.root, messages)

        if self.closing:
            if self.close_if_idle():
                return
        elif self.filters_due is not None and time.monotonic() >= self.filters_due and self.page_future is None:
            if not self.refreshing and self.open_future is None:
                self.filters_due = None
                self.request_page(self.found, sort=self.page.sort, reverse=self.page.reverse, live=self.page.live)
        elif self.page.live and self.page.through < self.found and self.failed_page_at != self.found and self.filters_due is None:
            self.follow_results()
        if controls_changed:
            self.update_controls()
        self.update_status()
        self.poll_id = self.root.after(120, self.poll)

    def finish(self, progress: ScanProgress) -> None:
        options = self.session.options
        refreshing = self.refreshing
        self.elapsed = int(time.monotonic() - self.started)
        self.session = None
        self.state = progress.outcome
        if refreshing:
            self.state = "Refreshed" if self.state == "Complete" else f"Refresh {self.state.lower()}"
            self.write_log(f"{self.state}. Servers checked {self.checked:,} / {self.total:,}. Replied {progress.found:,}.")
        else:
            self.write_log(f"{self.state}. IPs checked {self.checked:,} / {self.total:,}. Servers found {self.found:,}.")
        self.write_log(f"Traffic {format_bytes(self.sent)} sent and {format_bytes(self.received)} received.")
        if progress.error:
            self.write_log(progress.error)
        if refreshing:
            self.request_page(self.found, sort=self.page.sort, reverse=self.page.reverse, live=self.page.live)
            return
        try:
            save_record(self.history_path, ScanRecord(
                self.started_at, options, self.checked, self.found, self.elapsed, self.state
            ))
            self.load_history()
        except (OSError, sqlite3.Error) as error:
            self.write_log(f"Could not save history. {error}")

    def update_end_entry(self, *_args) -> None:
        enabled = self.session is None and "/" not in self.first_ip.get()
        self.last_entry.configure(state="normal" if enabled else "disabled")

    def update_controls(self) -> None:
        busy = self.session is not None
        scanning = busy and self.state != "Stopping"
        pause_label = "Resume" if self.state == "Paused" else "Pause"
        pause_icon = self.icons["start" if self.state == "Paused" else "pause"]
        idle_state = "disabled" if busy else "normal"
        active_state = "normal" if scanning else "disabled"
        start_state = "normal" if not busy and not any((self.page_future, self.export_future, self.open_future)) else "disabled"
        refresh_state = "normal" if self.found and start_state == "normal" else "disabled"
        export_state = "normal" if self.found and not any((self.export_future, self.open_future, self.refreshing)) else "disabled"
        copy_state = "normal" if self.table.selection() else "disabled"
        add_state = "normal" if copy_state == "normal" and os.name == "nt" else "disabled"
        notes_state = "normal" if self.library and copy_state == "normal" else "disabled"
        self.start_button.configure(state=start_state)
        self.pause_button.configure(text=pause_label, image=pause_icon, state=active_state)
        refresh_mc_button(self.pause_button)
        self.stop_button.configure(state=active_state)
        self.refresh_button.configure(state=refresh_state)
        self.export_button.configure(state=export_state)
        self.add_button.configure(state=add_state)
        self.notes_button.configure(state=notes_state)
        self.file_menu.entryconfigure(0, state=export_state)
        self.file_menu.entryconfigure(1, state=refresh_state)
        self.file_menu.entryconfigure(2, state=start_state)
        self.scan_menu.entryconfigure(0, state=start_state)
        self.scan_menu.entryconfigure(1, label=pause_label, state=active_state)
        self.scan_menu.entryconfigure(2, state=active_state)
        self.scan_menu.entryconfigure(3, state=refresh_state)
        self.scan_menu.entryconfigure(4, state=refresh_state if self.table.selection() else "disabled")
        self.tools_menu.entryconfigure(0, state=copy_state)
        self.tools_menu.entryconfigure(3, state=add_state)
        self.tools_menu.entryconfigure(4, state=copy_state)
        self.tools_menu.entryconfigure(5, state=notes_state)
        self.settings_menu.entryconfigure(0, state=idle_state)
        self.history_button.configure(state="normal" if not busy and self.history_table.selection() else "disabled")
        for widget in self.settings_controls:
            widget.configure(state=idle_state)
        custom_active = self.use_custom_port.get()
        for enabled, widget in self.port_controls:
            active = enabled.get() and (enabled is self.use_custom_port or not custom_active)
            widget.configure(state="normal" if not busy and active else "disabled")
        self.update_end_entry()
        self.update_page_controls()

    def update_status(self) -> None:
        if self.session is not None:
            self.elapsed = int(time.monotonic() - self.started)
        self.progress.configure(value=self.checked)
        self.status_text.set(self.state)
        self.progress_text.set(f"{self.checked:,} / {self.total:,} {self.progress_unit}")
        self.servers_text.set(f"Servers {self.found:,}")
        minutes, seconds = divmod(self.elapsed, 60)
        self.elapsed_text.set(f"{minutes:02d}:{seconds:02d}")
        now = time.monotonic()
        if now >= self.next_memory_sample:
            ram = working_set_bytes()
            self.ram_text.set("RAM —" if ram is None else f"RAM {format_bytes(ram)}")
            self.next_memory_sample = now + 0.5
        self.traffic_text.set(f"Traffic {format_bytes(self.sent + self.received)}")

    def update_page_controls(self) -> None:
        ready = self.page_future is None and self.open_future is None and not self.refreshing and self.filters_due is None
        last = self.page.offset + len(self.page.rows)
        self.prev_button.configure(state="normal" if ready and self.page.offset > 0 else "disabled")
        self.next_button.configure(state="normal" if ready and last < self.page.total else "disabled")
        self.live_button.configure(state="normal" if ready and self.found and (
            not self.page.live or self.failed_page_at is not None
        ) else "disabled")
        first = self.page.offset + 1
        self.page_text.set(f"{first:,}–{last:,} / {self.page.total:,}" if last else "0 matches" if self.found else "")

    def request_page(
        self, through: int, offset: int = 0, *, sort: str | None = None, reverse: bool = False,
        after: PageKey | None = None, previous: bool = False, live: bool = False,
    ) -> None:
        if self.result_store is None or self.page_future is not None or self.open_future is not None or self.closing or self.refreshing:
            return
        store = self.result_store
        filters = self.filters

        def read() -> ResultPage:
            rows, total = store.read_page(through, sort=sort, reverse=reverse ^ (previous or live),
                                          after=after, cancel=self.cancel_io, filters=filters)
            for row in rows:
                server_images(row.server.icon_png)
            if previous or live:
                rows.reverse()
            start = total - len(rows) if live else offset
            if previous:
                start -= len(rows)
            return ResultPage(total, start, tuple(rows), sort, reverse, live, through, filters)

        self.failed_page_at = None
        self.page_future = self.io.submit(read)
        self.update_controls()

    def follow_results(self) -> None:
        self.request_page(self.found, live=True)

    def move_page(self, previous: bool) -> None:
        page = self.page
        if not page.rows or self.filters_due is not None:
            return
        offset = page.offset if previous else page.offset + len(page.rows)
        if (previous and offset == 0) or (not previous and offset >= page.total):
            return
        anchor = page.rows[0] if previous else page.rows[-1]
        self.request_page(page.through, offset, sort=page.sort, reverse=page.reverse, after=anchor.key, previous=previous)

    def sort_results(self, column: str) -> None:
        if self.found:
            self.request_page(self.found, sort=column, reverse=self.page.sort == column and not self.page.reverse)

    def render_page(self, page: ResultPage) -> None:
        self.page = page
        current = {str(row.id): row.server for row in page.rows}
        notes = {str(row.id): row.notes for row in page.rows}
        removed = self.results.keys() - current.keys()
        if removed:
            self.table.delete(*removed)
            for row in removed:
                self.row_photos.pop(row, None)
        for index, (row, server) in enumerate(current.items()):
            tags = ("alternate",) if index % 2 else ()
            old = self.results.get(row)
            if old == server and self.notes.get(row) == notes[row]:
                self.table.item(row, tags=tags)
                continue
            online = "—" if server.players_online is None else str(server.players_online)
            maximum = "—" if server.players_max is None else str(server.players_max)
            ping = server.ping_ms if server.responding else "No reply"
            values = (server.address, server.edition, "★" if notes[row].favorite else "",
                      "Yes" if server.endpoint in self.saved_addresses else "",
                      server.version or "—", f"{online} / {maximum}", ping, server.motd, display_time(server.checked_at))
            if old is None or old.icon_png != server.icon_png:
                self.row_photos[row] = self.icon_photos(server.icon_png)
            image = self.row_photos[row][0]
            card = self.server_card(server, notes[row].favorite)
            if old is None:
                self.table.insert("", "end", iid=row, tags=tags, values=values, image=image, text=card)
            else:
                self.table.item(row, tags=tags, values=values, image=image, text=card)
        self.results = current
        self.notes = notes
        self.table.set_children("", *current)
        if page.live and page.rows and not self.table.selection():
            self.table.see(str(page.rows[-1].id))
        elif not page.live:
            self.table.yview_moveto(0)
        for name, label, _, _ in RESULT_COLUMNS:
            marker = " ▼" if page.reverse else " ▲"
            self.table.heading(name, text=label + (marker if name == page.sort else ""))
        if not self.detailed_results.get():
            self.table.heading("#0", text="Server" + (marker if page.sort == "address" else ""))
        self.select_server()

    def create_server_photos(self, png: bytes | None) -> tuple[ImageTk.PhotoImage, ImageTk.PhotoImage]:
        small, large = server_images(png)
        padded = Image.new("RGBA", (small.width + 12, small.height))
        padded.alpha_composite(small, (6, 0))
        return ImageTk.PhotoImage(padded, master=self.root), ImageTk.PhotoImage(large, master=self.root)

    def select_server(self, _event: tk.Event | None = None) -> None:
        row = self.focused_server_row()
        server = self.results.get(row)
        message = server.motd if server else ""
        if server and not server.responding:
            message = f"No reply. Last message: {message}" if message else "No reply"
        self.message.set(message)
        self.server_preview.configure(image=self.row_photos[row][1] if server else self.empty_preview)
        self.update_controls()

    def focused_server_row(self) -> str:
        selection = self.table.selection()
        focus = self.table.focus()
        return focus if focus in selection else (selection[0] if selection else "")

    def copy_row(self, event: tk.Event) -> None:
        if self.result_cell(event) == "players":
            return
        row = self.table.identify_row(event.y)
        if row:
            self.table.selection_set(row)
            self.table.focus(row)
            self.copy_server()

    def copy_server(self, row: str = "") -> None:
        server = self.results.get(row or self.focused_server_row())
        if server:
            self.root.clipboard_clear()
            self.root.clipboard_append(server.address)
            self.write_log(f"Copied {server.address}.")

    def add_to_minecraft(self, rows: tuple[str, ...] = ()) -> None:
        if self.closing or os.name != "nt":
            return
        selected = tuple(self.results[row] for row in (rows or self.table.selection()) if row in self.results)
        if selected:
            MinecraftImportDialog(self.root, self.io, self.game_directory, selected)

    def open_saved_servers(self) -> None:
        if not self.closing:
            SavedServersDialog(self.root, self.io, self.game_directory, self.monitor_saved)

    def open_operator_panel(self, row: str = "") -> None:
        if self.closing:
            return
        server = self.results.get(row or self.focused_server_row())
        if self.operator_dialog is None or not self.operator_dialog.window.winfo_exists():
            defaults = self.operator_dialog.ssh_defaults if self.operator_dialog is not None else SSHLogin()
            self.operator_dialog = OperatorDialog(self.root, self.history_path.with_name("operator-known-hosts"), defaults,
                                                  game_directory=Path(self.game_directory.get()))
        else:
            self.operator_dialog.window.deiconify()
            self.operator_dialog.window.lift()
            self.operator_dialog.window.focus_set()
        if server is not None:
            self.operator_dialog.suggest_ssh_host(server.ip)

    def result_cell(self, event: tk.Event) -> str:
        if self.table.identify_region(event.x, event.y) != "cell":
            return ""
        column = self.table.identify_column(event.x)
        return self.table.column(column, "id") if column else ""

    def result_cursor(self, event: tk.Event) -> None:
        cursor = "hand2" if self.result_cell(event) == "players" else ""
        if self.table.cget("cursor") != cursor:
            self.table.configure(cursor=cursor)

    def open_result_cell(self, event: tk.Event) -> None:
        if event.state & 0x0005:  # Keep Shift and Control available for row selection.
            return
        column, row = self.result_cell(event), self.table.identify_row(event.y)
        if column == "players":
            self.open_players(row)

    def focus_search(self) -> None:
        self.tabs.select(self.results_tab)
        self.search_entry.focus_set()

    def change_filters(self, filters: ResultFilters) -> None:
        updated = replace(filters, text=self.search.get().strip())
        if self.filters == updated:
            return
        self.filters = updated
        self.filters_due = time.monotonic() + 0.18
        advanced = replace(updated, text="") != ResultFilters()
        self.filters_button.configure(text="Filters (on)…" if advanced else "Filters…")
        refresh_mc_button(self.filters_button)
        self.update_page_controls()

    def clear_filters(self) -> None:
        self.search.set("")
        self.change_filters(ResultFilters())

    def show_server_menu(self, event: tk.Event) -> None:
        row = self.table.identify_row(event.y)
        if row not in self.results:
            return
        if row not in self.table.selection():
            self.table.selection_set(row)
        self.table.focus(row)
        chosen = tuple(int(item) for item in self.table.selection())
        menu = self.result_menu
        menu.delete(0, "end")
        refresh_state = "normal" if not self.refresh_button.instate(("disabled",)) else "disabled"
        menu.add_command(label="Refresh This Server", state=refresh_state, command=lambda: self.refresh((int(row),)))
        if len(chosen) > 1:
            menu.add_command(label="Refresh Selected", state=refresh_state, command=lambda: self.refresh(chosen))
        menu.add_command(label="Copy Address", command=lambda: self.copy_server(row))
        menu.add_command(label="Online Players…", command=lambda: self.open_players(row))
        menu.add_command(label="Add to Minecraft…", command=lambda: self.add_to_minecraft((row,)),
                         state="normal" if os.name == "nt" else "disabled")
        menu.add_command(label="Monitoring…", command=lambda: self.monitor_result(row))
        menu.add_command(label="Operator Panel…", command=lambda: self.open_operator_panel(row))
        menu.add_separator()
        notes_state = "normal" if self.library else "disabled"
        label = "Remove from Favorites" if self.notes[row].favorite else "Add to Favorites"
        menu.add_command(label=label, state=notes_state, command=lambda: self.toggle_favorite(row))
        menu.add_command(label="Edit Tags and Note…", state=notes_state, command=lambda: self.edit_server_notes(row))
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()

    def toggle_favorite(self, row: str) -> None:
        server, notes = self.results.get(row), self.notes.get(row)
        if server is not None and notes is not None:
            self.save_server_notes(server.endpoint, replace(notes, favorite=not notes.favorite))

    def edit_server_notes(self, row: str = "") -> None:
        row = row or self.focused_server_row()
        server = self.results.get(row)
        if server is not None and self.library is not None:
            show_notes(self.root, server.address, self.notes[row], lambda notes: self.save_server_notes(server.endpoint, notes))

    def save_server_notes(self, endpoint: Endpoint, notes: ServerNotes) -> bool:
        if self.library is None:
            return False
        try:
            self.library.save(endpoint, notes)
        except (OSError, sqlite3.Error):
            messagebox.showerror("Server Notes", "Could not save your notes.", parent=self.root)
            return False
        for row, server in self.results.items():
            if server.endpoint == endpoint:
                self.notes[row] = notes
                self.table.set(row, "favorite", "★" if notes.favorite else "")
                self.table.item(row, text=self.server_card(server, notes.favorite))
        self.filters_due = time.monotonic()
        return True

    def poll_saved_servers(self) -> None:
        directory = self.game_directory.get().strip()
        if self.saved_future is not None and self.saved_future.done():
            future, self.saved_future = self.saved_future, None
            result = future.result()
            if result is not None and directory == self.saved_read_directory:
                self.saved_signature, self.saved_addresses = result
                for row, server in self.results.items():
                    self.table.set(row, "saved", "Yes" if server.endpoint in self.saved_addresses else "")
        if self.results and self.saved_future is None and time.monotonic() >= self.next_saved_read:
            self.saved_read_directory = directory
            self.next_saved_read = time.monotonic() + 1
            self.saved_future = self.io.submit(saved_java_addresses, Path(directory), self.saved_signature)

    def open_players(self, row: str = "") -> None:
        row = row or self.focused_server_row()
        server = self.results.get(row)
        store = self.result_store
        if self.closing or server is None or store is None:
            return

        def save(players: PlayerList) -> None:
            if store is not self.result_store or self.closing or self.refreshing:
                return
            try:
                store.set_player_list(int(row), players)
            except (OSError, sqlite3.Error):
                self.write_log("Could not save the refreshed player list.")
            else:
                if row in self.results:
                    self.results[row] = replace(self.results[row], player_list=players)

        PlayersDialog(self.root, self.io, server, save)

    def monitor_result(self, row: str = "") -> None:
        server = self.results.get(row or self.focused_server_row())
        self.open_monitor(self.root, server.endpoint if server else None)

    def monitor_saved(self, window: tk.Toplevel, name: str, address: str) -> None:
        try:
            host, port = java_address(address.strip())
        except ValueError:
            messagebox.showerror("Saved Servers", "Edit this server to use a valid hostname or IP address and port.",
                                 parent=window)
            return
        self.open_monitor(window, Endpoint(host, port, "Java"), name)

    def open_monitor(self, parent: tk.Misc, endpoint: Endpoint | None, name: str = "") -> None:
        if self.closing:
            return
        if self.monitor is None:
            messagebox.showerror("Monitoring", "Could not open the monitoring database.", parent=parent)
            return
        MonitorDialog(parent, self.io, self.monitor, endpoint, name)

    def export(self) -> None:
        if not self.found or any((self.export_future, self.open_future, self.closing, self.refreshing)):
            return
        filename = filedialog.asksaveasfilename(
            parent=self.root, title="Export server results", initialfile="minecraft-servers.csv",
            defaultextension=".csv", filetypes=[("CSV files", "*.csv")],
        )
        if filename:
            self.export_title, self.export_verb = "Export CSV", "Exported"
            self.export_path, self.export_count = Path(filename), self.found
            servers = self.result_store.servers(self.found, self.page.sort, self.page.reverse, self.cancel_io)
            self.export_future = self.io.submit(export_csv, self.export_path, servers, self.cancel_io)
            self.write_log(f"Exporting {self.export_count:,} results.")
            self.update_controls()

    def save_current_scan(self) -> None:
        if self.closing or not self.found or any((self.session, self.page_future, self.export_future, self.open_future)):
            return
        filename = filedialog.asksaveasfilename(
            parent=self.root, title="Save Scan", initialfile="minecraft-servers.mcscan",
            defaultextension=".mcscan", filetypes=[("Finder scan", "*.mcscan")],
        )
        if filename:
            self.export_title, self.export_verb = "Save Scan", "Saved"
            self.export_path, self.export_count = Path(filename), self.found
            self.export_future = self.io.submit(save_scan, self.export_path, self.result_store, self.found,
                                                self.last_scan_options, self.cancel_io)
            self.write_log(f"Saving {self.found:,} results.")
            self.update_controls()

    def open_scan(self) -> None:
        if self.closing or any((self.session, self.page_future, self.export_future, self.open_future)):
            return
        filename = filedialog.askopenfilename(parent=self.root, title="Open Scan",
                                             filetypes=[("Finder scan", "*.mcscan"), ("All files", "*.*")])
        if filename:
            self.open_path = Path(filename)
            self.open_future = self.io.submit(load_scan, self.open_path, self.library, self.cancel_io)
            self.write_log(f"Opening {self.open_path.name}.")
            self.update_controls()

    def finish_open_scan(self) -> None:
        job, self.open_future = self.open_future, None
        try:
            scan = job.result()
        except (OSError, ValueError, sqlite3.Error) as error:
            if not self.closing:
                messagebox.showerror("Open Scan", str(error), parent=self.root)
            return
        if self.closing:
            scan.store.close()
            return
        if self.result_store is not None:
            self.result_store.close()
        self.result_store = scan.store
        self.last_scan_options = scan.options
        self.found = scan.found
        self.checked = self.total = self.elapsed = self.sent = self.received = 0
        self.state, self.progress_unit = "Loaded", "IPs"
        self.set_settings(scan.options)
        self.render_page(ResultPage())
        self.tabs.select(self.results_tab)
        self.request_page(self.found)
        self.write_log(f"Opened {self.found:,} results from {self.open_path.name}.")

    def load_history(self) -> None:
        try:
            self.records = load_records(self.history_path)
        except (OSError, sqlite3.Error, ValueError) as error:
            self.write_log(f"Could not read history. {error}")
            return
        self.history_table.delete(*self.history_table.get_children())
        for index, record in enumerate(self.records):
            first, last = record.options.first, record.options.last
            span = str(first) if first == last else f"{first} – {last}"
            self.history_table.insert("", "end", iid=str(index), tags=("alternate",) if index % 2 else (), values=(
                record.started_at, span, f"{record.checked:,} / {record.options.size:,}", record.found, record.outcome
            ))

    def restore_history_settings(self) -> None:
        rows = self.history_table.selection()
        if rows and self.session is None:
            options = self.records[int(rows[0])].options
            self.set_settings(options)
            self.write_log("Loaded settings from the selected scan.")

    def reset_settings(self) -> None:
        if self.session is None:
            from .confirmation import confirm_reset
            if not confirm_reset(self.root, "Reset all scan settings to their defaults?"):
                return
            loopback = IPv4Address("127.0.0.1")
            self.set_settings(ScanOptions(loopback, loopback, DEFAULT_JAVA_PORT, DEFAULT_BEDROCK_PORT,
                                          DEFAULT_TIMEOUT_MS, DEFAULT_WORKERS))

    def set_settings(self, options: ScanOptions) -> None:
        self.first_ip.set(str(options.first))
        self.last_ip.set(str(options.last))
        self.use_java.set(options.java_port is not None)
        self.use_bedrock.set(options.bedrock_port is not None)
        self.use_custom_port.set(False)
        self.java_port.set(str(options.java_port or DEFAULT_JAVA_PORT))
        self.bedrock_port.set(str(options.bedrock_port or DEFAULT_BEDROCK_PORT))
        self.custom_port.set("")
        self.timeout.set(str(options.timeout_ms))
        self.workers.set(str(options.workers))
        self.update_controls()

    def help(self) -> None:
        messagebox.showinfo(
            "How to scan",
            "Enter an IPv4 CIDR in Start IP or CIDR, or enter both endpoints. Use the same IP twice to check one host.\n\n"
            "Choose the editions and ports, then choose Start. Pause lets checks already in progress finish.\n\n"
            "Refresh Servers updates the results from the current scan. Use Prev, Next and Live to browse them. "
            "Export CSV saves all results collected so far.\n\n"
            "Search and Filters narrow the whole scan. Use File to save or open a scan, including its last check times.\n\n"
            "Select servers with Ctrl or Shift and choose Add to Minecraft to save them in the game. "
            "Saved Servers opens the Java multiplayer list for editing.\n\n"
            "Click a Players count for published names. Right-click a result to refresh it, edit notes or open monitoring.\n\n"
            "RAM shows memory in use by the app. Traffic shows scan data sent and received.",
            parent=self.root,
        )

    def about(self) -> None:
        messagebox.showinfo("About", f"Minecraft Server Finder · Theme Preview {__version__}\nJava and Bedrock server discovery",
                            parent=self.root)

    def update_restart_blocker(self) -> str:
        if self.session is not None:
            return "Stop the scan or wait for it to finish before updating."
        if self.export_future is not None or self.open_future is not None:
            return "Wait for the current file operation to finish before updating."
        if self.operator_dialog is not None and self.operator_dialog.window.winfo_exists():
            return self.operator_dialog.update_restart_blocker()
        return ""

    def close(self) -> None:
        self.closing = True
        self.cancel_io.set()
        if self.operator_dialog is not None and self.operator_dialog.window.winfo_exists():
            self.operator_dialog.close()
        self.stop()
        self.close_if_idle()

    def close_if_idle(self) -> bool:
        if any((self.session, self.page_future, self.export_future, self.open_future)):
            return False
        if self.poll_id is not None:
            self.root.after_cancel(self.poll_id)
            self.poll_id = None
        if self.monitor is not None:
            self.monitor.close()
        self.io.shutdown(wait=False, cancel_futures=True)
        if self.result_store is not None:
            self.result_store.close()
        self.root.destroy()
        return True
