"""Windows desktop controls for optional Minecraft account access."""

from collections.abc import Callable
from concurrent.futures import Future
from pathlib import Path
from threading import Thread
import time
import tkinter as tk
from tkinter import ttk

from PIL import ImageTk
from requests.exceptions import RequestException

from .account import AccountError, AccountProfile, AccountService, SETUP_REQUIRED


class AccountManager:
    def __init__(self, root: tk.Tk, directory: Path) -> None:
        self.root = root
        self.service = AccountService(directory)
        self.profile: AccountProfile | None = None
        self.future: Future[AccountProfile | None] | None = None
        self.dialog: tk.Toplevel | None = None
        self.refresh_at: float | None = None
        self.status = "Signed out" if self.service.client_id else SETUP_REQUIRED
        self.was_valid = False
        if self.service.has_session:
            self.run("Restoring sign-in…", self.service.refresh)

    @property
    def active_profile(self) -> AccountProfile | None:
        profile = self.profile
        return profile if self.future is None and profile and profile.valid and profile.uuid and profile.owns_java else None

    def open(self) -> None:
        if self.dialog is not None and self.dialog.winfo_exists():
            self.dialog.lift()
            return

        self.dialog = tk.Toplevel(self.root)
        self.dialog.title("Account Manager")
        self.dialog.transient(self.root)
        self.dialog.resizable(True, False)
        panel = ttk.Frame(self.dialog, padding=12)
        panel.pack(fill="both", expand=True)
        panel.columnconfigure(1, weight=1)

        ttk.Label(panel, text="Approved Microsoft Client ID").grid(row=0, column=0, columnspan=2, sticky="w")
        self.client_id = tk.StringVar(master=panel, value=self.service.client_id)
        self.id_entry = ttk.Entry(panel, width=42, textvariable=self.client_id)
        self.id_entry.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(3, 10))
        self.status_text = tk.StringVar(master=panel)
        ttk.Label(panel, textvariable=self.status_text, wraplength=340).grid(row=2, column=0, columnspan=2, sticky="ew")

        self.skin_label = ttk.Label(panel, anchor="center", relief="sunken", width=8)
        self.skin_label.grid(row=3, column=0, rowspan=3, sticky="nsew", padx=(0, 10), pady=(10, 0))
        self.username_text = tk.StringVar(master=panel)
        self.uuid_text = tk.StringVar(master=panel)
        self.ownership_text = tk.StringVar(master=panel)
        for row, variable in ((3, self.username_text), (4, self.uuid_text), (5, self.ownership_text)):
            ttk.Label(panel, textvariable=variable).grid(row=row, column=1, sticky="w", pady=(4, 0))
        buttons = ttk.Frame(panel)
        buttons.grid(row=6, column=0, columnspan=2, sticky="ew", pady=(12, 0))
        self.sign_in_button = ttk.Button(buttons, text="Sign in with Microsoft", command=self.sign_in)
        self.sign_out_button = ttk.Button(buttons, text="Sign out", command=self.sign_out)
        self.sign_in_button.pack(side="left")
        self.sign_out_button.pack(side="left", padx=(6, 0))
        ttk.Button(buttons, text="Close", command=self.dialog.destroy).pack(side="right")
        self.update_view()

    def run(self, label: str, operation: Callable[[], AccountProfile | None]) -> None:
        if self.future is not None:
            return
        future: Future[AccountProfile | None] = Future()
        self.future, self.status = future, label

        def work() -> None:
            try:
                future.set_result(operation())
            except AccountError as error:
                future.set_exception(AccountError(str(error), retryable=error.retryable))
            except RequestException:
                future.set_exception(AccountError("Could not reach Microsoft. Check your connection and try again.", retryable=True))
            except Exception:
                future.set_exception(AccountError("Could not complete account access. Check the network and Windows account storage."))

        Thread(target=work, name="minecraft-account", daemon=True).start()
        self.update_view()

    def sign_in(self) -> None:
        client_id = self.client_id.get()
        self.run("Complete sign-in in your browser…", lambda: self.service.sign_in(client_id))

    def sign_out(self) -> None:
        self.run("Signing out…", self.service.sign_out)

    def poll(self) -> bool:
        changed = False
        now = time.monotonic()
        if self.future is not None and self.future.done():
            future, self.future = self.future, None
            try:
                self.profile = future.result()
            except AccountError as error:
                self.status = str(error)
                self.refresh_at = now + 60 if error.retryable and self.service.has_session else None
            else:
                if self.profile is None:
                    self.status = "Signed out"
                    self.refresh_at = None
                else:
                    self.status = "Account valid" if self.profile.valid else "Sign-in expired"
                    self.refresh_at = max(now + 5, self.profile.expires_at - 60)
            changed = True
        if self.future is None and self.refresh_at is not None and now >= self.refresh_at:
            self.refresh_at = None
            self.run("Refreshing sign-in…", self.service.refresh)
        valid = bool(self.profile and self.profile.valid)
        if valid != self.was_valid:
            self.was_valid = valid
            changed = True
        if changed:
            self.update_view()
        return changed

    def update_view(self) -> None:
        if self.dialog is None or not self.dialog.winfo_exists():
            return
        profile = self.profile
        running = self.future is not None
        saved = self.service.has_session
        self.id_entry.configure(state="disabled" if running or saved else "normal")
        self.sign_in_button.configure(state="disabled" if running or (profile and profile.valid) else "normal")
        self.sign_out_button.configure(state="normal" if not running and (saved or profile) else "disabled")
        self.status_text.set(self.status if not profile or profile.valid or running else "Sign-in expired. " + self.status)
        self.username_text.set("Username " + (profile.username if profile and profile.username else "—"))
        self.uuid_text.set("UUID " + (str(profile.uuid) if profile and profile.uuid else "—"))
        ownership = "—" if profile is None else ("Verified" if profile.owns_java else "Entitlement unavailable")
        self.ownership_text.set("Java Edition " + ownership)
        skin = profile.skin if profile else None
        self.skin_photo = ImageTk.PhotoImage(skin, master=self.dialog) if skin is not None else None
        self.skin_label.configure(image=self.skin_photo or "", text="" if self.skin_photo else "Skin")
