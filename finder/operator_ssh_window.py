"""Ask for the login for an operator's SSH server."""

import tkinter as tk
from tkinter import filedialog, ttk

from .operator_ssh import AUTH_METHODS, PASSWORD, PRIVATE_KEY, SSHLogin


class SSHLoginDialog:
    def __init__(self, parent: tk.Toplevel, defaults: SSHLogin) -> None:
        self.result: SSHLogin | None = None
        self.window = tk.Toplevel(parent)
        self.window.title("Connect via SSH")
        self.window.transient(parent)
        self.window.minsize(460, 240)

        self.host = tk.StringVar(self.window, defaults.host)
        self.port = tk.StringVar(self.window, str(defaults.port))
        self.username = tk.StringVar(self.window, defaults.username)
        self.bridge_port = tk.StringVar(self.window, str(defaults.bridge_port))
        self.method = tk.StringVar(self.window, defaults.method)
        self.key_file = tk.StringVar(self.window, defaults.key_file)
        self.secret = tk.StringVar(self.window)
        self.status = tk.StringVar(self.window)

        panel = ttk.Frame(self.window, padding=10)
        panel.pack(fill="both", expand=True)
        panel.columnconfigure(1, weight=1)
        for row, label, variable in (
            (0, "SSH host", self.host), (1, "SSH user", self.username),
            (2, "SSH port", self.port), (3, "Bridge port on server", self.bridge_port),
        ):
            ttk.Label(panel, text=label).grid(row=row, column=0, sticky="w", padx=(0, 8), pady=(0, 4))
            entry = ttk.Entry(panel, textvariable=variable)
            entry.grid(row=row, column=1, sticky="ew", pady=(0, 4))
            if row == 0:
                self.host_entry = entry
            elif row == 1:
                self.user_entry = entry
        ttk.Label(panel, text="Authentication").grid(row=4, column=0, sticky="w", pady=(0, 4))
        method = ttk.Combobox(panel, values=AUTH_METHODS, textvariable=self.method, state="readonly")
        method.grid(row=4, column=1, sticky="ew", pady=(0, 4))
        method.bind("<<ComboboxSelected>>", self.update_authentication)

        self.key_label = ttk.Label(panel, text="Private key")
        self.key_label.grid(row=5, column=0, sticky="w", pady=(0, 4))
        self.key_picker = ttk.Frame(panel)
        self.key_picker.grid(row=5, column=1, sticky="ew", pady=(0, 4))
        ttk.Entry(self.key_picker, textvariable=self.key_file).pack(side="left", fill="x", expand=True)
        ttk.Button(self.key_picker, text="Browse…", command=self.browse).pack(side="left", padx=(5, 0))

        self.secret_label = ttk.Label(panel)
        self.secret_label.grid(row=6, column=0, sticky="w", pady=(0, 4))
        self.secret_entry = ttk.Entry(panel, textvariable=self.secret, show="•")
        self.secret_entry.grid(row=6, column=1, sticky="ew", pady=(0, 4))
        ttk.Label(panel, textvariable=self.status, wraplength=430).grid(row=7, column=0, columnspan=2, sticky="ew")
        controls = ttk.Frame(panel)
        controls.grid(row=8, column=0, columnspan=2, sticky="e", pady=(8, 0))
        ttk.Button(controls, text="Connect", command=self.submit).pack(side="left", padx=(0, 5))
        ttk.Button(controls, text="Cancel", command=self.close).pack(side="left")
        self.window.protocol("WM_DELETE_WINDOW", self.close)
        self.window.bind("<Return>", lambda _event: self.submit())
        self.window.bind("<Escape>", lambda _event: self.close())
        self.update_authentication()
        self.window.wait_visibility()
        self.window.grab_set()
        if not self.host.get():
            self.host_entry.focus_set()
        elif not self.username.get():
            self.user_entry.focus_set()
        else:
            self.secret_entry.focus_set()
        parent.wait_window(self.window)

    def update_authentication(self, _event=None) -> None:
        self.secret.set("")
        method = self.method.get()
        for widget in (self.key_label, self.key_picker):
            if method == PRIVATE_KEY:
                widget.grid()
            else:
                widget.grid_remove()
        if method in (PASSWORD, PRIVATE_KEY):
            self.secret_label.configure(text="SSH password" if method == PASSWORD else "Key passphrase (optional)")
            self.secret_label.grid()
            self.secret_entry.grid()
        else:
            self.secret_label.grid_remove()
            self.secret_entry.grid_remove()

    def browse(self) -> None:
        path = filedialog.askopenfilename(title="Choose SSH private key", parent=self.window)
        if path:
            self.key_file.set(path)

    def submit(self) -> None:
        try:
            self.result = SSHLogin.parse(self.host.get(), self.port.get(), self.username.get(), self.bridge_port.get(),
                                         self.method.get(), self.key_file.get(), self.secret.get())
        except ValueError as error:
            self.status.set(str(error))
            return
        self.close()

    def close(self) -> None:
        self.secret.set("")
        self.window.destroy()
