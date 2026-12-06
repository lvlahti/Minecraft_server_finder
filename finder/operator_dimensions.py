"""Configure entry to loaded dimensions and the exceptions for each one."""

import tkinter as tk
from tkinter import ttk

from .minecraft_window import when_finished
from .operator_bridge import BridgeError, request_json
from .operator_ssh import SSHError


class DimensionDialog:
    def __init__(self, parent, io, connection):
        self.io, self.connection = io, connection
        self.window = tk.Toplevel(parent)
        self.window.title("Dimension access")
        self.window.transient(parent.winfo_toplevel())
        self.worlds = {}
        self.busy = False
        self.fields = {}
        panel = ttk.Frame(self.window, padding=8)
        panel.pack(fill="both", expand=True)
        self.note = tk.StringVar(panel, "Reading dimension settings…")
        self.destination = tk.StringVar(panel)
        self.allowed = tk.BooleanVar(panel)
        bar = ttk.Frame(panel)
        bar.pack(fill="x")
        ttk.Label(bar, text="Destination").pack(side="left", padx=(0, 5))
        self.world = ttk.Combobox(bar, textvariable=self.destination, width=38, state="readonly")
        self.world.pack(side="left", fill="x", expand=True)
        self.world.bind("<<ComboboxSelected>>", self.show)
        self.check = ttk.Checkbutton(panel, text="Allow everyone to enter", variable=self.allowed,
                                      command=lambda: self.write(setting="allowed", value=self.allowed.get()))
        self.check.pack(anchor="w", pady=6)
        ttk.Label(panel, text="When unchecked, only listed players and LuckPerms groups can enter.").pack(anchor="w")
        for kind, title in (("player", "Allowed players"), ("group", "Allowed LuckPerms groups")):
            section = ttk.LabelFrame(panel, text=title, padding=6)
            section.pack(fill="both", expand=True, pady=4)
            top = ttk.Frame(section)
            top.pack(fill="x")
            value = ttk.Entry(top) if kind == "player" else ttk.Combobox(top, state="readonly")
            value.pack(side="left", fill="x", expand=True)
            add = ttk.Button(top, text="Add", command=lambda current=kind: self.add(current))
            add.pack(side="left", padx=4)
            remove = ttk.Button(top, text="Remove selected", command=lambda current=kind: self.remove(current))
            remove.pack(side="left")
            rows = tk.Listbox(section, height=4, exportselection=False)
            scroll = ttk.Scrollbar(section, orient="vertical", command=rows.yview)
            rows.configure(yscrollcommand=scroll.set)
            scroll.pack(side="right", fill="y", pady=(4, 0))
            rows.pack(side="left", fill="both", expand=True, pady=(4, 0))
            rows.bind("<<ListboxSelect>>", lambda _event: self.control_state())
            self.fields[kind] = value, rows, add, remove
        footer = ttk.Frame(panel)
        footer.pack(fill="x")
        ttk.Button(footer, text="Close", command=self.window.destroy).pack(side="right")
        ttk.Label(footer, textvariable=self.note, wraplength=480).pack(side="left")
        self.run({"action": "dimension-read"})

    def show(self, _event=None):
        world = self.worlds.get(self.destination.get())
        self.allowed.set(world["allowed"] if world else False)
        for kind, (_field, rows, _add, _remove) in self.fields.items():
            rows.delete(0, "end")
            if world:
                for value in world[kind + "s"]:
                    rows.insert("end", value)
        self.control_state()

    def control_state(self):
        editable = not self.busy and self.destination.get() in self.worlds
        self.check.state(["!disabled"] if editable else ["disabled"])
        self.world.state(["!disabled"] if editable else ["disabled"])
        for kind, (entry, rows, add, remove) in self.fields.items():
            adding = editable and (kind == "player" or bool(entry.cget("values")))
            add.state(["!disabled"] if adding else ["disabled"])
            remove.state(["!disabled"] if editable and rows.curselection() else ["disabled"])

    def add(self, kind):
        value = self.fields[kind][0].get().strip()
        if not value:
            self.note.set("Enter a Minecraft username or UUID." if kind == "player" else "Choose a LuckPerms group.")
            return
        self.write(setting="add", kind=kind, value=value)

    def remove(self, kind):
        rows = self.fields[kind][1]
        if selected := rows.curselection():
            self.write(setting="remove", kind=kind, value=rows.get(selected[0]))

    def write(self, **change):
        world = self.worlds.get(self.destination.get())
        if world and not self.busy:
            self.run({"action": "dimension-write", "world": world["uuid"], **change})

    def run(self, payload):
        self.busy = True
        self.control_state()
        task = self.io.submit(request_json, self.connection, "/v1/dimensions", 224 * 1024, payload)
        when_finished(self.window, task, lambda result: self.finish(result, payload["action"] == "dimension-write"))

    def finish(self, result, wrote):
        self.busy = False
        try:
            data = result.result()
            self.worlds = {f"{row['name']} · {row['dimension']}": row for row in data["worlds"]}
            self.world["values"] = tuple(self.worlds)
            if self.destination.get() not in self.worlds:
                self.destination.set(next(iter(self.worlds), ""))
            self.fields["group"][0]["values"] = data["availableGroups"]
            self.note.set("Saved." if wrote else "Group exceptions require LuckPerms.")
        except (BridgeError, SSHError) as error:
            self.note.set(str(error))
        self.show()
