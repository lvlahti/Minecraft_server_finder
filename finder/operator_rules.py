import tkinter as tk
from tkinter import ttk

from .minecraft_window import when_finished
from .operator_bridge import BridgeError, request_json
from .operator_ssh import SSHError


class PvpRulesPanel(ttk.Frame):
    def __init__(self, parent, io, connection):
        super().__init__(parent, padding=8)
        self.io = io
        self.connection = connection
        self.loaded = None
        self.snapshot = None
        self.pending = None
        self.status = tk.StringVar(self, "Connect to a server to load its rules.")
        self.timed = tk.BooleanVar(self)
        self.permanent = tk.BooleanVar(self)
        self.minutes = tk.StringVar(self, "10")
        self.threshold = tk.StringVar(self, "5")
        self.timed_jail = tk.StringVar(self)
        self.permanent_jail = tk.StringVar(self)
        self.controls = []

        timed = ttk.LabelFrame(self, text="Timed jail after a player kill", padding=8)
        timed.pack(fill="x", pady=(0, 7))
        self.timed_box = self.rule(timed, self.timed, "Minutes", self.minutes, 525_600, self.timed_jail)
        permanent = ttk.LabelFrame(self, text="Permanent jail after reaching a kill count", padding=8)
        permanent.pack(fill="x", pady=(0, 7))
        self.permanent_box = self.rule(permanent, self.permanent, "Player kills", self.threshold, 2_147_483_647,
                                      self.permanent_jail)
        ttk.Label(self, text="The server counts player kills while either rule is enabled. Permanent jail takes priority.",
                  wraplength=560).pack(anchor="w", pady=(0, 7))
        bar = ttk.Frame(self)
        bar.pack(fill="x")
        self.save = ttk.Button(bar, text="Save Rules", command=self.store)
        self.save.pack(side="left")
        self.refresh = ttk.Button(bar, text="Refresh", command=self.load)
        self.refresh.pack(side="left", padx=5)
        ttk.Label(self, textvariable=self.status, wraplength=560).pack(anchor="w", pady=(7, 0))
        self.bind("<Map>", lambda _event: self.sync())
        self.sync()

    def rule(self, parent, enabled, label, value, maximum, jail):
        enable = ttk.Checkbutton(parent, text="Enabled", variable=enabled)
        enable.pack(side="left", padx=(0, 10))
        ttk.Label(parent, text=label).pack(side="left", padx=(0, 4))
        amount = ttk.Spinbox(parent, textvariable=value, width=9, from_=1, to=maximum)
        amount.pack(side="left", padx=(0, 10))
        ttk.Label(parent, text="Jail").pack(side="left", padx=(0, 4))
        choice = ttk.Combobox(parent, textvariable=jail, state="readonly", width=22)
        choice.pack(side="left")
        self.controls.extend((enable, amount, choice))
        return choice

    def sync(self, *, disconnected=False):
        if disconnected or self.connection() is not self.loaded:
            self.snapshot = None
            self.loaded = None
            self.status.set("Connect to a server to load its rules.")
            if not disconnected and self.connection() and self.winfo_ismapped():
                self.load()
        self.update_controls()

    def update_controls(self):
        editable = self.snapshot is not None and self.pending is None
        for widget in (*self.controls, self.save):
            widget.state(["!disabled"] if editable else ["disabled"])
        self.refresh.state(["!disabled"] if self.connection() and self.pending is None else ["disabled"])

    def load(self):
        self.request({"action": "pvp-rules-read"})

    def store(self):
        if not self.snapshot:
            return
        try:
            minutes, threshold = int(self.minutes.get()), int(self.threshold.get())
            if not 1 <= minutes <= 525_600 or not 1 <= threshold <= 2_147_483_647:
                raise ValueError
        except ValueError:
            self.status.set("Enter a positive whole number for minutes and player kills.")
            return
        available = {jail["name"] for jail in self.snapshot["jails"]}
        if (self.timed.get() and self.timed_jail.get() not in available
                or self.permanent.get() and self.permanent_jail.get() not in available):
            self.status.set("Choose an existing EssentialsX jail for each enabled rule.")
            return
        self.request({"action": "pvp-rules-write", "revision": self.snapshot["revision"], "timed": self.timed.get(),
                      "timedJail": self.timed_jail.get(), "minutes": minutes, "permanent": self.permanent.get(),
                      "permanentJail": self.permanent_jail.get(), "threshold": threshold})

    def request(self, payload):
        connection = self.connection()
        if connection is None or self.pending is not None:
            return
        self.loaded = connection
        self.pending = self.io.submit(request_json, connection, "/v1/pvp-rules", 96 * 1024, payload)
        self.status.set("Loading…")
        self.update_controls()

        def complete(job):
            self.pending = None
            if connection is not self.connection():
                self.sync()
                return
            try:
                data = job.result()
                self.snapshot = data
                jails = [row["name"] for row in data["jails"]]
                self.timed_box.configure(values=jails)
                self.permanent_box.configure(values=jails)
                self.timed.set(data["timed"])
                self.permanent.set(data["permanent"])
                self.timed_jail.set(data["timedJail"])
                self.permanent_jail.set(data["permanentJail"])
                self.minutes.set(data["minutes"])
                self.threshold.set(data["threshold"])
                if payload["action"] == "pvp-rules-write":
                    self.status.set("Rules saved on the server.")
                else:
                    self.status.set("Choose from your EssentialsX jails." if jails else "Create a jail in Plugins → EssentialsX first.")
            except (BridgeError, SSHError) as error:
                if isinstance(error, BridgeError) and error.status in (403, 404):
                    self.status.set("Rules need Bridge 1.13.0, server-settings, and compatible EssentialsX jail support.")
                elif isinstance(error, BridgeError) and error.status == 409:
                    self.status.set("Rules changed on the server. Click Refresh before saving.")
                else:
                    self.status.set(str(error))
            self.update_controls()

        when_finished(self, self.pending, complete)
