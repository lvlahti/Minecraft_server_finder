"""Groups, user permissions, tracks, and configuration in the LuckPerms tab."""

from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from datetime import datetime, timezone
from math import ceil
import tkinter as tk
from tkinter import ttk
from uuid import UUID

from .minecraft_window import when_finished
from .operator_actions import ActionDialog, positive_integer
from .operator_bridge import BridgeConnection, BridgeError
from .operator_luckperms import (
    NODE_PAGE, PRIMARY_POLICIES, LuckCatalog, LuckGroup, LuckNode, LuckPage, LuckSettings, LuckTrack,
    luck_catalog, luck_page, luck_settings,
)
from .operator_role import RoleWindow
from .operator_ssh import SSHError
from .operator_tools import datetime_field
from .operator_world import add_scrollbars


class PermissionTable:
    def __init__(self, parent: ttk.Frame, panel: "LuckPermsPanel", kind: str) -> None:
        self.panel, self.kind = panel, kind
        self.target: dict = {}
        self.page: LuckPage | None = None
        self.filter = tk.StringVar(parent)
        self.pager = tk.StringVar(parent)
        box = ttk.Labelframe(parent, text="Direct permissions and metadata", padding=5)
        box.pack(fill="both", expand=True)
        box.columnconfigure(0, weight=1)
        box.rowconfigure(1, weight=1)
        toolbar = ttk.Frame(box)
        toolbar.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 4))
        self.add_button = ttk.Menubutton(toolbar, text="Add…")
        self.add_button.pack(side="left")
        menu = tk.Menu(self.add_button, tearoff=False)
        for name in ("Permission", "Parent Group", "Prefix", "Suffix", "Metadata"):
            menu.add_command(label=name, command=lambda selected=name: self.edit(selected))
        self.add_button.configure(menu=menu)
        self.edit_button = ttk.Button(toolbar, text="Edit…", command=self.edit_selected)
        self.edit_button.pack(side="left", padx=4)
        self.remove_button = ttk.Button(toolbar, text="Remove", command=self.remove)
        self.remove_button.pack(side="left")
        self.search_button = ttk.Button(toolbar, text="Filter", command=lambda: self.load(0))
        self.search_button.pack(side="right")
        self.search = ttk.Entry(toolbar, textvariable=self.filter, width=16)
        self.search.pack(side="right", padx=(4, 4))
        self.search.bind("<Return>", lambda _event: self.load(0))
        self.table = ttk.Treeview(box, columns=("node", "value", "contexts", "expiry"), show="headings",
                                  selectmode="browse", height=7)
        for key, label, width in (("node", "Node", 230), ("value", "Value", 64),
                                  ("contexts", "Contexts", 125), ("expiry", "Expires", 145)):
            self.table.heading(key, text=label)
            self.table.column(key, width=width, minwidth=55)
        self.table.grid(row=1, column=0, sticky="nsew")
        add_scrollbars(box, self.table, 1, horizontal=True)
        self.table.bind("<<TreeviewSelect>>", lambda _event: self.controls())
        self.table.bind("<Double-1>", lambda _event: self.edit_selected())
        nav = ttk.Frame(box)
        nav.grid(row=3, column=0, columnspan=2, sticky="ew", pady=(4, 0))
        ttk.Label(nav, textvariable=self.pager).pack(side="left")
        self.next = ttk.Button(nav, text="Next", command=lambda: self.load(self.page.offset + NODE_PAGE))
        self.next.pack(side="right")
        self.prev = ttk.Button(nav, text="Prev", command=lambda: self.load(self.page.offset - NODE_PAGE))
        self.prev.pack(side="right", padx=(0, 4))
        self.controls()

    def set_target(self, **target: str) -> None:
        self.target = target
        self.filter.set("")
        self.page = None
        self.table.delete(*self.table.get_children())
        self.pager.set("")
        self.controls()
        if target:
            self.load(0)

    def load(self, offset: int) -> None:
        if self.target:
            self.panel.run("Reading permissions…", self.show, luck_page, f"read-{self.kind}",
                           {**self.target, "offset": offset, "filter": self.filter.get().strip()[:100]})

    def show(self, page: LuckPage, message: str = "") -> None:
        self.page = page
        self.table.delete(*self.table.get_children())
        for node in page.nodes:
            when = datetime_field(node.expires)
            expiration = when.astimezone().strftime("%Y-%m-%d %H:%M") if when else "Permanent"
            pairings = ", ".join(f"{key}={value}" for key, value in node.contexts)
            self.table.insert("", "end", iid=node.id, values=(node.key, "Allow" if node.allowed else "Deny",
                                                             pairings, expiration))
        self.pager.set(f"{page.offset + 1:,}–{page.offset + len(page.nodes):,} / {page.total:,}" if page.total else "0 nodes")
        if self.kind == "user":
            self.target = {"uuid": page.uuid}
            self.panel.player_title.set(f"{page.name} · Role {page.primary}")
        self.panel.status.set(message)
        self.controls()

    def selected(self) -> LuckNode | None:
        selected = self.table.selection()
        return next((node for node in self.page.nodes if selected and node.id == selected[0]), None) if self.page else None

    def controls(self) -> None:
        enabled = not self.panel.busy and bool(self.target)
        page = self.page
        for widget, ready in ((self.add_button, page), (self.edit_button, self.selected()),
                              (self.remove_button, self.selected()), (self.search, True), (self.search_button, True),
                              (self.prev, page and page.offset > 0),
                              (self.next, page and page.offset + NODE_PAGE < page.total)):
            widget.configure(state="normal" if enabled and ready else "disabled")

    def edit_selected(self) -> None:
        if node := self.selected():
            self.edit("Permission", node)

    def edit(self, kind: str, node: LuckNode | None = None) -> None:
        if not self.page or self.panel.busy:
            return
        title = "Edit Node" if node else f"Add {kind}"
        dialog = ActionDialog(self.panel.window, "Save", title, lambda values: self.write("set-node", values))
        self.build_node_fields(dialog, kind, node)

    def build_node_fields(self, dialog: ActionDialog, kind: str, node: LuckNode | None) -> None:
        panel = dialog.fields
        width = 43
        key = tk.StringVar(dialog.window, value=node.key if node else "")
        allowed = tk.BooleanVar(dialog.window, value=node.allowed if node else True)
        prefix = tk.StringVar(dialog.window, value="100")
        contexts = tk.StringVar(dialog.window, value=", ".join(f"{k}={v}" for k, v in node.contexts) if node else "")
        expiry = datetime_field(node.expires) if node else None
        initial_minutes = str(max(1, ceil((expiry - datetime.now(timezone.utc)).total_seconds() / 60))) if expiry else ""
        minutes = tk.StringVar(dialog.window, value=initial_minutes)
        labels = {"Permission": "Permission node", "Parent Group": "Group", "Prefix": "Prefix",
                  "Suffix": "Suffix", "Metadata": "Key=value"}
        ttk.Label(panel, text=labels[kind]).pack(anchor="w")
        if kind == "Parent Group":
            groups = tuple(group.name for group in self.panel.catalog.groups)
            entry = ttk.Combobox(panel, values=groups, textvariable=key, state="readonly", width=width)
        else:
            entry = ttk.Entry(panel, textvariable=key, width=width)
        entry.pack(fill="x", pady=(0, 5))
        if kind in ("Prefix", "Suffix"):
            ttk.Label(panel, text="Priority").pack(anchor="w")
            ttk.Entry(panel, textvariable=prefix, width=10).pack(anchor="w", pady=(0, 5))
        ttk.Checkbutton(panel, text="Allow", variable=allowed).pack(anchor="w", pady=(0, 5))
        ttk.Label(panel, text="Contexts (server=lobby, world=world)").pack(anchor="w")
        ttk.Entry(panel, textvariable=contexts, width=width).pack(fill="x", pady=(0, 5))
        ttk.Label(panel, text="Expires in minutes (blank for permanent)").pack(anchor="w")
        ttk.Entry(panel, textvariable=minutes, width=12).pack(anchor="w")

        def read() -> dict:
            raw = key.get().strip()
            if not raw:
                raise ValueError("Enter a permission or choose a group.")
            if kind == "Parent Group":
                raw = f"group.{raw}"
            elif kind in ("Prefix", "Suffix"):
                try:
                    priority = int(prefix.get())
                except ValueError:
                    priority = -1
                if not 0 <= priority <= 2**31 - 1:
                    raise ValueError("Enter a non-negative prefix or suffix priority.")
                raw = f"{kind.lower()}.{priority}.{raw}"
            elif kind == "Metadata":
                name, _, value = raw.partition("=")
                if not name.strip() or not value.strip():
                    raise ValueError("Enter metadata in the form key=value.")
                raw = f"meta.{name.strip()}.{value.strip()}"
            pairs = []
            if contexts.get().strip():
                for item in contexts.get().split(","):
                    name, _, value = item.strip().partition("=")
                    if not name or not value.strip():
                        raise ValueError("Use key=value for each context.")
                    pairs.append({"key": name, "value": value.strip()})
            options = {"key": raw, "value": allowed.get(), "contexts": pairs}
            if node is not None:
                options["nodeId"] = node.id
            if expiry is not None and minutes.get().strip() == initial_minutes:
                options["keepExpiry"] = True
            elif minutes.get().strip():
                options["minutes"] = positive_integer(minutes.get(), "expiry minutes")
            return options

        dialog.finish_layout(read, entry)

    def remove(self) -> None:
        if node := self.selected():
            self.write("remove-node", {"nodeId": node.id})

    def write(self, action: str, values: dict) -> bool:
        if self.page is None:
            return False
        query = {"target": self.kind, **self.target, "offset": self.page.offset,
                 "filter": self.filter.get().strip()[:100], **values}
        message = "Node removed." if action == "remove-node" else "Node saved."
        return self.panel.run("Saving permissions…", lambda result: self.show(result, message), luck_page, action, query)


