"""Edit the default and per-player destination used after login."""

from math import isfinite
import re
import tkinter as tk
from tkinter import ttk

from .minecraft_window import when_finished
from .operator_bridge import BridgeError, request_json
from .operator_ssh import SSHError

MODES = {
    "last": "Last position", "home": "Home", "custom": "Custom coordinates",
    "warp": "Warp", "inherit": "Use server default",
}


class LoginTeleportDialog:
    def __init__(self, panel, io, connection, roster):
        self.io, self.connection = io, connection
        self.worlds = {world.name: world.uuid for world in roster.worlds}
        self.players = {player.name for player in roster.players}
        self.data = {}
        self.window = tk.Toplevel(panel)
        self.window.title("Teleport after login")
        self.window.transient(panel.winfo_toplevel())
        frame = ttk.Frame(self.window, padding=10)
        frame.pack(fill="both", expand=True)
        frame.columnconfigure(1, weight=1)
        self.target = tk.StringVar(frame, "Server default")
        self.mode = tk.StringVar(frame)
        self.world = tk.StringVar(frame)
        self.warp = tk.StringVar(frame)
        self.coordinates = {axis: tk.StringVar(frame, "0") for axis in ("x", "y", "z")}
        self.note = tk.StringVar(frame, "Reading login destinations…")
        self.target_box = ttk.Combobox(frame, textvariable=self.target)
        self.mode_box = ttk.Combobox(frame, textvariable=self.mode, state="readonly")
        for row, label, widget in ((0, "Player or server default", self.target_box), (1, "Destination", self.mode_box)):
            ttk.Label(frame, text=label).grid(row=row, column=0, sticky="w", padx=(0, 7), pady=4)
            widget.grid(row=row, column=1, sticky="ew", pady=4)
        self.warp_row = ttk.Frame(frame)
        ttk.Label(self.warp_row, text="Warp").pack(side="left", padx=(0, 6))
        self.warp_box = ttk.Combobox(self.warp_row, textvariable=self.warp, state="readonly", width=21)
        self.warp_box.pack(side="left", fill="x", expand=True)
        self.point = ttk.Frame(frame)
        ttk.Combobox(self.point, textvariable=self.world, values=list(self.worlds), state="readonly").pack(side="left")
        for axis, value in self.coordinates.items():
            ttk.Label(self.point, text=axis.upper()).pack(side="left", padx=(6, 2))
            ttk.Entry(self.point, width=9, textvariable=value).pack(side="left")
        ttk.Label(frame, textvariable=self.note, wraplength=450).grid(row=4, column=0, columnspan=2, sticky="w", pady=6)
        buttons = ttk.Frame(frame)
        buttons.grid(row=5, column=0, columnspan=2, sticky="e")
        self.save = ttk.Button(buttons, text="Save", command=self.submit)
        self.save.pack(side="left")
        ttk.Button(buttons, text="Close", command=self.window.destroy).pack(side="left", padx=(5, 0))
        self.target_box.bind("<<ComboboxSelected>>", self.load_rule)
        self.target_box.bind("<FocusOut>", self.target_left)
        self.mode_box.bind("<<ComboboxSelected>>", self.show_fields)
        self.run({"action": "login-teleport-read"})

    def key(self):
        target = self.target.get().strip()
        return "*" if target == "Server default" else target.lower()

    def target_left(self, event):
        if self.data and self.key() != self.loaded_target:
            self.load_rule(event)

    def load_rule(self, _event=None):
        key = self.loaded_target = self.key()
        rule = self.data["rules"].get(key, {})
        values = ["last"]
        if self.data["essentials"]:
            values.append("home")
            if self.data.get("warps"):
                values.append("warp")
        values.append("custom")
        if key != "*":
            values.append("inherit")
        current = rule.get("mode", "last" if key == "*" else "inherit")
        if current not in values:
            values.append(current)
        self.mode_box["values"] = [MODES[mode] for mode in values]
        self.mode.set(MODES[current])
        self.world.set(next((name for name, uuid in self.worlds.items() if uuid == rule.get("world")),
                            next(iter(self.worlds), "")))
        for axis, value in self.coordinates.items():
            value.set(str(rule.get(axis, "0")))
        warps = [row["name"] for row in self.data.get("warps") or []]
        self.warp_box["values"] = warps
        self.warp.set(rule.get("warp", warps[0] if warps else ""))
        self.show_fields()

    def show_fields(self, _event=None):
        self.point.grid_remove()
        self.warp_row.grid_remove()
        if self.mode.get() == MODES["custom"]:
            self.point.grid(row=2, column=0, columnspan=2, sticky="w", pady=4)
        elif self.mode.get() == MODES["warp"]:
            self.warp_row.grid(row=2, column=0, columnspan=2, sticky="ew", pady=4)

    def submit(self):
        key = self.key()
        if key != "*" and not re.fullmatch(r"[a-z0-9_]{1,16}", key):
            self.note.set("Enter a Minecraft username or select Server default.")
            return
        mode = next(code for code, label in MODES.items() if label == self.mode.get())
        payload = {"action": "login-teleport-write", "target": key, "mode": mode}
        if mode == "custom":
            try:
                values = {axis: float(value.get()) for axis, value in self.coordinates.items()}
                if not all(isfinite(value) for value in values.values()):
                    raise ValueError
                payload.update(world=self.worlds[self.world.get()], **values)
            except (KeyError, ValueError):
                self.note.set("Choose a world and enter valid X, Y, Z coordinates.")
                return
        if mode == "warp":
            payload["warp"] = self.warp.get()
        self.run(payload)

    def run(self, payload):
        self.save.state(["disabled"])
        self.target_box.state(["disabled"])
        future = self.io.submit(request_json, self.connection, "/v1/login-teleport", 512 * 1024, payload)
        when_finished(self.window, future, lambda task: self.finish(task, payload["action"] == "login-teleport-write"))

    def finish(self, task, saved):
        try:
            self.data = task.result()
        except (BridgeError, SSHError) as error:
            self.note.set("Teleport after login requires Bridge 1.11.0 or later."
                          if isinstance(error, BridgeError) and error.status == 404 else str(error))
            if self.data:
                self.save.state(["!disabled"])
                self.target_box.state(["!disabled"])
            return
        self.target_box["values"] = ["Server default", *sorted((self.players | set(self.data["rules"])) - {"*"}, key=str.lower)]
        self.target_box.state(["!disabled"])
        self.save.state(["!disabled"])
        self.load_rule()
        warning = " AuthMe login event unavailable. Only players already authenticated on join can be moved."
        self.note.set(("Saved." if saved else "Type a username to set an individual rule.")
                      + (warning if self.data.get("authMeWarning") else ""))
