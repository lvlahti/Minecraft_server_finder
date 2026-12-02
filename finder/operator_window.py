"""The operator bridge window, using the main app's classic theme."""

from concurrent.futures import CancelledError, Future, ThreadPoolExecutor
from dataclasses import replace
from hashlib import sha256
from pathlib import Path
from secrets import token_urlsafe
import tkinter as tk
from tkinter import messagebox, ttk

from PIL import Image, ImageDraw, ImageTk

from .minecraft_window import when_finished
from .operator_bridge import (
    BridgeConnection,
    BridgeError,
    InventorySlot,
    KEY_PATTERN,
    OperatorPlayer,
    OperatorRoster,
    bridge_key,
    connect_ssh,
    fetch_heads,
    fetch_inventory,
    fetch_roster,
)
from .operator_ssh import SSHError, SSHHostKeyNeeded, SSHLogin
from .operator_ssh_window import SSHLoginDialog

PAGE_SIZE = 40


class OperatorDialog:
    def __init__(self, parent: tk.Tk, trust_file: Path, ssh_defaults: SSHLogin) -> None:
        self.window = tk.Toplevel(parent)
        self.window.title("Operator Panel")
        self.window.transient(parent)
        self.window.minsize(622, 412)
        self.window.protocol("WM_DELETE_WINDOW", self.close)
        self.io = ThreadPoolExecutor(max_workers=2, thread_name_prefix="finder-operator")
        self.trust_file = trust_file
        self.ssh_defaults = ssh_defaults
        self.ssh_task: Future[tuple[BridgeConnection, OperatorRoster]] | None = None
        self.connection: BridgeConnection | None = None
        self.roster: OperatorRoster | None = None
        self.avatar_future: Future[dict[str, Image.Image | None]] | None = None
        self.photos: dict[str, ImageTk.PhotoImage | None] = {}
        self.row_photos: dict[str, ImageTk.PhotoImage] = {}
        self.visible: dict[str, OperatorPlayer] = {}
        self.busy = False
        self.page = 0

        self.address = tk.StringVar(self.window, value="http://127.0.0.1:8765")
        self.key = tk.StringVar(self.window)
        self.show_key = tk.BooleanVar(self.window)
        self.search = tk.StringVar(self.window)
        self.summary = tk.StringVar(self.window)
        self.status = tk.StringVar(self.window, value="Enter your Bridge key. For a remote server, choose Connect via SSH.")
        self.page_status = tk.StringVar(self.window)

        panel = ttk.Frame(self.window, padding=10)
        panel.pack(fill="both", expand=True)
        panel.columnconfigure(0, weight=1)
        panel.rowconfigure(3, weight=1)
        settings = ttk.Labelframe(panel, text="Server connection", padding=8)
        settings.grid(row=0, column=0, sticky="ew")
        settings.columnconfigure(1, weight=1)
        ttk.Label(settings, text="Bridge URL").grid(row=0, column=0, sticky="w", padx=(0, 8), pady=(0, 5))
        self.address_entry = ttk.Entry(settings, textvariable=self.address)
        self.address_entry.grid(row=0, column=1, columnspan=3, sticky="ew", pady=(0, 5))
        ttk.Label(settings, text="Bridge key").grid(row=1, column=0, sticky="w", padx=(0, 8))
        self.key_entry = ttk.Entry(settings, textvariable=self.key, show="•")
        self.key_entry.grid(row=1, column=1, sticky="ew")
        self.show_check = ttk.Checkbutton(settings, text="Show key", variable=self.show_key, command=self.mask_key)
        self.show_check.grid(row=1, column=2, padx=(6, 0))
        setup = ttk.Frame(settings)
        setup.grid(row=2, column=0, columnspan=4, sticky="ew", pady=(6, 0))
        self.new_key = ttk.Button(setup, text="Generate Key", command=self.generate_key)
        self.new_key.pack(side="left")
        self.copy_hash = ttk.Button(setup, text="Copy Key Hash", command=self.copy_key_hash)
        self.copy_hash.pack(side="left", padx=(5, 0))
        self.ssh_button = ttk.Button(setup, text="Connect via SSH…", command=self.ask_for_ssh)
        self.ssh_button.pack(side="right")
        self.connect_button = ttk.Button(setup, text="Connect URL", command=self.connect)
        self.connect_button.pack(side="right", padx=(0, 5))
        self.disconnect_button = ttk.Button(setup, text="Disconnect", command=self.disconnect)
        self.disconnect_button.pack(side="right", padx=(0, 5))

        ttk.Label(panel, textvariable=self.summary, anchor="w").grid(row=1, column=0, sticky="ew", pady=(7, 0))
        searchbar = ttk.Frame(panel)
        searchbar.grid(row=2, column=0, sticky="ew", pady=(6, 5))
        ttk.Label(searchbar, text="Search players").pack(side="left", padx=(0, 6))
        self.search_entry = ttk.Entry(searchbar, textvariable=self.search)
        self.search_entry.pack(side="left", expand=True, fill="x")
        self.refresh_button = ttk.Button(searchbar, text="Refresh", command=self.refresh)
        self.refresh_button.pack(side="right", padx=(6, 0))

        frame = ttk.Frame(panel, relief="sunken", borderwidth=1)
        frame.grid(row=3, column=0, sticky="nsew")
        frame.rowconfigure(0, weight=1)
        frame.columnconfigure(0, weight=1)
        style = ttk.Style(self.window)
        style.configure("Operator.Treeview", rowheight=24)
        self.table = ttk.Treeview(frame, style="Operator.Treeview", columns=("name", "uuid", "ping"),
                                  show=("tree", "headings"), selectmode="browse", height=9)
        for column, title, width, stretch in (
            ("#0", "Avatar", 60, False), ("name", "Player", 130, True),
            ("uuid", "UUID", 255, True), ("ping", "Ping (ms)", 70, False),
        ):
            self.table.heading(column, text=title)
            self.table.column(column, width=width, minwidth=width, stretch=stretch,
                              anchor="e" if column == "ping" else "w")
        self.table.tag_configure("alternate", background="#f1f5f5")
        self.table.grid(row=0, column=0, sticky="nsew")
        scrollbar = ttk.Scrollbar(frame, command=self.table.yview)
        scrollbar.grid(row=0, column=1, sticky="ns")
        self.table.configure(yscrollcommand=scrollbar.set)

        controls = ttk.Frame(panel)
        controls.grid(row=4, column=0, sticky="ew", pady=(7, 0))
        self.copy_button = ttk.Button(controls, text="Copy UUID", command=self.copy_uuid)
        self.copy_button.pack(side="left")
        self.inventory_button = ttk.Button(controls, text="View Inventory…", command=self.view_inventory)
        self.inventory_button.pack(side="left", padx=(5, 0))
        ttk.Button(controls, text="Close", command=self.close).pack(side="right")
        self.next_button = ttk.Button(controls, text="Next", command=lambda: self.move_page(1))
        self.next_button.pack(side="right", padx=5)
        ttk.Label(controls, textvariable=self.page_status, width=13, anchor="center").pack(side="right")
        self.prev_button = ttk.Button(controls, text="Prev", command=lambda: self.move_page(-1))
        self.prev_button.pack(side="right")
        ttk.Label(panel, textvariable=self.status, wraplength=600).grid(row=5, column=0, sticky="ew", pady=(6, 0))

        fallback = Image.new("RGBA", (20, 20), "#bcc5c7")
        draw = ImageDraw.Draw(fallback)
        draw.rectangle((4, 3, 15, 15), fill="#d2dbdc", outline="#4e6265", width=2)
        draw.rectangle((7, 8, 8, 9), fill="#4e6265")
        draw.rectangle((11, 8, 12, 9), fill="#4e6265")
        draw.line((8, 12, 11, 12), fill="#4e6265")
        self.fallback = ImageTk.PhotoImage(fallback, master=self.window)
        self.table.bind("<<TreeviewSelect>>", lambda _event: self.update_controls())
        self.table.bind("<Control-c>", lambda _event: self.copy_uuid())
        self.key_entry.bind("<Return>", lambda _event: self.connect())
        self.address_entry.bind("<Return>", lambda _event: self.connect())
        self.search.trace_add("write", self.reset_page)
        self.render()
        self.key_entry.focus_set()

    def mask_key(self) -> None:
        self.key_entry.configure(show="" if self.show_key.get() else "•")

    def generate_key(self) -> None:
        if self.key.get() and not messagebox.askyesno("Generate Key", "Replace the key in this window?", parent=self.window):
            return
        self.key.set(token_urlsafe(32))
        self.status.set("Key generated. Copy Key Hash and set key-sha256 in the bridge's config.yml.")

    def copy_key_hash(self) -> None:
        key = self.key.get().strip()
        if not KEY_PATTERN.fullmatch(key):
            self.status.set("Enter a bridge key or choose Generate Key.")
            return
        self.copy_text(sha256(key.encode("ascii")).hexdigest())
        self.status.set("Key hash copied. Paste it into key-sha256 in the bridge's config.yml.")

    def copy_text(self, value: str) -> None:
        self.window.clipboard_clear()
        self.window.clipboard_append(value)

    def connect(self) -> None:
        if self.busy or self.connection is not None:
            return
        try:
            connection = BridgeConnection.parse(self.address.get(), self.key.get())
        except BridgeError as error:
            self.status.set(str(error))
            return
        self.show_key.set(False)
        self.mask_key()
        self.load_roster(connection, "Connecting…")

    def suggest_ssh_host(self, host: str) -> None:
        if not self.busy and self.connection is None and host and host != self.ssh_defaults.host:
            self.ssh_defaults = SSHLogin(host=host)

    def ask_for_ssh(self) -> None:
        if self.busy or self.connection is not None:
            return
        try:
            key = bridge_key(self.key.get())
        except BridgeError as error:
            self.status.set(str(error))
            self.key_entry.focus_set()
            return
        login = SSHLoginDialog(self.window, self.ssh_defaults).result
        if login is not None and self.window.winfo_exists():
            self.ssh_defaults = replace(login, secret="")
            self.show_key.set(False)
            self.mask_key()
            self.start_ssh(login, key)

    def start_ssh(self, login: SSHLogin, key: str, approval: SSHHostKeyNeeded | None = None) -> None:
        self.busy = True
        self.status.set(f"Connecting to {login.host} via SSH…")
        self.update_controls()
        self.ssh_task = self.io.submit(connect_ssh, login, key, self.trust_file, approval)
        when_finished(self.window, self.ssh_task, lambda task: self.finish_ssh(login, key, task))

    def finish_ssh(self, login: SSHLogin, key: str,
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
                self.start_ssh(login, key, approval)
                return
            self.status.set("SSH connection cancelled.")
            self.update_controls()
            return
        except (SSHError, BridgeError) as error:
            self.status.set(str(error))
            self.update_controls()
            return
        self.show_roster(connection, roster)

    def refresh(self) -> None:
        if self.connection is not None and not self.busy:
            self.photos = {key: photo for key, photo in self.photos.items() if photo is not None}
            self.load_roster(self.connection, "Refreshing players…")

    def load_roster(self, connection: BridgeConnection, status: str) -> None:
        self.busy = True
        self.status.set(status)
        self.update_controls()
        future = self.io.submit(fetch_roster, connection)
        when_finished(self.window, future, lambda task: self.finish_roster(connection, task))

    def finish_roster(self, connection: BridgeConnection, task: Future[OperatorRoster]) -> None:
        self.busy = False
        try:
            roster = task.result()
        except (BridgeError, SSHError) as error:
            suffix = " Showing the previous player list." if self.roster is not None else ""
            self.status.set(str(error) + suffix)
            self.update_controls()
            return
        self.show_roster(connection, roster)

    def show_roster(self, connection: BridgeConnection, roster: OperatorRoster) -> None:
        self.connection, self.roster = connection, roster
        detected = ", ".join(f"{name} {version}" for name, version in roster.plugins)
        text = f"{roster.server} · {roster.minecraft} · {len(roster.players):,} / {roster.maximum:,} online"
        self.summary.set(text + (f"\nDetected plugins: {detected}" if detected else ""))
        status = "Connected via SSH." if connection.ssh is not None else "Connected."
        if not roster.inventory_read:
            status += " Inventory viewing is disabled on this server."
        self.status.set(status)
        self.render()

    def disconnect(self) -> None:
        if self.connection is not None:
            self.connection.close()
        self.connection = None
        self.roster = None
        self.avatar_future = None
        self.photos.clear()
        self.key.set("")
        self.summary.set("")
        self.status.set("Disconnected.")
        self.search.set("")

    def close(self) -> None:
        if self.ssh_task is not None:
            self.ssh_task.add_done_callback(self.close_ssh_result)
        if self.connection is not None:
            self.connection.close()
        self.key.set("")
        self.connection = None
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

    def copy_uuid(self) -> None:
        if (player := self.selected_player()) is not None:
            self.copy_text(player.uuid)
            self.status.set(f"Copied UUID for {player.name}.")

    def update_controls(self) -> None:
        connected = self.connection is not None
        editing = not connected and not self.busy
        selected = self.selected_player() is not None
        inventory_enabled = bool(self.roster and self.roster.inventory_read)
        for widget in (self.address_entry, self.key_entry, self.show_check, self.new_key,
                       self.copy_hash, self.connect_button, self.ssh_button):
            widget.configure(state="normal" if editing else "disabled")
        for widget, enabled in (
            (self.disconnect_button, connected and not self.busy),
            (self.refresh_button, connected and not self.busy),
            (self.search_entry, connected),
            (self.copy_button, selected),
            (self.inventory_button, selected and inventory_enabled and not self.busy),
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
        selection = self.table.selection()
        self.table.delete(*self.table.get_children())
        self.visible.clear()
        self.row_photos.clear()
        offset = self.page * PAGE_SIZE
        for index, player in enumerate(matches[offset:offset + PAGE_SIZE]):
            self.visible[player.uuid] = player
            image = self.photos.get(player.texture) or self.fallback
            self.row_photos[player.uuid] = image
            self.table.insert("", "end", iid=player.uuid, image=image,
                              values=(player.name, player.uuid, player.ping),
                              tags=("alternate",) if index % 2 else ())
        if selection and selection[0] in self.visible:
            self.table.selection_set(selection[0])
            self.table.see(selection[0])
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

    def view_inventory(self) -> None:
        player = self.selected_player()
        if (self.busy or player is None or self.connection is None
                or self.roster is None or not self.roster.inventory_read):
            return
        self.busy = True
        self.status.set(f"Reading inventory for {player.name}…")
        self.update_controls()
        future = self.io.submit(fetch_inventory, self.connection, player.uuid)
        when_finished(self.window, future, lambda task: self.finish_inventory(player, task))

    def finish_inventory(self, player: OperatorPlayer, task: Future[tuple[InventorySlot, ...]]) -> None:
        self.busy = False
        self.update_controls()
        try:
            slots = task.result()
        except (BridgeError, SSHError) as error:
            self.status.set(str(error))
            return
        self.status.set(f"Inventory read for {player.name}.")
        show_inventory(self.window, player, slots)


def show_inventory(parent: tk.Toplevel, player: OperatorPlayer, slots: tuple[InventorySlot, ...]) -> None:
    window = tk.Toplevel(parent)
    window.title(f"Inventory — {player.name}")
    window.transient(parent)
    window.minsize(595, 298)
    panel = ttk.Frame(window, padding=10)
    panel.pack(fill="both", expand=True)
    panel.columnconfigure(0, weight=1)
    panel.rowconfigure(1, weight=1)
    description = f"{player.name}  ·  {len(slots)} occupied slots  ·  Read only" if slots else f"{player.name}  ·  Empty inventory"
    ttk.Label(panel, text=description).grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, 6))
    table = ttk.Treeview(panel, columns=("section", "slot", "item", "amount", "name"), show="headings", height=9)
    for column, title, width in (("section", "Section", 85), ("slot", "Slot", 65), ("item", "Item", 150),
                                 ("amount", "Count", 50), ("name", "Custom Name", 195)):
        table.heading(column, text=title)
        table.column(column, width=width, stretch=column in ("name", "item"), anchor="e" if column == "amount" else "w")
    table.tag_configure("alternate", background="#f1f5f5")
    for index, slot in enumerate(slots):
        table.insert("", "end", values=(slot.section, slot.slot, slot.item, slot.amount, slot.name),
                     tags=("alternate",) if index % 2 else ())
    table.grid(row=1, column=0, sticky="nsew")
    scrollbar = ttk.Scrollbar(panel, command=table.yview)
    scrollbar.grid(row=1, column=1, sticky="ns")
    table.configure(yscrollcommand=scrollbar.set)
    ttk.Button(panel, text="Close", command=window.destroy).grid(row=2, column=0, columnspan=2, sticky="e", pady=(8, 0))
    window.grab_set()
    window.bind("<Escape>", lambda _event: window.destroy())
