"""Structured YAML preferences for installed server plugins."""

import json
import tkinter as tk
from tkinter import ttk

from .minecraft_window import when_finished
from .operator_bridge import BridgeError, request_json
from .operator_ssh import SSHError
from .theme import FACE, TEXT


SKINS_SETTINGS = {
    "storage.defaultSkins.enabled": "Enable default skins",
    "storage.defaultSkins.applyForPremium": "Use defaults for premium players",
    "storage.defaultSkins.list": "Default skin names",
    "login.alwaysApplyPremium": "Apply skins on premium login",
    "login.noSkinIfLoginCanceled": "Skip skins for canceled logins",
    "login.offlineModeWarning.enabled": "Offline-mode client warning",
    "commands.skinChangeCooldown": "Skin-change cooldown (seconds)",
    "commands.skinErrorCooldown": "Skin error cooldown (seconds)",
    "commands.skullGetCooldown": "Skull cooldown (seconds)",
    "commands.restrictSkinUrls.enabled": "Restrict skin URLs",
    "commands.restrictSkinUrls.list": "Allowed skin URL prefixes",
    "commands.disabledSkins.enabled": "Block selected skin names",
    "commands.disabledSkins.list": "Blocked skin names",
    "commands.maxHistoryLength": "Maximum skin history",
    "commands.maxFavouriteLength": "Maximum favorites",
    "server.sound.enabled": "Play sound on skin change",
    "server.resourcePackFix": "Reapply skins after resource packs",
}


