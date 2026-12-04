"""The Operator Panel's single form for choosing a server and signing in."""

from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, ttk

from .operator_bridge import operator_password
from .operator_profiles import ProfileError, ServerProfile, migrate_profiles, save_profile, update_profiles
from .operator_ssh import AUTH_METHODS, PASSWORD, PRIVATE_KEY, SSH_AGENT, SSHLogin


class SSHConnectionForm:
    def __init__(self, parent: ttk.Frame, path: Path, defaults: SSHLogin, status: tk.StringVar,
                 connect: Callable[[SSHLogin, str], None], disconnect: Callable[[], None]) -> None:
        self.path, self.status, self.connect = path, status, connect
        self.busy = self.connected = self.loading = False
        self.advanced_open = False
        self.host = tk.StringVar(parent)
        self.username = tk.StringVar(parent)
        self.port = tk.StringVar(parent)
        self.bridge_port = tk.StringVar(parent)
        self.method = tk.StringVar(parent)
        self.key_file = tk.StringVar(parent)
        self.secret = tk.StringVar(parent)
        self.password = tk.StringVar(parent)
        self.saved_message = tk.StringVar(parent)
        try:
            self.profiles = migrate_profiles(path)
        except ProfileError as error:
            self.profiles = ()
            self.status.set(str(error))

        parent.columnconfigure(0, weight=1)
        self.form = ttk.Frame(parent)
        self.form.grid(row=0, column=0, sticky="ew")
        self.form.columnconfigure(1, weight=1)
        self.form.columnconfigure(3, weight=1)
        ttk.Label(self.form, text="Saved server").grid(row=0, column=0, sticky="w", padx=(0, 7), pady=(0, 4))
        self.saved_box = ttk.Combobox(self.form, state="readonly")
        self.saved_box.grid(row=0, column=1, columnspan=2, sticky="ew", pady=(0, 4))
        self.saved_box.bind("<<ComboboxSelected>>", self.choose)
        self.forget_button = ttk.Button(self.form, text="Forget Server", command=self.forget)
        self.forget_button.grid(row=0, column=3, sticky="e", pady=(0, 4))

        self.host_entry = self.entry(self.form, "SSH host", self.host, 1, 0)
        self.user_entry = self.entry(self.form, "SSH user", self.username, 1, 2)
        self.secret_label = ttk.Label(self.form, text="SSH password")
        self.secret_label.grid(row=2, column=0, sticky="w", padx=(0, 7), pady=(0, 4))
        self.secret_entry = ttk.Entry(self.form, textvariable=self.secret, show="•", width=22)
        self.secret_entry.grid(row=2, column=1, sticky="ew", padx=(0, 8), pady=(0, 4))
        self.secret_entry.bind("<Return>", lambda _event: self.submit())
        self.password_entry = self.entry(self.form, "Operator password", self.password, 2, 2, masked=True)

        options = ttk.Frame(self.form)
        options.grid(row=3, column=0, columnspan=4, sticky="ew", pady=(2, 0))
        self.advanced_button = ttk.Button(options, text="Advanced…", command=self.toggle_advanced)
        self.advanced_button.pack(side="left")
        ttk.Label(options, textvariable=self.saved_message).pack(side="left", padx=8)
        self.connect_button = ttk.Button(options, text="Connect", command=self.submit)
        self.connect_button.pack(side="right")

        self.advanced = ttk.Labelframe(self.form, text="SSH settings", padding=6)
        self.advanced.grid(row=4, column=0, columnspan=4, sticky="ew", pady=(6, 0))
        self.advanced.grid_remove()
        self.advanced.columnconfigure(1, weight=1)
        self.advanced.columnconfigure(3, weight=1)
        ssh_port = self.entry(self.advanced, "SSH port", self.port, 0, 0)
        bridge_port = self.entry(self.advanced, "Bridge port", self.bridge_port, 0, 2)
        ttk.Label(self.advanced, text="Authentication").grid(row=1, column=0, sticky="w", pady=(0, 4))
        self.method_box = ttk.Combobox(self.advanced, textvariable=self.method, values=AUTH_METHODS, state="readonly")
        self.method_box.grid(row=1, column=1, columnspan=2, sticky="ew", padx=(0, 8), pady=(0, 4))
        self.key_label = ttk.Label(self.advanced, text="Private key")
        self.key_label.grid(row=2, column=0, sticky="w")
        self.key_entry = ttk.Entry(self.advanced, textvariable=self.key_file)
        self.key_entry.grid(row=2, column=1, columnspan=2, sticky="ew", padx=(0, 8))
        self.browse_button = ttk.Button(self.advanced, text="Browse…", command=self.browse)
        self.browse_button.grid(row=2, column=3, sticky="w")
        self.disconnect_button = ttk.Button(parent, text="Disconnect", command=disconnect)
        self.fields = (self.host_entry, self.user_entry, self.password_entry, self.secret_entry, self.key_entry,
                       ssh_port, bridge_port, self.browse_button,
                       self.connect_button, self.advanced_button)
        for variable in (self.host, self.username, self.port, self.bridge_port, self.method, self.key_file):
            variable.trace_add("write", self.edited)
        self.select_defaults(defaults)

    def entry(self, parent: ttk.Frame, label: str, variable: tk.StringVar, row: int, column: int,
              *, masked: bool = False) -> ttk.Entry:
        ttk.Label(parent, text=label).grid(row=row, column=column, sticky="w", padx=(0, 7), pady=(0, 4))
        entry = ttk.Entry(parent, textvariable=variable, width=22, show="•" if masked else "")
        entry.grid(row=row, column=column + 1, sticky="ew", padx=(0, 8) if column == 0 else 0, pady=(0, 4))
        entry.bind("<Return>", lambda _event: self.submit())
        return entry

    def selected(self) -> ServerProfile | None:
        index = self.saved_box.current()
        return self.profiles[index - 1] if 1 <= index <= len(self.profiles) else None

    def select_defaults(self, defaults: SSHLogin) -> None:
        self.saved_box.configure(values=("New server", *(item.label for item in self.profiles)))
        index = next((i for i, item in enumerate(self.profiles, start=1)
                      if (item.address == ServerProfile(defaults).address if defaults.username
                          else item.login.host == defaults.host)), 0) if defaults.host else int(bool(self.profiles))
        self.saved_box.current(index)
        self.populate(self.selected(), defaults)

    def choose(self, _event: tk.Event) -> None:
        self.populate(self.selected())

    def populate(self, profile: ServerProfile | None, defaults: SSHLogin = SSHLogin()) -> None:
        login = profile.login if profile else defaults
        self.loading = True
        self.host.set(login.host)
        self.username.set(login.username)
        self.port.set(str(login.port))
        self.bridge_port.set(str(login.bridge_port))
        self.method.set(login.method)
        self.key_file.set(login.key_file)
        self.clear_passwords()
        self.loading = False
        self.update_state(self.connected, self.busy)
        self.show_saved_ssh()

    def edited(self, *_args) -> None:
        if self.loading:
            return
        if self.selected() is not None:
            self.saved_box.current(0)
            self.clear_passwords()
        self.update_state(self.connected, self.busy)
        self.show_saved_ssh()

    def show_saved_ssh(self) -> None:
        try:
            profile = self.saved_ssh(self.read_login())
        except ValueError:
            profile = None
        self.saved_message.set("SSH credential saved" if profile and profile.protected else "")

    def read_login(self) -> SSHLogin:
        return SSHLogin.parse(self.host.get(), self.port.get(), self.username.get(), self.bridge_port.get(),
                              self.method.get(), self.key_file.get(), self.secret.get(), require_secret=False)

    def saved_ssh(self, login: SSHLogin) -> ServerProfile | None:
        return next((profile for profile in self.profiles if profile.protected and profile.matches_ssh(login)), None)

    def clear_passwords(self) -> None:
        self.secret.set("")
        self.password.set("")

    def toggle_advanced(self) -> None:
        self.advanced_open = not self.advanced_open
        if self.advanced_open:
            self.advanced.grid()
        else:
            self.advanced.grid_remove()

    def browse(self) -> None:
        path = filedialog.askopenfilename(title="Choose SSH private key", parent=self.form)
        if path:
            self.key_file.set(path)

    def forget(self) -> None:
        profile = self.selected()
        if profile is None or self.busy or self.connected:
            return
        try:
            self.profiles = update_profiles(self.path, profile, forget=True)
        except ProfileError as error:
            self.status.set(str(error))
        else:
            self.select_defaults(SSHLogin(host=profile.login.host))
            self.status.set("Saved server removed.")

    def update_state(self, connected: bool, busy: bool) -> None:
        self.connected, self.busy = connected, busy
        mode = self.method.get()
        self.secret_label.configure(text="Key passphrase" if mode == PRIVATE_KEY else "SSH password")
        for widget in (self.key_label, self.key_entry, self.browse_button):
            if mode == PRIVATE_KEY:
                widget.grid()
            else:
                widget.grid_remove()
        for widget in (self.secret_label, self.secret_entry):
            if mode == SSH_AGENT:
                widget.grid_remove()
            else:
                widget.grid()

        if connected:
            self.form.grid_remove()
            self.disconnect_button.grid(row=0, column=0, sticky="e")
        else:
            self.disconnect_button.grid_remove()
            self.form.grid()
        self.disconnect_button.configure(state="disabled" if busy else "normal")
        states = "disabled" if busy else "normal"
        for widget in self.fields:
            widget.configure(state=states)
        self.saved_box.configure(state="disabled" if busy else "readonly")
        self.method_box.configure(state="disabled" if busy else "readonly")
        self.forget_button.configure(state="normal" if self.selected() and not busy else "disabled")

    def submit(self) -> None:
        if self.busy or self.connected:
            return
        ssh = self.secret.get()
        try:
            password = operator_password(self.password.get())
            login = self.read_login()
            if not ssh and login.method != SSH_AGENT and (profile := self.saved_ssh(login)):
                ssh = profile.recover_ssh()
            if login.method == PASSWORD and not ssh:
                raise ProfileError("Enter your SSH password.")
            login = replace(login, secret="" if login.method == SSH_AGENT else ssh)
        except ValueError as error:
            self.status.set(str(error))
            return
        self.password.set("")
        self.connect(login, password)

    def remember_success(self, login: SSHLogin) -> str:
        try:
            self.profiles = save_profile(self.path, login)
        except ProfileError as error:
            self.clear_passwords()
            return str(error)
        self.select_defaults(replace(login, secret=""))
        return ""
