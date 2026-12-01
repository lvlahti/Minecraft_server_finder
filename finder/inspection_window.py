"""Windows-style details for published players and a server's authentication settings."""

from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path
from struct import error as StructError
import tkinter as tk
from tkinter import filedialog, simpledialog, ttk

from .inspection import check_java_query, check_status
from .minecraft_window import when_finished
from .models import PlayerList, ServerStatus


def choose_auth_source(parent: tk.Tk, server: ServerStatus, check: Callable[[Path | None], None]) -> None:
    dialog = tk.Toplevel(parent)
    dialog.title("Check Auth Mode")
    dialog.transient(parent)
    dialog.resizable(False, False)
    panel = ttk.Frame(dialog, padding=12)
    panel.pack(fill="both", expand=True)
    ttk.Label(panel, text=server.address).pack(anchor="w")
    ttk.Label(panel, wraplength=415, text=(
        "Choose the active server.properties file for this direct server. For a proxy address "
        "or when the file is unavailable, choose Mark Unknown."
    )).pack(fill="x", pady=(5, 8))

    def finish(source: Path | None) -> None:
        dialog.destroy()
        check(source)

    def choose() -> None:
        filename = filedialog.askopenfilename(parent=dialog, title="Choose the active server.properties",
                                              filetypes=[("Server properties", "*.properties"), ("All files", "*.*")])
        if filename:
            finish(Path(filename))

    authorized = tk.BooleanVar(master=dialog)
    ttk.Checkbutton(panel, text="I have permission to check this direct server.", variable=authorized,
                    command=lambda: browse.configure(state="normal" if authorized.get() else "disabled")).pack(anchor="w")
    buttons = ttk.Frame(panel)
    buttons.pack(fill="x", pady=(10, 0))
    browse = ttk.Button(buttons, text="Choose File…", command=choose, state="disabled")
    browse.pack(side="left")
    ttk.Button(buttons, text="Mark Unknown", command=lambda: finish(None)).pack(side="left", padx=5)
    ttk.Button(buttons, text="Cancel", command=dialog.destroy).pack(side="right")
    dialog.grab_set()