class PluginConfigEditor(ttk.Frame):
    def __init__(self, parent, io, connection, plugin, *, featured=False):
        super().__init__(parent, padding=8)
        self.io, self.connection, self.plugin = io, connection, plugin
        self.featured = featured
        self.revision = ""
        self.active_file = ""
        self.fields = {}
        self.editing = None
        self.pending = False
        self.loaded = False
        self.file = tk.StringVar(self)
        self.search = tk.StringVar(self)
        self.note = tk.StringVar(self, value="Select a configuration file.")
        self.boolean = tk.BooleanVar(self)
        bar = ttk.Frame(self)
        bar.pack(fill="x", pady=(0, 6))
        if not featured:
            self.file_box = ttk.Combobox(bar, textvariable=self.file, state="disabled", width=26)
            self.file_box.pack(side="left", padx=(0, 6))
            self.file_box.bind("<<ComboboxSelected>>", lambda _event: self.read_file())
            ttk.Button(bar, text="Refresh", command=self.refresh).pack(side="right")
        ttk.Label(bar, text="Search").pack(side="left", padx=(0, 5))
        ttk.Entry(bar, textvariable=self.search).pack(side="left", fill="x", expand=True)
        self.search.trace_add("write", lambda *_: self.render())

        table_frame = ttk.Frame(self)
        table_frame.pack(fill="both", expand=True)
        self.table = ttk.Treeview(table_frame, columns=("value",), show=("tree", "headings"), selectmode="browse")
        self.table.heading("#0", text="Setting")
        self.table.column("#0", width=330)
        self.table.heading("value", text="Saved value")
        self.table.column("value", width=200, minwidth=90)
        scroll = ttk.Scrollbar(table_frame, command=self.table.yview)
        self.table.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.table.pack(side="left", fill="both", expand=True)
        self.table.bind("<<TreeviewSelect>>", self.select)

        self.edit_area = ttk.Frame(self)
        self.edit_area.pack(fill="x", pady=(6, 0))
        self.value = tk.Text(self.edit_area, height=3, background=FACE, foreground=TEXT, wrap="word")
        self.check = ttk.Checkbutton(self.edit_area, text="Enabled", variable=self.boolean)
        footer = ttk.Frame(self)
        footer.pack(fill="x", pady=(6, 0))
        ttk.Label(footer, textvariable=self.note, wraplength=430).pack(side="left", expand=True, fill="x")
        self.save = ttk.Button(footer, text="Save Setting", command=self.apply, state="disabled")
        self.save.pack(side="right", padx=(6, 0))

    def request(self, action, accept, **options):
        if self.pending:
            return
        self.pending = True
        self.save.state(["disabled"])
        if not self.featured:
            self.file_box.configure(state="disabled")
        self.note.set("Saving…" if action == "config-set" else "Reading configuration…")
        task = self.io.submit(request_json, self.connection, "/v1/plugins", 4 * 1024 * 1024,
                              {"action": action, "plugin": self.plugin, **options})

        def finished(job):
            self.pending = False
            try:
                accept(job.result())
            except (BridgeError, SSHError) as error:
                self.note.set(str(error))
            except (KeyError, ValueError, TypeError):
                self.note.set("Bridge returned an invalid configuration response.")
            if not self.pending and not self.featured and self.file_box.cget("values"):
                self.file_box.configure(state="readonly")
            self.update_save()

        when_finished(self, task, finished)

    def refresh(self):
        if self.featured:
            self.file.set("config.yml")
            self.read_file()
        else:
            self.request("config-files", self.show_files)

    def show_files(self, data):
        files = data["files"]
        if not isinstance(files, list) or any(not isinstance(name, str) for name in files):
            raise BridgeError("Bridge returned an invalid configuration file list.")
        self.file_box.configure(values=files)
        if not files:
            self.note.set("No supported YAML settings files are available.")
            return
        if self.file.get() not in files:
            self.file.set("config.yml" if "config.yml" in files else files[0])
        self.read_file()

    def read_file(self):
        if not self.pending and self.file.get():
            self.request("config-read", self.show_document, file=self.file.get())

    def show_document(self, data, *, saved=False):
        revision = data["revision"]
        if not isinstance(revision, str) or len(revision) != 64:
            raise BridgeError("Bridge returned an invalid configuration revision.")
        fields = {row["key"]: row["value"] for row in data["fields"]}
        if self.featured:
            fields = {key: fields[key] for key in SKINS_SETTINGS if key in fields}
        self.revision, self.fields, self.active_file = revision, fields, self.file.get()
        self.loaded = True
        self.render()
        self.note.set("Saved. Reload the plugin or restart as required by its documentation." if saved else
                      "Select a setting to edit." if fields else "No editable settings were found in this file.")

    def render(self):
        selected = self.table.selection()
        self.table.delete(*self.table.get_children())
        query = self.search.get().strip().casefold()
        for key, value in self.fields.items():
            label = SKINS_SETTINGS[key] if self.featured else key
            if query and query not in key.casefold() and query not in label.casefold():
                continue
            display = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
            self.table.insert("", "end", iid=key, text=label, values=(display.replace("\n", " ")[:150],))
        if selected and self.table.exists(selected[0]):
            self.table.selection_set(selected[0])
        self.select()

    def select(self, _event=None):
        selected = self.table.selection()
        self.editing = selected[0] if selected else None
        self.check.pack_forget()
        self.value.pack_forget()
        if self.editing is not None:
            old = self.fields[self.editing]
            if isinstance(old, bool):
                self.boolean.set(old)
                self.check.pack(anchor="w")
            else:
                self.value.delete("1.0", "end")
                self.value.insert("1.0", old if isinstance(old, str) else json.dumps(old, ensure_ascii=False, indent=2))
                self.value.pack(fill="x")
        self.update_save()

    def update_save(self):
        self.save.configure(state="normal" if self.editing is not None and not self.pending
                            and self.active_file == self.file.get() and self.revision else "disabled")

    def apply(self):
        if self.editing is None or self.active_file != self.file.get():
            return
        key = self.editing
        old = self.fields[key]
        try:
            if isinstance(old, bool):
                value = self.boolean.get()
            else:
                raw = self.value.get("1.0", "end-1c")
                value = raw if isinstance(old, str) else json.loads(raw)
                if type(value) is not type(old) and not (type(old) is float and type(value) is int):
                    raise ValueError("Keep the original setting type. Lists use JSON array syntax.")
            if self.featured and type(old) is int and value < 0:
                raise ValueError("Enter zero or a positive whole number.")
        except ValueError as error:
            self.note.set(str(error))
            return
        self.request("config-set", lambda data: self.show_document(data, saved=True), file=self.active_file,
                     revision=self.revision, key=key, value=value)
