"""Structured YAML preferences for installed server plugins."""

import json
import math
import re
import tkinter as tk
from tkinter import simpledialog, ttk

from .minecraft_window import when_finished
from .operator_bridge import BridgeError, request_json
from .operator_players_table import MinecraftTooltip
from .operator_ssh import SSHError
from .theme import FACE, TEXT, resolve_font_family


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
        self.help_by_key = {}
        self.hovered = ""
        self.hover_timer = None
        self.tooltip = MinecraftTooltip(self, resolve_font_family(self))
        self.editing = None
        self.pending = False
        self.loaded = False
        self.file = tk.StringVar(self)
        self.search = tk.StringVar(self)
        self.note = tk.StringVar(self, value="Select a configuration file.")
        self.boolean = tk.BooleanVar(self)
        self.number = tk.StringVar(self)
        self.context = tk.StringVar(self)
        self.unit = tk.StringVar(self)
        self.entries = []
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
        self.table.bind("<Motion>", self.hover)
        for event in ("<Leave>", "<Unmap>", "<Destroy>", "<MouseWheel>", "<ButtonPress>"):
            self.table.bind(event, self.clear_hover, add="+")
        scroll.configure(command=self.scroll_table)

        self.edit_area = ttk.Frame(self)
        self.edit_area.pack(fill="x", pady=(6, 0))
        ttk.Label(self.edit_area, textvariable=self.context, wraplength=635, justify="left").pack(
            anchor="w", pady=(0, 5))
        self.value = tk.Text(self.edit_area, height=3, background=FACE, foreground=TEXT, wrap="word")
        self.check = ttk.Checkbutton(self.edit_area, text="Enabled", variable=self.boolean)
        self.numeric = ttk.Frame(self.edit_area)
        ttk.Entry(self.numeric, textvariable=self.number, width=16).pack(side="left")
        ttk.Label(self.numeric, textvariable=self.unit).pack(side="left", padx=6)
        self.list_editor = ttk.Frame(self.edit_area)
        self.list_rows = tk.Listbox(self.list_editor, height=4, background=FACE, foreground=TEXT, exportselection=False)
        self.list_rows.pack(side="left", fill="both", expand=True)
        list_scroll = ttk.Scrollbar(self.list_editor, command=self.list_rows.yview)
        list_scroll.pack(side="left", fill="y")
        self.list_rows.configure(yscrollcommand=list_scroll.set)
        list_buttons = ttk.Frame(self.list_editor)
        list_buttons.pack(side="left", padx=(6, 0))
        ttk.Button(list_buttons, text="Add…", command=self.add_entry).pack(fill="x")
        ttk.Button(list_buttons, text="Edit…", command=lambda: self.add_entry(edit=True)).pack(fill="x")
        ttk.Button(list_buttons, text="Remove", command=self.remove_entry).pack(fill="x")
        self.list_rows.bind("<Double-1>", lambda _event: self.add_entry(edit=True))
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
        task = self.io.submit(request_json, self.connection, "/v1/plugins", 16 * 1024 * 1024,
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
        self.help_by_key = {row["key"]: row["help"] for row in data["fields"]
                            if isinstance(row.get("help"), str) and row["help"].strip()}
        if self.featured:
            fields = {key: fields[key] for key in SKINS_SETTINGS if key in fields}
        self.revision, self.fields, self.active_file = revision, fields, self.file.get()
        self.loaded = True
        self.render()
        self.note.set("Saved to file. For live changes, use the plugin's reload if supported, or restart the server." if saved else
                      "Select a setting to edit." if fields else "No editable settings were found in this file.")

    def render(self):
        self.clear_hover()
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

    def scroll_table(self, *args):
        self.clear_hover()
        self.table.yview(*args)

    def clear_hover(self, _event=None):
        if self.hover_timer is not None:
            self.after_cancel(self.hover_timer)
            self.hover_timer = None
        self.hovered = ""
        self.tooltip.hide()

    def hover(self, event):
        key = self.table.identify_row(event.y)
        if key == self.hovered:
            return
        self.clear_hover()
        if key in self.fields:
            self.hovered = key
            self.hover_timer = self.after(450, self.show_help)

    def show_help(self):
        self.hover_timer = None
        key = self.hovered
        row = self.table.bbox(key)
        if row and self.table.identify_row(self.table.winfo_pointery() - self.table.winfo_rooty()) == key:
            help_text = self.help_by_key.get(key) or self.fallback_help(key)
            self.tooltip.show(self.table, help_text, row=row)

    def fallback_help(self, key):
        value = self.fields[key]
        label = SKINS_SETTINGS.get(key, key.replace(".", " › "))
        label = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", label).replace("_", " ").replace("-", " ")
        if isinstance(value, bool):
            instruction = "Checked turns this option on. Unchecked turns it off."
        elif isinstance(value, list):
            instruction = "Controls which entries the plugin uses for this setting. Remove every entry to leave the list empty."
        elif isinstance(value, (int, float)):
            instruction = "Sets the numeric value the plugin uses for this option."
        else:
            instruction = "Sets the text or identifier the plugin uses for this option."
        return f"{label}\n{instruction}"

    def select(self, _event=None):
        selected = self.table.selection()
        self.editing = selected[0] if selected else None
        self.check.pack_forget()
        self.value.pack_forget()
        self.numeric.pack_forget()
        self.list_editor.pack_forget()
        self.context.set("")
        if self.editing is not None:
            old = self.fields[self.editing]
            description = self.help_by_key.get(self.editing) or self.fallback_help(self.editing)
            self.context.set(description if len(description) <= 310 else description[:307].rstrip() + "…")
            if isinstance(old, bool):
                self.boolean.set(old)
                self.check.pack(anchor="w")
            elif isinstance(old, list):
                self.entries = list(old)
                self.render_entries()
                self.list_editor.pack(fill="x")
            elif isinstance(old, (int, float)):
                self.number.set(str(old))
                name = self.editing.rsplit(".", 1)[-1].casefold()
                unit = next((word for word in ("milliseconds", "seconds", "minutes", "hours", "days", "ticks")
                             if name.endswith(word)), "")
                if self.featured and name in {"skinchangecooldown", "skinerrorcooldown", "skullgetcooldown"}:
                    unit = "seconds"
                if not unit:
                    match = re.search(r"\b(?:in|unit:?)[ \t]+(milliseconds|seconds|minutes|hours|days|ticks)\b",
                                      description.casefold())
                    unit = match[1] if match else ""
                self.unit.set(unit or ("Whole number" if type(old) is int else "Number"))
                self.numeric.pack(anchor="w")
            else:
                self.value.delete("1.0", "end")
                self.value.insert("1.0", old)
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
            elif isinstance(old, list):
                value = self.entries.copy()
            elif type(old) is int:
                value = int(self.number.get())
            elif type(old) is float:
                value = float(self.number.get())
                if not math.isfinite(value):
                    raise ValueError("Enter a finite number.")
            else:
                value = self.value.get("1.0", "end-1c")
            if value == old:
                self.note.set("No changes to save.")
                return
            if self.featured and type(old) is int and value < 0:
                raise ValueError("Enter zero or a positive whole number.")
        except ValueError as error:
            self.note.set(str(error))
            return
        self.request("config-set", lambda data: self.show_document(data, saved=True), file=self.active_file,
                     revision=self.revision, key=key, value=value)

    def render_entries(self):
        self.list_rows.delete(0, "end")
        for item in self.entries:
            self.list_rows.insert("end", item if isinstance(item, str) else json.dumps(item))

    def remove_entry(self):
        if self.pending:
            return
        for index in reversed(self.list_rows.curselection()):
            del self.entries[index]
        self.render_entries()

    def add_entry(self, edit=False):
        if self.pending:
            return
        selected = self.list_rows.curselection()
        if edit and not selected:
            return
        index = selected[0] if edit else len(self.entries)
        original = self.fields[self.editing]
        item = self.entries[index] if edit else (original[0] if original else "")
        raw = simpledialog.askstring("List Entry", "Enter the value for this entry.",
                                     initialvalue=self.list_rows.get(index) if edit else "",
                                     parent=self.winfo_toplevel())
        if raw is None:
            return
        try:
            value = raw if isinstance(item, str) else json.loads(raw)
            if type(item) is not type(value) and not (type(item) is float and type(value) is int):
                raise ValueError
        except ValueError:
            self.note.set("Use the same value type as the existing entry.")
            return
        self.entries[index:index + int(edit)] = [value]
        self.render_entries()
        self.list_rows.selection_set(index)
