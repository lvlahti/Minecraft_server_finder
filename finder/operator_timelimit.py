"""TimeLimit controls for the authenticated operator connection."""

import tkinter as tk
from tkinter import ttk

from .operator_bridge import BridgeError, request_json
from .operator_tools import duration


FILES = {"Quota & refill": "config.yml", "Weekly hours & dates": "schedule.yml", "Messages": "messages.yml"}
GUIDE = {
    "config.yml": 'refill.mode: manual, daily or weekly. Clock and day use the calendar time zone.\n'
                  'Example: refill: {mode: daily, day: MONDAY, time: "00:00", minutes: 60}',
    "schedule.yml": 'Dates replace that entire day. Example: exceptions: {"2027-01-01": ["10:00-14:00"]}\n'
                    'Use [] for a closed date. Split overnight exceptions between the two dates.',
    "messages.yml": 'Use Minecraft color codes such as &a. Keep placeholders such as {minutes} and {time}.',
}


def time_limit_request(connection, request):
    reply = request_json(connection, "/v1/timelimit", 224 * 1024, request)
    if "error" in reply:
        raise BridgeError(str(reply["error"]))
    return reply


class TimeLimitPanel:
    def __init__(self, parent, owner):
        self.owner = owner
        self.window = parent
        self.file = None
        self.revision = None
        self.original = ""
        self.guide = tk.StringVar(parent)
        self.calendar = tk.StringVar(parent)
        self.balance = tk.StringVar(parent)
        files = ttk.Frame(parent)
        files.pack(fill="x")
        for label, file in FILES.items():
            ttk.Button(files, text=label, command=lambda name=file: self.load(name)).pack(side="left", padx=(0, 4))
        ttk.Label(parent, textvariable=self.calendar).pack(anchor="w", pady=4)
        ttk.Label(parent, textvariable=self.guide, wraplength=680, justify="left").pack(anchor="w")
        editor = ttk.Frame(parent)
        editor.pack(fill="both", expand=True, pady=4)
        scroll = ttk.Scrollbar(editor)
        scroll.pack(side="right", fill="y")
        self.text = tk.Text(editor, height=10, wrap="none", yscrollcommand=scroll.set, undo=True)
        self.text.pack(fill="both", expand=True)
        scroll.configure(command=self.text.yview)
        bar = ttk.Frame(parent)
        bar.pack(fill="x")
        ttk.Button(bar, text="Reload File", command=self.refresh).pack(side="right")
        ttk.Button(bar, text="Save & Apply", command=self.save).pack(side="right", padx=4)
        balances = ttk.LabelFrame(parent, text="Player balance", padding=5)
        balances.pack(fill="x", pady=(5, 0))
        self.target = tk.StringVar(parent)
        self.operation = tk.StringVar(parent, value="View")
        self.minutes = tk.StringVar(parent)
        ttk.Label(balances, text="Player / UUID / all").grid(row=0, column=0, sticky="w")
        ttk.Entry(balances, textvariable=self.target, width=28).grid(row=1, column=0, padx=(0, 6), sticky="w")
        ttk.Combobox(balances, textvariable=self.operation, values=("View", "Set", "Add", "Remove", "Reset"),
                     state="readonly", width=9).grid(row=1, column=1, padx=(0, 6))
        ttk.Label(balances, text="Minutes").grid(row=0, column=2, sticky="w")
        ttk.Entry(balances, textvariable=self.minutes, width=8).grid(row=1, column=2, padx=(0, 6))
        ttk.Button(balances, text="Apply", command=self.change_balance).grid(row=1, column=3)
        ttk.Label(balances, textvariable=self.balance).grid(row=1, column=4, padx=6, sticky="w")
        parent.bind("<Map>", self.shown, add="+")

    def shown(self, event):
        if event.widget is self.window and self.file is None:
            self.window.after_idle(self.refresh)

    def refresh(self):
        self.load(self.file or "config.yml")

    def load(self, file):
        if self.file and self.text.get("1.0", "end-1c") != self.original:
            self.owner.status.set("Save your changes or use Undo before opening another file.")
            return
        self.owner.start("Reading TimeLimit…", time_limit_request, lambda reply: self.display(file, reply),
                         {"action": "timelimit-read", "file": file})

    def display(self, file, reply):
        self.file, self.revision = file, reply["revision"]
        self.guide.set(GUIDE[file])
        self.original = reply["content"]
        self.text.delete("1.0", "end")
        self.text.insert("1.0", self.original)
        self.text.edit_reset()
        self.status(reply)
        self.owner.status.set("TimeLimit settings loaded.")

    def status(self, reply):
        opening = reply.get("nextOpening")
        status = "Server open" if reply.get("open") else "Server closed"
        if opening:
            status += f"  |  Opens {opening}"
        if refill := reply.get("nextRefill"):
            status += f"  |  Refill {refill}"
        self.calendar.set(status)

    def save(self):
        if not self.file:
            return
        content = self.text.get("1.0", "end-1c")
        request = {"action": "timelimit-save", "file": self.file, "revision": self.revision, "content": content}
        def saved(reply):
            self.original = content
            self.revision = reply["revision"]
            self.status(reply)
            self.owner.status.set("TimeLimit settings applied.")
        self.owner.start("Saving TimeLimit…", time_limit_request, saved, request)

    def change_balance(self):
        target = self.target.get().strip()
        operation = self.operation.get().lower()
        if not target or (target.casefold() == "all" and operation == "view"):
            self.owner.status.set("Enter one player for View, or a player or all for edits.")
            return
        request = {"action": "timelimit-balance", "target": target,
                   "operation": "left" if operation == "view" else operation}
        if operation in ("set", "add", "remove"):
            minutes = self.minutes.get().strip()
            if not minutes.isascii() or not minutes.isdecimal() or len(minutes) > 15:
                self.owner.status.set("Enter non-negative whole minutes.")
                return
            request["minutes"] = minutes

        def done(reply):
            remaining = reply.get("remainingMillis")
            self.balance.set(duration((remaining + 999) // 1000) if remaining is not None else "Saved")
            self.owner.status.set("TimeLimit balance read." if remaining is not None else "TimeLimit balance updated.")

        self.owner.start("Updating TimeLimit…", time_limit_request, done, request)
