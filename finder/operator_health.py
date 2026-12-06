"""Live measurements and recent plugin warnings from the authenticated Bridge."""

import tkinter as tk
from tkinter import ttk

from .minecraft_window import when_finished
from .operator_bridge import BridgeError, request_json
from .operator_ssh import SSHError


class ServerHealthPanel(ttk.Frame):
    def __init__(self, parent, io, connection, selected):
        super().__init__(parent, padding=8)
        self.io, self.connection, self.selected = io, connection, selected
        self.request = None
        self.timer = None
        self.values = tk.StringVar(self)
        self.status = tk.StringVar(self, "Connect to a server to see its health.")
        ttk.Label(self, textvariable=self.values, justify="left").pack(anchor="w", pady=(0, 7))
        ttk.Label(self, text="Recent plugin warnings and errors").pack(anchor="w")
        table = ttk.Frame(self)
        table.pack(fill="both", expand=True, pady=4)
        self.events = ttk.Treeview(table, columns=("time", "level", "plugin"), show="headings", height=7)
        for key, title, width in (("time", "Server time", 105), ("level", "Level", 90), ("plugin", "Plugin", 230)):
            self.events.heading(key, text=title)
            self.events.column(key, width=width)
        scroll = ttk.Scrollbar(table, orient="vertical", command=self.events.yview)
        self.events.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.events.pack(side="left", fill="both", expand=True)
        footer = ttk.Frame(self)
        footer.pack(fill="x")
        self.refresh_button = ttk.Button(footer, text="Refresh", command=self.refresh)
        self.refresh_button.pack(side="right")
        ttk.Label(footer, textvariable=self.status, wraplength=560).pack(side="left")

    def reset(self):
        if self.timer is not None:
            self.after_cancel(self.timer)
            self.timer = None
        self.request = None
        self.values.set("")
        self.status.set("Connect to a server to see its health.")
        self.events.delete(*self.events.get_children())
        self.refresh_button.state(["!disabled"])

    def refresh(self):
        if self.timer is not None:
            self.after_cancel(self.timer)
            self.timer = None
        connection = self.connection()
        if connection is None or not self.selected() or self.request is not None:
            return
        self.refresh_button.state(["disabled"])
        self.request = self.io.submit(request_json, connection, "/v1/server-health", 16 * 1024,
                                      {"action": "server-health"})
        when_finished(self, self.request, self.finish)

    def finish(self, task):
        if task is not self.request:
            return
        self.request = None
        self.refresh_button.state(["!disabled"])
        try:
            data = task.result()
            ticks = " / ".join(f"{value:.2f}" for value in data.get("tps", []))
            mspt = f"{data['mspt']:.2f} ms" if "mspt" in data else "Unavailable"
            heap = f"{data['heapUsed'] / 2**20:.0f} / {data['heapMax'] / 2**20:.0f} MiB"
            disk = (f"{data['diskAvailable'] / 2**30:.1f} GiB free / {data['diskTotal'] / 2**30:.1f} GiB"
                    if "diskAvailable" in data and "diskTotal" in data else "Unavailable")
            self.values.set(f"TPS (1 / 5 / 15 min)    {ticks or 'Unavailable'}\n"
                            f"Average tick time    {mspt}\nJava heap    {heap}\nWorld disk    {disk}")
            self.events.delete(*self.events.get_children())
            for entry in data.get("pluginEvents", []):
                self.events.insert("", "end", values=(entry["time"], entry["level"], entry["plugin"]))
            state = ("Plugin log unavailable." if "pluginEvents" not in data else
                     "No plugin warnings or errors in the latest log excerpt." if not data["pluginEvents"] else "")
            self.status.set(state or f"Updated {data['serverTime']}")
        except BridgeError as error:
            if error.status == 404:
                self.status.set("Server health requires Finder Bridge 1.11.0 or later.")
                return
            self.status.set(str(error))
        except (SSHError, ValueError, TypeError, KeyError) as error:
            self.status.set(str(error))
        if self.selected():
            self.timer = self.after(5000, self.refresh)
