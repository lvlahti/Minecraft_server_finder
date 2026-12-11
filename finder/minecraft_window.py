"""Import discoveries and manage the Java game's saved server list."""

from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from .minecraft import (
    JavaServerList,
    MinecraftImportError,
    SavedServer,
    add_java_servers,
    edit_java_server,
    load_java_servers,
    open_bedrock,
    remove_java_servers,
)
from .models import ServerStatus
from .theme import FACE, ROW_ALT

RELOAD_JAVA = "Refresh Multiplayer in Java to see the changes."
SAVED_COLUMNS = (
    ("name", "Name", 175),
    ("address", "Address", 238),
    ("port", "Port", 73),
    ("packs", "Resource packs", 117),
)


def choose_game_folder(window: tk.Toplevel, directory: tk.StringVar) -> bool:
    selected = filedialog.askdirectory(parent=window, title="Choose the Java game folder",
                                       initialdir=directory.get(), mustexist=True)
    if selected:
        directory.set(selected)
    return bool(selected)


def when_finished[T](window: tk.Toplevel, future: Future[T], callback: Callable[[Future[T]], None]) -> None:
    if not window.winfo_exists():
        return
    if future.done():
        callback(future)
        return

    pending: str | None = None

    def cancel(event: tk.Event) -> None:
        if event.widget is window and pending is not None:
            window.after_cancel(pending)

    def poll() -> None:
        nonlocal pending
        if future.done():
            pending = None
            window.unbind("<Destroy>", binding)
            callback(future)
        else:
            pending = window.after(70, poll)

    binding = window.bind("<Destroy>", cancel, add="+")
    pending = window.after(70, poll)


class MinecraftImportDialog:
    def __init__(self, parent: tk.Tk, io: ThreadPoolExecutor, directory: tk.StringVar,
                 selected: tuple[ServerStatus, ...]) -> None:
        self.io, self.directory = io, directory
        self.java = tuple(server for server in selected if server.edition == "Java")
        self.bedrock = tuple(server for server in selected if server.edition == "Bedrock")
        self.bedrock_index = 0
        self.saving = False

        self.window = tk.Toplevel(parent)
        self.window.configure(background=FACE)
        self.window.title("Add to Minecraft")
        self.window.transient(parent)
        self.window.resizable(False, False)
        self.window.protocol("WM_DELETE_WINDOW", self.close)
        panel = ttk.Frame(self.window, padding=12)
        panel.pack(fill="both", expand=True)
        if self.java:
            self.create_java_panel(panel)
        if self.bedrock:
            self.create_bedrock_panel(panel)
        self.close_button = ttk.Button(panel, text="Close", command=self.close)
        self.close_button.pack(anchor="e", pady=(8, 0))
        self.window.grab_set()

    def create_java_panel(self, panel: ttk.Frame) -> None:
        box = ttk.LabelFrame(panel, text=f"Java Edition ({len(self.java)})", padding=8)
        box.pack(fill="x", pady=(0, 6))
        box.columnconfigure(1, weight=1)
        ttk.Label(box, text="Game folder").grid(row=0, column=0, sticky="w", padx=(0, 6))
        self.folder_entry = ttk.Entry(box, textvariable=self.directory, width=36)
        self.folder_entry.grid(row=0, column=1, sticky="ew")
        self.browse_button = ttk.Button(box, text="Browse…",
                                       command=lambda: choose_game_folder(self.window, self.directory))
        self.browse_button.grid(row=0, column=2, padx=(4, 0))
        self.java_status = tk.StringVar(master=box, value="Choose the game folder used by your Java profile.")
        ttk.Label(box, textvariable=self.java_status, wraplength=365).grid(
            row=1, column=0, columnspan=3, sticky="w", pady=(4, 6)
        )
        self.java_button = ttk.Button(box, text="Add Servers", command=self.add_java)
        self.java_button.grid(row=2, column=0, columnspan=3, sticky="w")

    def create_bedrock_panel(self, panel: ttk.Frame) -> None:
        box = ttk.LabelFrame(panel, text=f"Bedrock Edition ({len(self.bedrock)})", padding=8)
        box.pack(fill="x", pady=(0, 6))
        self.bedrock_address = tk.StringVar(master=box)
        ttk.Label(box, textvariable=self.bedrock_address, wraplength=365).pack(anchor="w")
        self.bedrock_button = ttk.Button(box, text="Add in Bedrock", command=self.add_bedrock)
        self.bedrock_button.pack(anchor="w", pady=(6, 0))
        self.update_bedrock()

    def add_java(self) -> None:
        if self.saving:
            return
        directory = Path(self.directory.get().strip())
        if not directory.is_absolute():
            self.java_status.set("Choose an existing Java game folder.")
            return
        self.set_saving(True)
        self.java_status.set("Saving selected Java servers…")
        when_finished(self.window, self.io.submit(add_java_servers, directory, self.java), self.finish_java)

    def set_saving(self, saving: bool) -> None:
        self.saving = saving
        for widget in (self.java_button, self.close_button, self.browse_button, self.folder_entry):
            widget.configure(state="disabled" if saving else "normal")

    def finish_java(self, future: Future[int]) -> None:
        self.set_saving(False)
        try:
            added = future.result()
        except MinecraftImportError as error:
            self.java_status.set(str(error))
        except OSError:
            self.java_status.set("Could not save the Java server list. Check access to the game folder.")
        else:
            self.java_status.set(f"Added {added} of {len(self.java)}. {RELOAD_JAVA}")

    def add_bedrock(self) -> None:
        try:
            open_bedrock(self.bedrock[self.bedrock_index])
        except OSError:
            messagebox.showerror("Add to Minecraft", "Windows could not open Minecraft for Windows.", parent=self.window)
            return
        self.bedrock_index += 1
        self.update_bedrock()

    def update_bedrock(self) -> None:
        index, count = self.bedrock_index, len(self.bedrock)
        if index == count:
            self.bedrock_address.set(f"Sent {count} to Bedrock. Confirm the last server in the game.")
            self.bedrock_button.configure(state="disabled")
        else:
            server = self.bedrock[index]
            self.bedrock_address.set(f"{index + 1} of {count}  •  {server.address}\nConfirm each server in Minecraft.")

    def close(self) -> None:
        if not self.saving:
            self.window.destroy()


