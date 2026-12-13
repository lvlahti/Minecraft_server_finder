"""Operator plugin updates. All SSH and GitHub I/O runs off the Tk thread."""
import re
import tkinter as tk
from tkinter import ttk, messagebox

from .minecraft_window import when_finished
from .plugin_updates import PROJECTS, exists, inspect_server, latest, stage, version


def check(client, folder, previews, game):
    results = {}
    with client.open_sftp() as fs:
        fs.get_channel().settimeout(30)
        root, found = inspect_server(fs, folder)
        for name, (file, _) in found.items():
            if exists(fs, root + "/update/" + file):
                results[name] = "Pending restart"
    releases = {}
    for name, (_, old) in found.items():
        if name in results:
            continue
        try:
            release = latest(name, previews, game)
            results[name] = "Update available" if version(old) < version(release.version) else "Up to date"
            releases[name] = release
        except Exception as exc:
            results[name] = str(exc) or "Check failed"
    return root, found, releases, results


def apply(client, root, jobs):
    messages = {}
    with client.open_sftp() as fs:
        fs.get_channel().settimeout(30)
        folder, found = inspect_server(fs, root)
        for name, (installed, release) in jobs.items():
            try:
                if folder != root or found.get(name) != installed:
                    raise ValueError("Server files changed. Check again.")
                stage(fs, root, *installed, release)
                messages[name] = "Pending restart"
            except Exception as exc:
                messages[name] = str(exc) or "Update failed"
    return messages


class PluginManager(tk.Toplevel):
    def __init__(self, parent):
        super().__init__(parent.window)
        self.owner = parent
        self.title("Plugin Manager")
        self.geometry("970x530")
        self.minsize(750, 420)
        self.busy = False
        self.protocol("WM_DELETE_WINDOW", self.close)
        match = re.search(r"(\d+)\.(\d+)", parent.roster.minecraft)
        self.game = tuple(map(int, match.groups())) if match else (0, 0)
        self.folder = tk.StringVar(self, f"{self.game[0]}.{self.game[1]}/plugins")
        self.preview = tk.BooleanVar(self, False)
        self.note = tk.StringVar(self)
        self.found, self.releases, self.results = {}, {}, {}
        area = ttk.Frame(self, padding=12)
        area.pack(fill="both", expand=True)
        ttk.Label(area, text=f"{parent.connection.ssh.host}  /  {parent.roster.minecraft}   •   Server plugins folder (relative to SSH home or absolute)").pack(anchor="w")
        top = ttk.Frame(area)
        top.pack(fill="x", pady=6)
        self.entry = ttk.Entry(top, textvariable=self.folder)
        self.entry.pack(side="left", fill="x", expand=True)
        self.option = ttk.Checkbutton(top, text="PlayerStatus previews", variable=self.preview, command=self.refresh)
        self.option.pack(side="left", padx=8)
        self.refresh_button = ttk.Button(top, text="Check for Updates", command=self.refresh)
        self.refresh_button.pack(side="left")
        self.table = ttk.Treeview(area, columns=("Plugin", "Installed", "Latest", "Status"), show="headings", height=5)
        for col, width in zip(self.table["columns"], (205,145,145,310)):
            self.table.heading(col, text=col)
            self.table.column(col, width=width, minwidth=80)
        self.table.pack(fill="x")
        self.table.bind("<<TreeviewSelect>>", self.selected)
        bottom = ttk.Frame(area)
        bottom.pack(side="bottom", fill="x", pady=6)
        self.one = ttk.Button(bottom, text="Update Selected", command=lambda: self.update_plugins(False))
        self.all_button = ttk.Button(bottom, text="Update All", command=lambda: self.update_plugins(True))
        for button in (self.all_button, self.one):
            button.pack(side="right", padx=4)
        ttk.Label(bottom, textvariable=self.note, wraplength=450).pack(side="left", fill="x", expand=True)
        ttk.Label(area, text="Updates apply on the next full server restart. Backups are kept in finder-plugin-backups next to plugins.").pack(anchor="w", pady=6)
        self.notes = tk.Text(area, height=6, wrap="word", state="disabled")
        self.notes.pack(fill="both", expand=True)
        self.folder.trace_add("write", self.invalidate)
        self.refresh()

    def close(self):
        if not self.busy:
            self.destroy()

    def invalidate(self, *_):
        self.results, self.found, self.releases = {}, {}, {}
        self.note.set("Check the new folder before updating.")
        self.draw()

    def draw(self):
        self.table.delete(*self.table.get_children())
        for name in PROJECTS:
            release = self.releases.get(name)
            self.table.insert("", "end", iid=name, values=(name, self.found.get(name, ("", "—"))[1],
                release.version if release else "—", self.results.get(name, "Not detected")))
        self.selected()

    def available(self, names):
        return [n for n in names if n in self.releases and self.results.get(n) == "Update available"]

    def selected(self, *_):
        for button, names in ((self.one, self.table.selection()), (self.all_button, PROJECTS)):
            button.configure(state="normal" if not self.busy and self.available(names) else "disabled")
        self.notes.configure(state="normal")
        self.notes.delete("1.0", "end")
        for name in self.table.selection():
            r = self.releases.get(name)
            self.notes.insert("end", name + "  •  " + self.results.get(name, "Not detected") + "\n")
            if r:
                self.notes.insert("end", f"SHA-256: {r.digest}\n{r.notes}\n")
        self.notes.configure(state="disabled")

    def run(self, fn, *args):
        if self.busy or not self.owner.roster.server_settings:
            return
        self.busy = True
        for w in (self.entry, self.option, self.refresh_button):
            w.configure(state="disabled")
        self.selected()
        self.note.set("Checking installed JARs and GitHub…" if fn is check else "Backing up and verifying uploads…")
        future = self.owner.io.submit(fn, self.owner.connection.ssh.client, *args)

        def finished(task):
            self.busy = False
            for w in (self.entry, self.option, self.refresh_button):
                w.configure(state="normal")
            try:
                result = task.result()
                if fn is check:
                    self.root_path, self.found, self.releases, self.results = result
                    self.note.set(f"{len(self.available(PROJECTS))} updates available. Select a row for details.")
                else:
                    self.results.update(result)
                    self.note.set(f"{sum(x == 'Pending restart' for x in result.values())} staged. Check each status before restarting.")
            except Exception as exc:
                self.note.set(f"Check SSH/SFTP and plugins path. {exc}")
            self.draw()

        when_finished(self, future, finished)

    def refresh(self):
        self.invalidate()
        self.run(check, self.folder.get(), self.preview.get(), self.game)

    def update_plugins(self, all_plugins):
        names = self.available(PROJECTS if all_plugins else self.table.selection())
        if not names or self.busy:
            return
        jobs = {n: (self.found[n], self.releases[n]) for n in names}
        lines = [f"{n}: {old[1]} → {r.version}" + (" (pre-release)" if r.preview else "") for n,(old,r) in jobs.items()]
        message = f"{self.owner.connection.ssh.host}\n{self.root_path}\n\n" + "\n".join(lines)
        if messagebox.askyesno("Stage updates?", message + "\n\nBack up and stage for the next restart?", parent=self, default="no"):
            self.run(apply, self.root_path, jobs)