class PlayersDialog:
    def __init__(self, parent: tk.Tk, io: ThreadPoolExecutor, server: ServerStatus,
                 save: Callable[[PlayerList], None]) -> None:
        self.io, self.server, self.save = io, server, save
        self.players = server.player_list
        self.query_port = server.port
        self.busy = False

        self.window = tk.Toplevel(parent)
        self.window.title("Online Players")
        self.window.transient(parent)
        self.window.minsize(468, 308)
        self.search = tk.StringVar(master=self.window)
        self.count = tk.StringVar(master=self.window)
        self.status = tk.StringVar(master=self.window, value="" if server.responding else "Showing the last status response.")
        panel = ttk.Frame(self.window, padding=10)
        panel.pack(fill="both", expand=True)
        panel.columnconfigure(0, weight=1)
        panel.rowconfigure(3, weight=1)

        ttk.Label(panel, text=f"{server.address}  •  {server.edition}").grid(row=0, column=0, sticky="w")
        ttk.Label(panel, textvariable=self.count, wraplength=445).grid(row=1, column=0, sticky="ew", pady=(4, 6))
        searchbar = ttk.Frame(panel)
        searchbar.grid(row=2, column=0, sticky="ew", pady=(0, 6))
        ttk.Label(searchbar, text="Search").pack(side="left", padx=(0, 6))
        entry = ttk.Entry(searchbar, textvariable=self.search)
        entry.pack(side="left", expand=True, fill="x")

        frame = ttk.Frame(panel, relief="sunken", borderwidth=1)
        frame.grid(row=3, column=0, sticky="nsew")
        frame.columnconfigure(0, weight=1)
        frame.rowconfigure(0, weight=1)
        self.table = ttk.Treeview(frame, columns=("name", "uuid"), show="headings", selectmode="extended", height=8)
        self.table.heading("name", text="Player")
        self.table.heading("uuid", text="UUID")
        self.table.column("name", width=158, minwidth=115)
        self.table.column("uuid", width=285, minwidth=275)
        self.table.grid(row=0, column=0, sticky="nsew")
        scrollbar = ttk.Scrollbar(frame, command=self.table.yview)
        scrollbar.grid(row=0, column=1, sticky="ns")
        self.table.configure(yscrollcommand=scrollbar.set)
        self.table.tag_configure("alternate", background="#f1f5f5")

        controls = ttk.Frame(panel)
        controls.grid(row=4, column=0, sticky="ew", pady=(8, 0))
        self.refresh_button = ttk.Button(controls, text="Refresh", command=self.refresh)
        self.refresh_button.pack(side="left")
        self.query_button = ttk.Button(controls, text="Query…", command=self.query)
        if server.edition == "Java":
            self.query_button.pack(side="left", padx=(5, 0))
        self.copy_button = ttk.Button(controls, text="Copy", command=self.copy)
        self.copy_button.pack(side="left", padx=(5, 0))
        ttk.Button(controls, text="Close", command=self.window.destroy).pack(side="right")
        ttk.Label(panel, textvariable=self.status, wraplength=445).grid(row=5, column=0, sticky="ew", pady=(5, 0))
        self.table.bind("<Control-c>", lambda _: self.copy())
        self.search.trace_add("write", self.render)
        self.render()
        self.window.grab_set()
        entry.focus_set()

    def render(self, *_args) -> None:
        count, total = len(self.players.players), self.players.total
        totals = f"{count:,} names received"
        totals += f" / {total:,} reported online" if total is not None else " • Online count unavailable"
        if not count:
            description = f"Player list unavailable • {totals}"
        else:
            source = "Status Ping sample" if self.players.source == "Status Ping" else "Query"
            description = f"{totals} • {source}"
            if total is not None and count < total:
                description += " • Partial"
            elif total is not None and count > total:
                description += " • Reported count differs"
        self.count.set(description)
        term = self.search.get().strip().casefold()
        self.table.delete(*self.table.get_children())
        self.visible = tuple(p for p in self.players.players if term in p.name.casefold() or term in p.uuid.casefold())
        for index, player in enumerate(self.visible):
            self.table.insert("", "end", iid=str(index), values=(player.name, player.uuid or "—"),
                              tags=("alternate",) if index % 2 else ())
        self.copy_button.configure(state="normal" if self.visible else "disabled")

    def copy(self) -> None:
        selected = self.table.selection()
        players = [self.visible[int(item)] for item in selected] if selected else self.visible
        if players:
            self.window.clipboard_clear()
            self.window.clipboard_append("\n".join(f"{p.name}\t{p.uuid}" if p.uuid else p.name for p in players))

    def set_busy(self, busy: bool) -> None:
        self.busy = busy
        state = "disabled" if busy else "normal"
        self.refresh_button.configure(state=state)
        self.query_button.configure(state=state)

    def refresh(self) -> None:
        if not self.busy:
            self.set_busy(True)
            self.status.set("Refreshing the status response…")
            when_finished(self.window, self.io.submit(check_status, self.server.endpoint), self.finish)

    def query(self) -> None:
        if self.busy or self.server.edition != "Java":
            return
        port = simpledialog.askinteger(
            "Java Query",
            f"Only query {self.server.address} with permission.\nEnter the UDP Query port enabled by the server operator.",
            parent=self.window, initialvalue=self.query_port, minvalue=1, maxvalue=65535,
        )
        if port is not None:
            self.query_port = port
            self.set_busy(True)
            self.status.set("Requesting the published Query list…")
            task = self.io.submit(check_java_query, self.server.endpoint, port)
            when_finished(self.window, task, self.finish)

    def finish(self, future: Future[ServerStatus | PlayerList | None]) -> None:
        self.set_busy(False)
        try:
            result = future.result()
        except (OSError, ValueError, StructError):
            result = None
        if result is None:
            self.status.set("No valid reply. Showing the previous result.")
            return
        self.players = result.player_list if isinstance(result, ServerStatus) else result
        self.save(self.players)
        self.status.set("")
        self.render()