class LuckPermsPanel:
    def __init__(self, parent: ttk.Frame, io: ThreadPoolExecutor, connection: BridgeConnection) -> None:
        self.io, self.connection = io, connection
        self.window = ttk.Frame(parent, padding=6)
        self.window.pack(fill="both", expand=True)
        self.busy = False
        self.loaded = False
        self.catalog = LuckCatalog((), ())
        self.config: LuckSettings | None = None
        self.role_window: RoleWindow | None = None
        self.status = tk.StringVar(self.window)
        self.tabs = ttk.Notebook(self.window)
        self.tabs.pack(fill="both", expand=True)
        self.group_tab, self.player_tab, self.track_tab, self.settings_tab = (
            ttk.Frame(self.tabs, padding=6) for _ in range(4)
        )
        for tab, title in ((self.group_tab, "Groups"), (self.player_tab, "Players"),
                           (self.track_tab, "Tracks"), (self.settings_tab, "Settings")):
            self.tabs.add(tab, text=title)
        self.build_groups()
        self.build_players()
        self.build_tracks()
        self.build_settings()
        footer = ttk.Frame(self.window)
        footer.pack(fill="x", pady=(6, 0))
        self.refresh_button = ttk.Button(footer, text="Refresh", command=self.refresh)
        self.refresh_button.pack(side="right")
        ttk.Label(footer, textvariable=self.status, wraplength=500).pack(side="left", fill="x", expand=True)
        self.tabs.bind("<<NotebookTabChanged>>", lambda _event: self.show_tab())
        self.window.bind("<Map>", self.on_map)
        self.controls()

    def build_groups(self) -> None:
        row = ttk.Frame(self.group_tab)
        row.pack(fill="x", pady=(0, 5))
        self.group = tk.StringVar(self.window)
        ttk.Label(row, text="Group").pack(side="left", padx=(0, 5))
        self.group_box = ttk.Combobox(row, state="readonly", textvariable=self.group, width=20)
        self.group_box.pack(side="left")
        self.group_box.bind("<<ComboboxSelected>>", lambda _event: self.select_group())
        self.group_new = ttk.Button(row, text="New…", command=lambda: self.create("group"))
        self.group_meta = ttk.Button(row, text="Properties…", command=self.edit_group)
        self.group_delete = ttk.Button(row, text="Delete", command=lambda: self.catalog_write("group-delete", name=self.group.get()))
        for button in (self.group_new, self.group_meta, self.group_delete):
            button.pack(side="left", padx=(4, 0))
        self.group_nodes = PermissionTable(self.group_tab, self, "group")

    def build_players(self) -> None:
        row = ttk.Frame(self.player_tab)
        row.pack(fill="x")
        self.user = tk.StringVar(self.window)
        self.player_title = tk.StringVar(self.window)
        ttk.Label(row, text="Username or UUID").pack(side="left", padx=(0, 5))
        self.user_entry = ttk.Entry(row, textvariable=self.user)
        self.user_entry.pack(side="left", fill="x", expand=True)
        self.user_entry.bind("<Return>", lambda _event: self.lookup_user())
        self.open_user = ttk.Button(row, text="Open", command=self.lookup_user)
        self.open_user.pack(side="left", padx=5)
        self.user_role = ttk.Button(row, text="Change Role…", command=self.change_role)
        self.user_role.pack(side="left")
        ttk.Label(self.player_tab, textvariable=self.player_title).pack(anchor="w", pady=5)
        self.user_nodes = PermissionTable(self.player_tab, self, "user")

    def build_tracks(self) -> None:
        row = ttk.Frame(self.track_tab)
        row.pack(fill="x", pady=(0, 5))
        self.track = tk.StringVar(self.window)
        ttk.Label(row, text="Track").pack(side="left", padx=(0, 5))
        self.track_box = ttk.Combobox(row, state="readonly", textvariable=self.track, width=20)
        self.track_box.pack(side="left")
        self.track_box.bind("<<ComboboxSelected>>", lambda _event: self.render_track())
        self.track_new = ttk.Button(row, text="New…", command=lambda: self.create("track"))
        self.track_delete = ttk.Button(row, text="Delete", command=lambda: self.catalog_write("track-delete", name=self.track.get()))
        for button in (self.track_new, self.track_delete):
            button.pack(side="left", padx=(4, 0))
        body = ttk.Frame(self.track_tab)
        body.pack(fill="both", expand=True)
        body.columnconfigure(0, weight=1)
        body.rowconfigure(0, weight=1)
        self.track_table = ttk.Treeview(body, columns=("position", "group"), show="headings", selectmode="browse", height=7)
        self.track_table.heading("position", text="Position")
        self.track_table.column("position", width=75, stretch=False)
        self.track_table.heading("group", text="Group")
        self.track_table.column("group", width=180)
        self.track_table.grid(row=0, column=0, sticky="nsew")
        add_scrollbars(body, self.track_table, 0)
        self.track_table.bind("<<TreeviewSelect>>", lambda _event: self.controls())
        tools = ttk.Frame(self.track_tab)
        tools.pack(fill="x", pady=(5, 0))
        self.track_group = tk.StringVar(self.window)
        self.track_group_box = ttk.Combobox(tools, textvariable=self.track_group, state="readonly", width=17)
        self.track_group_box.pack(side="left")
        self.track_group_box.bind("<<ComboboxSelected>>", lambda _event: self.controls())
        self.track_add = ttk.Button(tools, text="Add Group", command=lambda: self.track_step("append", self.track_group.get()))
        self.track_add.pack(side="left", padx=(4, 8))
        self.track_steps = {}
        for step, label in (("up", "Up"), ("down", "Down"), ("remove", "Remove")):
            button = ttk.Button(tools, text=label, command=lambda operation=step: self.track_step(operation))
            button.pack(side="left", padx=(0, 4))
            self.track_steps[step] = button

    def build_settings(self) -> None:
        options = ttk.Labelframe(self.settings_tab, text="Primary group and context", padding=8)
        options.pack(fill="x")
        self.server = tk.StringVar(self.window)
        self.policy = tk.StringVar(self.window)
        self.flags = tuple(tk.BooleanVar(self.window) for _ in range(4))
        ttk.Label(options, text="Server context").grid(row=0, column=0, sticky="w", padx=(0, 6))
        self.server_entry = ttk.Entry(options, textvariable=self.server, width=22)
        self.server_entry.grid(row=0, column=1, sticky="ew")
        ttk.Label(options, text="Primary group policy").grid(row=1, column=0, sticky="w", padx=(0, 6), pady=(6, 0))
        self.policy_box = ttk.Combobox(options, values=PRIMARY_POLICIES, textvariable=self.policy, state="readonly", width=21)
        self.policy_box.grid(row=1, column=1, sticky="ew", pady=(6, 0))
        self.config_buttons: list[ttk.Widget] = [self.server_entry]
        for row, (value, text) in enumerate(zip(self.flags, ("Include global permissions", "Include global world permissions",
                                                            "Apply global groups", "Apply global world groups")), start=2):
            control = ttk.Checkbutton(options, text=text, variable=value)
            control.grid(row=row, column=0, columnspan=2, sticky="w", pady=(4, 0))
            self.config_buttons.append(control)
        self.config_apply = ttk.Button(options, text="Apply", command=self.save_config)
        self.config_apply.grid(row=6, column=1, sticky="e", pady=(7, 0))
        self.config_buttons.append(self.config_apply)

    def on_map(self, event: tk.Event) -> None:
        if event.widget is self.window and not self.loaded and not self.busy:
            self.refresh()

    def show_tab(self) -> None:
        if self.tabs.select() == str(self.settings_tab) and self.config is None:
            self.load_config()
        elif self.tabs.select() == str(self.group_tab) and self.group.get() != self.group_nodes.target.get("name", ""):
            self.select_group()

    def refresh(self) -> None:
        if self.tabs.select() == str(self.settings_tab):
            self.load_config()
        else:
            self.run("Reading groups and tracks…", self.show_catalog, luck_catalog)

    def show_catalog(self, catalog: LuckCatalog) -> None:
        self.catalog, self.loaded = catalog, True
        groups = tuple(group.name for group in catalog.groups)
        tracks = tuple(track.name for track in catalog.tracks)
        self.group_box.configure(values=groups)
        self.track_group_box.configure(values=groups)
        self.track_box.configure(values=tracks)
        if self.group.get() not in groups:
            self.group.set(groups[0] if groups else "")
        if self.track.get() not in tracks:
            self.track.set(tracks[0] if tracks else "")
        self.render_track()
        self.status.set("")
        if self.tabs.select() == str(self.group_tab):
            self.select_group()
        elif self.tabs.select() == str(self.settings_tab) and self.config is None:
            self.load_config()

    def select_group(self) -> None:
        name = self.group.get()
        self.group_nodes.set_target(**({"name": name} if name else {}))

    def lookup_user(self) -> None:
        if self.busy:
            return
        raw = self.user.get().strip()
        if not raw:
            self.status.set("Enter a username or UUID.")
            return
        try:
            key, value = "uuid", str(UUID(raw))
        except ValueError:
            key, value = "name", raw
        self.player_title.set("")
        self.user_nodes.set_target(**{key: value})

    def change_role(self) -> None:
        page = self.user_nodes.page
        if page and page.uuid and not self.busy:
            if self.role_window and self.role_window.window.winfo_exists():
                self.role_window.window.destroy()
            self.role_window = RoleWindow(self.window, self.io, self.connection, page.uuid, page.name, self.role_changed)

    def role_changed(self, page: LuckPage) -> None:
        if self.user_nodes.page and self.user_nodes.page.uuid == page.uuid:
            self.user_nodes.show(page, "Role saved.")

    def create(self, kind: str) -> None:
        dialog = ActionDialog(self.window, "Create", f"New {kind}",
                              lambda options: self.catalog_write(f"{kind}-create", **options))
        ttk.Label(dialog.fields, text="Name").pack(anchor="w")
        value = tk.StringVar(dialog.window)
        entry = ttk.Entry(dialog.fields, textvariable=value, width=25)
        entry.pack(fill="x")

        def read() -> dict:
            name = value.get().strip().lower()
            if not name:
                raise ValueError(f"Enter a {kind} name.")
            return {"name": name}

        dialog.finish_layout(read, entry)

    def edit_group(self) -> None:
        group = self.selected_group()
        if group is None or self.busy:
            return
        dialog = ActionDialog(self.window, "Save", group.name,
                              lambda values: self.catalog_write("group-meta", name=group.name, **values))
        display = tk.StringVar(dialog.window, value=group.display)
        weight = tk.StringVar(dialog.window, value="" if group.weight is None else str(group.weight))
        ttk.Label(dialog.fields, text="Display name").pack(anchor="w")
        entry = ttk.Entry(dialog.fields, textvariable=display)
        entry.pack(fill="x", pady=(0, 5))
        ttk.Label(dialog.fields, text="Weight (blank for default)").pack(anchor="w")
        ttk.Entry(dialog.fields, textvariable=weight, width=12).pack(anchor="w")

        def read() -> dict:
            raw = weight.get().strip()
            try:
                number = int(raw) if raw else None
                if number is not None and not -2**31 <= number < 2**31:
                    raise ValueError
            except ValueError:
                raise ValueError("Enter a valid integer group weight.") from None
            return {"display": display.get()} if number is None else {"display": display.get(), "weight": number}

        dialog.finish_layout(read, entry)

    def selected_group(self) -> LuckGroup | None:
        return next((group for group in self.catalog.groups if group.name == self.group.get()), None)

    def selected_track(self) -> LuckTrack | None:
        return next((track for track in self.catalog.tracks if track.name == self.track.get()), None)

    def catalog_write(self, action: str, **values) -> bool:
        return self.run("Updating LuckPerms…", self.show_catalog, luck_catalog, action, values)

    def render_track(self) -> None:
        selected = self.track_table.selection()
        self.track_table.delete(*self.track_table.get_children())
        track = self.selected_track()
        if track:
            for index, group in enumerate(track.groups, start=1):
                self.track_table.insert("", "end", iid=group, values=(index, group))
            if selected and selected[0] in track.groups:
                self.track_table.selection_set(selected[0])
        self.controls()

    def track_step(self, step: str, group: str = "") -> None:
        selected = self.track_table.selection()
        group = group or (selected[0] if selected else "")
        if group:
            self.catalog_write("track-step", name=self.track.get(), step=step, group=group)

    def load_config(self) -> None:
        self.run("Reading LuckPerms settings…", self.show_config, luck_settings)

    def show_config(self, settings: LuckSettings, message: str = "") -> None:
        self.config = settings
        self.server.set(settings.server)
        self.policy.set(settings.primary)
        for flag, value in zip(self.flags, (settings.include_global, settings.include_global_world,
                                            settings.apply_global_groups, settings.apply_global_world_groups)):
            flag.set(value)
        self.status.set(message)

    def save_config(self) -> None:
        if self.policy.get() not in PRIMARY_POLICIES or not self.server.get().strip():
            self.status.set("Enter a server context and a primary-group policy.")
            return
        update = LuckSettings(self.server.get().strip(), self.policy.get(), *(flag.get() for flag in self.flags))
        self.run("Saving LuckPerms settings…",
                 lambda settings: self.show_config(settings, "Configuration saved. Reload requested."),
                 luck_settings, update)

    def controls(self) -> None:
        ready = not self.busy
        group, track = self.selected_group(), self.selected_track()
        selected = self.track_table.selection()
        position = track.groups.index(selected[0]) if track and selected and selected[0] in track.groups else -1
        for widget, available in ((self.refresh_button, True), (self.group_new, True), (self.group_meta, group),
                                  (self.group_delete, group and group.name != "default"), (self.track_new, True),
                                  (self.track_delete, track), (self.track_add, track and self.track_group.get()),
                                  (self.track_steps["up"], position > 0), (self.track_steps["down"],
                                   track and 0 <= position < len(track.groups) - 1),
                                  (self.track_steps["remove"], position >= 0), (self.user_entry, True),
                                  (self.open_user, True), (self.user_role, self.user_nodes.page)):
            widget.configure(state="normal" if ready and available else "disabled")
        for widget in (self.group_box, self.track_box, self.track_group_box):
            widget.configure(state="readonly" if ready else "disabled")
        config_ready = ready and self.config is not None
        self.policy_box.configure(state="readonly" if config_ready else "disabled")
        for widget in self.config_buttons:
            widget.configure(state="normal" if config_ready else "disabled")
        self.group_nodes.controls()
        self.user_nodes.controls()

    def run(self, message: str, receive: Callable, operation: Callable, *args) -> bool:
        if self.busy:
            return False
        self.busy = True
        self.status.set(message)
        self.controls()
        task = self.io.submit(operation, self.connection, *args)
        when_finished(self.window, task, lambda done: self.finished(receive, done))
        return True

    def finished(self, receive: Callable, task: Future) -> None:
        self.busy = False
        try:
            receive(task.result())
        except (BridgeError, SSHError) as error:
            self.status.set(str(error))
        self.controls()
