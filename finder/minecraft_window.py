"""Choose the destination for selected Java and Bedrock servers."""

from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from .minecraft import (
    Launcher,
    MinecraftImportError,
    add_java_servers,
    default_game_directory,
    installed_launchers,
    open_bedrock,
    open_launcher,
)
from .models import ServerStatus


class MinecraftImportDialog:
    def __init__(self, parent: tk.Tk, io: ThreadPoolExecutor, selected: tuple[ServerStatus, ...]) -> None:
        self.parent, self.io = parent, io
        self.java = tuple(server for server in selected if server.edition == "Java")
        self.bedrock = tuple(server for server in selected if server.edition == "Bedrock")
        self.bedrock_index = 0
        self.launchers: dict[str, Launcher] = {}
        self.saving = False

        self.window = tk.Toplevel(parent)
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
        self.launcher = tk.StringVar(master=box)
        self.directory = tk.StringVar(master=box, value=str(default_game_directory()))
        ttk.Label(box, text="Launcher").grid(row=0, column=0, sticky="w", padx=(0, 6))
        self.launcher_choice = ttk.Combobox(box, textvariable=self.launcher, state="readonly")
        self.launcher_choice.grid(row=0, column=1, sticky="ew")
        ttk.Button(box, text="Browse…", command=self.browse_launcher).grid(row=0, column=2, padx=(4, 0))
        ttk.Label(box, text="Game folder").grid(row=1, column=0, sticky="w", padx=(0, 6), pady=4)
        ttk.Entry(box, textvariable=self.directory, width=36).grid(row=1, column=1, sticky="ew")
        ttk.Button(box, text="Browse…", command=self.browse_directory).grid(row=1, column=2, padx=(4, 0))
        self.java_status = tk.StringVar(master=box, value="Close Java Edition and choose the game folder for the installation you play.")
        ttk.Label(box, textvariable=self.java_status, wraplength=365).grid(
            row=2, column=0, columnspan=3, sticky="w", pady=(4, 6)
        )
        self.java_button = ttk.Button(box, text="Add and Open Launcher", command=self.add_java)
        self.java_button.grid(row=3, column=0, columnspan=3, sticky="w")
        self.wait_for(self.io.submit(installed_launchers), self.show_launchers)

    def create_bedrock_panel(self, panel: ttk.Frame) -> None:
        box = ttk.LabelFrame(panel, text=f"Bedrock Edition ({len(self.bedrock)})", padding=8)
        box.pack(fill="x", pady=(0, 6))
        self.bedrock_address = tk.StringVar(master=box)
        ttk.Label(box, textvariable=self.bedrock_address, wraplength=365).pack(anchor="w")
        self.bedrock_button = ttk.Button(box, text="Open in Bedrock", command=self.add_bedrock)
        self.bedrock_button.pack(anchor="w", pady=(6, 0))
        self.update_bedrock()

    def wait_for(self, future: Future, callback) -> None:
        if self.window.winfo_exists():
            if future.done():
                callback(future)
            else:
                self.parent.after(70, self.wait_for, future, callback)

    def show_launchers(self, future: Future[list[Launcher]]) -> None:
        for launcher in future.result():
            self.launchers[launcher.name] = launcher
        self.launcher_choice.configure(values=tuple(self.launchers))
        if not self.launcher.get() and self.launchers:
            self.launcher.set(next(iter(self.launchers)))

    def browse_launcher(self) -> None:
        chosen = filedialog.askopenfilename(parent=self.window, title="Choose a Minecraft launcher",
                                            filetypes=[("Windows launchers", "*.exe *.lnk")])
        if chosen:
            path = Path(chosen)
            name = f"Custom ({path.name})"
            self.launchers[name] = Launcher(name, str(path))
            self.launcher_choice.configure(values=tuple(self.launchers))
            self.launcher.set(name)

    def browse_directory(self) -> None:
        chosen = filedialog.askdirectory(parent=self.window, title="Choose the Java game folder",
                                        initialdir=self.directory.get(), mustexist=True)
        if chosen:
            self.directory.set(chosen)

    def add_java(self) -> None:
        launcher = self.launchers.get(self.launcher.get())
        directory = Path(self.directory.get())
        if launcher is None or not directory.is_absolute() or not directory.is_dir():
            messagebox.showinfo("Add to Minecraft", "Choose a launcher and an existing Java game folder.", parent=self.window)
            return
        self.saving = True
        self.java_button.configure(state="disabled")
        self.close_button.configure(state="disabled")
        self.java_status.set("Saving selected Java servers…")
        self.wait_for(self.io.submit(add_java_servers, directory, self.java),
                      lambda future: self.finish_java(future, launcher))

    def finish_java(self, future: Future[int], launcher: Launcher) -> None:
        self.saving = False
        self.java_button.configure(state="normal")
        self.close_button.configure(state="normal")
        try:
            added = future.result()
        except MinecraftImportError as error:
            self.java_status.set(str(error))
            return
        except OSError:
            self.java_status.set("Could not update the Java server list. Check access to the game folder.")
            return
        saved = f"Added {added} of {len(self.java)}. Play that Java installation and open Multiplayer."
        try:
            open_launcher(launcher)
        except OSError:
            saved = f"Added {added} of {len(self.java)}. Windows could not open the selected launcher."
        self.java_status.set(saved)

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
