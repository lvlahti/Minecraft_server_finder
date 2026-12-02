"""Account controls for one player known to the connected server."""

from concurrent.futures import Future, ThreadPoolExecutor
import tkinter as tk
from tkinter import ttk

from .minecraft_window import when_finished
from .operator_bridge import AuthMeStatus, BridgeConnection, BridgeError, OfflinePlayer, OperatorPlayer, authme_account
from .operator_ssh import SSHError


class AuthMeWindow:
    def __init__(self, parent: tk.Misc, io: ThreadPoolExecutor, connection: BridgeConnection,
                 player: OperatorPlayer | OfflinePlayer) -> None:
        self.io, self.connection, self.player = io, connection, player
        self.current: AuthMeStatus | None = None
        self.task: Future[AuthMeStatus | None] | None = None
        self.window = tk.Toplevel(parent)
        self.window.title(f"AuthMe — {player.name}")
        self.window.transient(parent)
        self.window.minsize(430, 210)
        self.window.protocol("WM_DELETE_WINDOW", self.close)
        self.window.bind("<Escape>", lambda _event: self.close())
        self.account_status = tk.StringVar(self.window, value="Checking registration…")
        self.status = tk.StringVar(self.window)
        self.password = tk.StringVar(self.window)

        panel = ttk.Frame(self.window, padding=10)
        panel.pack(fill="both", expand=True)
        ttk.Label(panel, text=player.name, style="Section.TLabel").pack(anchor="w")
        ttk.Label(panel, textvariable=self.account_status).pack(anchor="w", pady=(6, 5))
        password_row = ttk.Frame(panel)
        password_row.pack(fill="x", pady=(4, 0))
        ttk.Label(password_row, text="New password").pack(side="left", padx=(0, 6))
        self.entry = ttk.Entry(password_row, textvariable=self.password, show="•")
        self.entry.pack(side="left", fill="x", expand=True)
        self.entry.bind("<Return>", lambda _event: self.submit("set-password"))
        self.change_button = ttk.Button(password_row, text="Set Password", command=lambda: self.submit("set-password"))
        self.change_button.pack(side="left", padx=(6, 0))
        controls = ttk.Frame(panel)
        controls.pack(fill="x", pady=(8, 0))
        self.unregister_button = ttk.Button(controls, text="Unregister", command=lambda: self.submit("unregister"))
        self.unregister_button.pack(side="left", padx=(0, 5))
        self.logout_button = ttk.Button(controls, text="Log Out Player", command=lambda: self.submit("logout"))
        self.logout_button.pack(side="left")
        self.refresh_button = ttk.Button(controls, text="Refresh", command=lambda: self.submit("status"))
        self.refresh_button.pack(side="left", padx=5)
        ttk.Button(controls, text="Close", command=self.close).pack(side="right")
        ttk.Label(panel, textvariable=self.status, wraplength=430).pack(fill="x", pady=(8, 0))
        self.submit("status")

    def controls(self) -> None:
        ready = self.task is None
        registered = bool(ready and self.current and self.current.registered)
        for widget in (self.entry, self.change_button, self.unregister_button):
            widget.configure(state="normal" if registered else "disabled")
        self.logout_button.configure(state="normal" if registered and self.current.logged_in else "disabled")
        self.refresh_button.configure(state="normal" if ready else "disabled")

    def submit(self, action: str) -> None:
        if self.task is not None or (action != "status" and not (self.current and self.current.registered)):
            return
        password = None
        if action == "set-password":
            password = self.password.get()
            if (not password.strip() or len(password.encode("utf-16-le")) > 256
                    or any(ord(char) < 32 or 127 <= ord(char) <= 159 for char in password)):
                self.status.set("Enter a password up to 128 characters without control characters.")
                return
            self.password.set("")
        self.status.set("Contacting AuthMe…")
        self.task = self.io.submit(authme_account, self.connection, action, self.player, password)
        self.controls()
        when_finished(self.window, self.task, lambda task: self.finished(action, task))

    def finished(self, action: str, task: Future[AuthMeStatus | None]) -> None:
        self.task = None
        try:
            self.current = task.result()
            if self.current is None:
                label = {"set-password": "Password change", "unregister": "Unregister", "logout": "Logout"}[action]
                self.account_status.set("Registration and login status can be refreshed.")
                self.status.set(f"{label} submitted to AuthMe. Click Refresh to check account status.")
            else:
                registration = "Registered" if self.current.registered else "Unregistered"
                login = ("Logged in" if self.current.logged_in else "Awaiting login") if self.current.online else "Offline"
                self.account_status.set(f"{registration} · {login}")
                self.status.set("")
        except (BridgeError, SSHError) as error:
            self.current = None
            self.account_status.set("Account status unavailable")
            self.status.set(str(error))
        self.controls()

    def close(self) -> None:
        self.password.set("")
        if self.task is not None:
            self.task.cancel()
        self.window.destroy()