class SavedServersDialog:
    def __init__(self, parent: tk.Tk, io: ThreadPoolExecutor, directory: tk.StringVar,
                 monitor: Callable[[tk.Toplevel, str, str], None]) -> None:
        self.io, self.directory = io, directory
        self.monitor = monitor
        self.saved: JavaServerList | None = None
        self.rows: dict[str, SavedServer] = {}
        self.busy = False
        self.sort_column: str | None = None
        self.reverse = False

        self.window = tk.Toplevel(parent)
        self.window.configure(background=FACE)
        self.window.title("Saved Java Servers")
        self.window.transient(parent)
        self.window.minsize(550, 325)
        self.window.protocol("WM_DELETE_WINDOW", self.close)
        self.name = tk.StringVar(master=self.window)
        self.address = tk.StringVar(master=self.window)
        self.status = tk.StringVar(master=self.window)
        panel = ttk.Frame(self.window, padding=10)
        panel.pack(fill="both", expand=True)
        panel.columnconfigure(0, weight=1)
        panel.rowconfigure(1, weight=1)

        folder = ttk.Frame(panel)
        folder.grid(row=0, column=0, sticky="ew", pady=(0, 8))
        ttk.Label(folder, text="Game folder").pack(side="left", padx=(0, 6))
        self.browse_button = ttk.Button(folder, text="Browse…", command=self.browse)
        self.browse_button.pack(side="right", padx=(5, 0))
        ttk.Entry(folder, textvariable=self.directory, state="readonly").pack(side="left", fill="x", expand=True)

        table_frame = ttk.Frame(panel, relief="sunken", borderwidth=1)
        table_frame.grid(row=1, column=0, sticky="nsew")
        table_frame.columnconfigure(0, weight=1)
        table_frame.rowconfigure(0, weight=1)
        self.table = ttk.Treeview(table_frame, columns=[key for key, _, _ in SAVED_COLUMNS],
                                  show="headings", selectmode="extended", height=9)
        for key, label, width in SAVED_COLUMNS:
            self.table.heading(key, text=label, command=lambda column=key: self.sort_by(column))
            self.table.column(key, width=width, minwidth=65, stretch=key in ("name", "address"),
                              anchor="e" if key == "port" else "w")
        self.table.grid(row=0, column=0, sticky="nsew")
        self.table.bind("<<TreeviewSelect>>", self.select_server)
        self.table.bind("<Control-a>", self.select_all)
        self.table.tag_configure("alternate", background=ROW_ALT)
        vertical = ttk.Scrollbar(table_frame, command=self.table.yview)
        horizontal = ttk.Scrollbar(table_frame, orient="horizontal", command=self.table.xview)
        vertical.grid(row=0, column=1, sticky="ns")
        horizontal.grid(row=1, column=0, sticky="ew")
        self.table.configure(yscrollcommand=vertical.set, xscrollcommand=horizontal.set)

        editor = ttk.LabelFrame(panel, text="Edit selected server", padding=7)
        editor.grid(row=2, column=0, sticky="ew", pady=(8, 0))
        editor.columnconfigure(1, weight=1)
        editor.columnconfigure(3, weight=2)
        ttk.Label(editor, text="Name").grid(row=0, column=0, sticky="w", padx=(0, 5))
        self.name_entry = ttk.Entry(editor, textvariable=self.name)
        self.name_entry.grid(row=0, column=1, sticky="ew")
        ttk.Label(editor, text="Address").grid(row=0, column=2, sticky="w", padx=(8, 5))
        self.address_entry = ttk.Entry(editor, textvariable=self.address)
        self.address_entry.grid(row=0, column=3, sticky="ew")
        self.save_button = ttk.Button(editor, text="Save Edit", command=self.edit)
        self.save_button.grid(row=0, column=4, padx=(7, 0))

        controls = ttk.Frame(panel)
        controls.grid(row=3, column=0, sticky="ew", pady=(8, 0))
        self.remove_button = ttk.Button(controls, text="Remove Selected", command=self.remove)
        self.remove_button.pack(side="left")
        self.reload_button = ttk.Button(controls, text="Reload", command=self.load)
        self.reload_button.pack(side="left", padx=(5, 0))
        self.monitor_button = ttk.Button(controls, text="Monitoring…", command=self.open_monitor)
        self.monitor_button.pack(side="left", padx=(5, 0))
        self.close_button = ttk.Button(controls, text="Close", command=self.close)
        self.close_button.pack(side="right")
        ttk.Label(panel, textvariable=self.status, relief="sunken", padding=(5, 3), wraplength=510).grid(
            row=4, column=0, sticky="ew", pady=(8, 0)
        )
        self.window.grab_set()
        self.load()

    def browse(self) -> None:
        if not self.busy and choose_game_folder(self.window, self.directory):
            self.load()

    def load(self) -> None:
        if self.busy:
            return
        self.saved = None
        self.display_rows(())
        self.run(load_java_servers, Path(self.directory.get()), starting="Reading saved servers…")

    def run(self, operation: Callable[..., JavaServerList], *args, starting: str,
            completed: str = "", select: str = "") -> None:
        self.busy = True
        self.status.set(starting)
        self.update_controls()
        when_finished(self.window, self.io.submit(operation, *args),
                      lambda result: self.finish(result, completed, select))

    def finish(self, future: Future[JavaServerList], completed: str, select: str) -> None:
        self.busy = False
        try:
            saved = future.result()
        except MinecraftImportError as error:
            self.status.set(str(error))
        except OSError:
            self.status.set("Could not access the Java server list. Check the selected game folder.")
        else:
            self.saved = saved
            self.display_rows(saved.servers)
            if select in self.rows:
                self.table.selection_set(select)
                self.table.focus(select)
                self.table.see(select)
            self.select_server()
            count = len(saved.servers)
            self.status.set(completed or (f"{count:,} saved servers" if count else "No saved servers in this folder."))
        self.update_controls()

    def display_rows(self, servers: tuple[SavedServer, ...]) -> None:
        self.table.delete(*self.table.get_children())
        self.rows = {str(server.index): server for server in servers}
        for item, row in self.rows.items():
            values = (row.name, row.address, row.port if row.port is not None else "—", row.packs)
            self.table.insert("", "end", iid=item, values=values)
        self.order_rows()

    def sort_by(self, column: str) -> None:
        self.reverse = self.sort_column == column and not self.reverse
        self.sort_column = column
        self.order_rows()

    def order_rows(self) -> None:
        column = self.sort_column
        items = list(self.rows)
        if column == "port":
            items.sort(key=lambda item: self.rows[item].port or 0, reverse=self.reverse)
        elif column:
            items.sort(key=lambda item: getattr(self.rows[item], column).casefold(), reverse=self.reverse)
        self.table.set_children("", *items)
        for position, item in enumerate(items):
            self.table.item(item, tags=("alternate",) if position % 2 else ())
        for key, label, _ in SAVED_COLUMNS:
            marker = " ▼" if self.reverse else " ▲"
            self.table.heading(key, text=label + (marker if key == column else ""))

    def select_all(self, _event: tk.Event) -> str:
        self.table.selection_set(*self.table.get_children())
        return "break"

    def select_server(self, _event: tk.Event | None = None) -> None:
        selected = self.table.selection()
        row = self.rows.get(selected[0]) if len(selected) == 1 else None
        self.name.set(row.name if row else "")
        self.address.set(row.address if row else "")
        self.update_controls()

    def update_controls(self) -> None:
        selected = self.table.selection()
        available = not self.busy and self.saved is not None
        edit_state = "normal" if available and len(selected) == 1 else "disabled"
        for widget in (self.name_entry, self.address_entry, self.save_button):
            widget.configure(state=edit_state)
        self.monitor_button.configure(state=edit_state)
        self.remove_button.configure(state="normal" if available and selected else "disabled")
        for button in (self.browse_button, self.reload_button, self.close_button):
            button.configure(state="disabled" if self.busy else "normal")

    def open_monitor(self) -> None:
        selected = self.table.selection()
        if not self.busy and len(selected) == 1:
            row = self.rows[selected[0]]
            self.monitor(self.window, row.name, row.address)

    def edit(self) -> None:
        selected = self.table.selection()
        if not self.busy and self.saved is not None and len(selected) == 1:
            item = selected[0]
            self.run(edit_java_server, self.saved, int(item), self.name.get(), self.address.get(),
                     starting="Saving edit…", completed=f"Saved. {RELOAD_JAVA}", select=item)

    def remove(self) -> None:
        selected = tuple(int(item) for item in self.table.selection())
        if self.busy or self.saved is None or not selected:
            return
        if messagebox.askyesno("Remove Saved Servers", f"Remove {len(selected)} selected servers from this game folder?",
                               parent=self.window):
            self.run(remove_java_servers, self.saved, selected, starting="Removing selected servers…",
                     completed=f"Removed {len(selected)}. {RELOAD_JAVA}")

    def close(self) -> None:
        if not self.busy:
            self.window.destroy()
