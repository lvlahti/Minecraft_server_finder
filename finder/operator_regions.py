"""WorldGuard region and player management for the Windows operator panel."""

from concurrent.futures import ThreadPoolExecutor
from functools import partial
import tkinter as tk
from tkinter import messagebox, ttk

from .minecraft_window import when_finished
from .operator_bridge import BridgeError, fetch_offline, request_json
from .operator_ssh import SSHError
from .operator_world import ServerPopup, add_scrollbars


def worldguard(connection, world, action, **options):
    return request_json(connection, "/v1/worldguard", 1024 * 1024, {"world": world, "action": action, **options})


def grid_table(parent, columns, selectmode="browse", height=9):
    body = ttk.Frame(parent)
    body.pack(fill="both", expand=True)
    body.rowconfigure(0, weight=1)
    body.columnconfigure(0, weight=1)
    table = ttk.Treeview(body, columns=tuple(name for name, _ in columns), show="headings",
                         selectmode=selectmode, height=height)
    for name, width in columns:
        table.heading(name, text=name)
        table.column(name, width=width, minwidth=55, stretch=False)
    table.grid(sticky="nsew")
    add_scrollbars(body, table, 0, horizontal=True)
    return table


def names(row, domain):
    contacts = row.get(domain, [])
    return ", ".join(("Group " if contact["kind"] == "group" else "") + contact["label"] for contact in contacts)


def selection_points(raw: str) -> list[dict]:
    points = []
    for pair in raw.split(";"):
        coords = pair.replace(",", " ").split()
        if len(coords) != 2:
            raise ValueError("Each point needs an X and a Z. Separate points with semicolons.")
        x, z = map(int, coords)
        points.append({"x": x, "z": z})
    if not 2 <= len(points) <= 64:
        raise ValueError("Enter two opposite corners or 3–64 polygon vertices.")
    return points


def point_text(points):
    return "; ".join(f"{point['x']} {point['z']}" for point in points)


class WorldGuardPanel(ttk.Frame):
    def __init__(self, parent, io: ThreadPoolExecutor, connection, navigate, refresh_map) -> None:
        super().__init__(parent, padding=6)
        self.io, self.connection, self.navigate, self.refresh_map = io, connection, navigate, refresh_map
        self.roster = None
        self.worlds = {}
        self.world = tk.StringVar(self)
        self.region_query = tk.StringVar(self)
        self.player_query = tk.StringVar(self)
        self.player_mode = tk.StringVar(self, "Online")
        self.status = tk.StringVar(self)
        self.jobs = {}
        self.offset = self.player_offset = 0
        self.selected_player = None
        self.editor = None
        self.region_totals = [0, 0]
        self.player_total = 0

        header = ttk.Frame(self)
        header.pack(fill="x", pady=(0, 5))
        ttk.Label(header, text="World").pack(side="left")
        self.world_box = ttk.Combobox(header, textvariable=self.world, width=25, state="readonly")
        self.world_box.pack(side="left", padx=5)
        self.world_box.bind("<<ComboboxSelected>>", lambda _event: self.reset_regions())
        ttk.Button(header, text="Refresh", command=self.refresh).pack(side="right")
        ttk.Label(self, textvariable=self.status).pack(side="bottom", anchor="w", pady=(4, 0))

        self.tabs = ttk.Notebook(self)
        self.tabs.pack(fill="both", expand=True)
        self.players = ttk.Frame(self.tabs, padding=5)
        self.regions = ttk.Frame(self.tabs, padding=5)
        self.tabs.add(self.players, text="Players")
        self.tabs.add(self.regions, text="Regions")
        player_tools = ttk.Frame(self.players)
        player_tools.pack(fill="x", pady=(0, 4))
        player_mode = ttk.Combobox(player_tools, textvariable=self.player_mode, values=("Online", "Offline"),
                                   width=11, state="readonly")
        player_mode.pack(side="left")
        player_mode.bind("<<ComboboxSelected>>", lambda _event: self.search_players())
        player_entry = ttk.Entry(player_tools, textvariable=self.player_query)
        player_entry.pack(side="left", padx=4, fill="x", expand=True)
        player_entry.bind("<Return>", lambda _event: self.search_players())
        ttk.Button(player_tools, text="Search players", command=self.search_players).pack(side="left")
        ttk.Button(player_tools, text="‹", width=3, command=lambda: self.page_players(-1)).pack(side="left", padx=(6, 2))
        ttk.Button(player_tools, text="›", width=3, command=lambda: self.page_players(1)).pack(side="left")
        self.player_table = grid_table(self.players, (("Player", 210), ("UUID", 300)), height=5)
        self.player_table.bind("<<TreeviewSelect>>", self.select_player)
        self.player_regions = self.region_table(self.players, True)
        self.all_regions = self.region_table(self.regions, False)
        self.tabs.bind("<<NotebookTabChanged>>", lambda _event: self.refresh())
        self.tabs.select(self.regions)

    def region_table(self, page, player):
        if not player:
            search_row = ttk.Frame(page)
            search_row.pack(fill="x", pady=(2, 0))
            entry = ttk.Entry(search_row, textvariable=self.region_query, width=25)
            entry.pack(side="left", padx=(0, 4))
            entry.bind("<Return>", lambda _event: self.reset_regions())
            ttk.Button(search_row, text="Search", command=self.reset_regions).pack(side="left")
        actions = ttk.Frame(page)
        actions.pack(fill="x", pady=4)
        if not player:
            ttk.Button(actions, text="New Region…", command=self.new_region).pack(side="left", padx=(5, 0))
            ttk.Button(actions, text="World Flags…", command=self.open_world_flags).pack(side="left", padx=(5, 0))
        table = grid_table(page, (("Region", 166), ("Owners", 180), ("Members", 180),
                                  ("Priority", 65), ("Height", 100), ("Membership", 210)), "extended")
        ttk.Button(actions, text="Edit…", command=lambda: self.edit_selected(table)).pack(side="left", padx=4)
        ttk.Button(actions, text="Flags…", command=lambda: self.edit_selected(table, True)).pack(side="left")
        ttk.Button(actions, text="Show on Map", command=lambda: self.show_on_map(table)).pack(side="left", padx=4)
        ttk.Button(actions, text="‹", width=3, command=lambda: self.page_regions(-1, player)).pack(side="right")
        ttk.Button(actions, text="›", width=3, command=lambda: self.page_regions(1, player)).pack(side="right")
        table.bind("<Double-1>", lambda _event: self.edit_selected(table))
        return table

    def update_roster(self, roster) -> None:
        if self.roster == roster:
            return
        old_worlds = self.worlds
        self.roster = roster
        self.worlds = {row.name: row.uuid for row in roster.worlds}
        if old_worlds != self.worlds:
            self.world_box.configure(values=tuple(self.worlds))
            if self.world.get() not in self.worlds:
                self.world.set(next(iter(self.worlds), ""))
                if self.winfo_ismapped():
                    self.reset_regions()
        if self.winfo_ismapped() and self.player_mode.get() == "Online" and self.tabs.select() == str(self.players):
            self.show_players(self.online_players())

    def refresh(self) -> None:
        if not self.winfo_ismapped():
            return
        if self.tabs.select() == str(self.players):
            self.load_players()
            self.load_regions(True)
        else:
            self.load_regions(False)

    def run(self, channel, label, operation, done):
        self.status.set(label)
        previous = self.jobs.get(channel)
        if previous is not None:
            previous.cancel()
        task = self.io.submit(operation)
        self.jobs[channel] = task

        def receive(future):
            if self.jobs.get(channel) is not future:
                return
            self.jobs.pop(channel)
            try:
                done(future.result())
            except (BridgeError, SSHError, KeyError, TypeError, ValueError) as error:
                self.status.set(str(error))

        when_finished(self, task, receive)

    def online_players(self):
        query = self.player_query.get().strip().casefold()
        return tuple(player for player in self.roster.players if query in player.name.casefold())

    def search_players(self):
        self.player_offset = 0
        self.selected_player = None
        self.player_regions.delete(*self.player_regions.get_children())
        self.load_players()

    def page_players(self, step):
        offset = self.player_offset + step * 40
        if self.player_mode.get() == "Offline" and 0 <= offset < self.player_total:
            self.player_offset = offset
            self.load_players()

    def load_players(self):
        if not self.roster:
            return
        if self.player_mode.get() == "Online":
            if task := self.jobs.pop("players", None):
                task.cancel()
            self.show_players(self.online_players())
        else:
            offset, query = self.player_offset, self.player_query.get().strip()

            def done(page):
                self.player_total = page.total
                online = {player.uuid for player in self.roster.players}
                self.show_players(tuple(player for player in page.players if player.uuid not in online))
                self.status.set(f"Player directory {min(offset + 1, page.total)}–{min(offset + 40, page.total)} / {page.total}")

            self.run("players", "Reading player directory…", partial(fetch_offline, self.connection, offset, query), done)

    def show_players(self, rows):
        previous = self.player_table.selection()
        current = {player.uuid: player for player in rows}
        if tuple(current) == self.player_table.get_children():
            for player in rows:
                self.player_table.item(player.uuid, values=(player.name, player.uuid))
            return
        self.player_table.delete(*self.player_table.get_children())
        for player in rows:
            self.player_table.insert("", "end", iid=player.uuid, values=(player.name, player.uuid))
        if previous and previous[0] in current:
            self.player_table.selection_set(previous[0])

    def select_player(self, _event):
        selection = self.player_table.selection()
        player = selection[0] if selection else None
        if player != self.selected_player:
            self.selected_player = player
            self.offset = 0
            self.load_regions(True)

    def reset_regions(self):
        self.offset = 0
        self.refresh()

    def page_regions(self, step, player):
        offset = self.offset + step * 60
        if 0 <= offset < self.region_totals[player]:
            self.offset = offset
            self.load_regions(player)

    def load_regions(self, player):
        world = self.worlds.get(self.world.get())
        table = self.player_regions if player else self.all_regions
        channel = "player-regions" if player else "regions"
        if player and not self.selected_player:
            if task := self.jobs.pop(channel, None):
                task.cancel()
            table.delete(*table.get_children())
            return
        if not world:
            return
        offset = self.offset
        args = {"search": "" if player else self.region_query.get().strip(), "offset": offset}
        if player:
            args["player"] = self.selected_player

        def done(reply):
            selected = table.selection()
            table.delete(*table.get_children())
            for row in reply["regions"]:
                height = f"{row['minY']} to {row['maxY']}" if "minY" in row else "Global"
                table.insert("", "end", iid=row["id"], values=(row["id"], names(row, "owners"), names(row, "members"),
                             row["priority"], height, row.get("relation", "")))
            table.selection_set(tuple(item for item in selected if table.exists(item)))
            self.region_totals[player] = reply["total"]
            self.status.set(f"Regions {min(offset + 1, reply['total'])}–{min(offset + 60, reply['total'])} / {reply['total']}")

        self.run(channel, "Reading regions…", partial(worldguard, self.connection, world, "wg-list", **args), done)

    def new_region(self):
        self.open(self.worlds.get(self.world.get()), ())

    def open_world_flags(self):
        self.open(self.worlds.get(self.world.get()), ("__global__",), flags=True)

    def edit_selected(self, table, flags=False):
        regions = table.selection()
        if regions:
            self.open(self.worlds.get(self.world.get()), regions if flags else regions[:1], flags=flags)

    def open(self, world, regions, *, flags=False):
        if world is None:
            return
        if self.editor and self.editor.window.winfo_exists():
            self.editor.window.destroy()
        self.editor = RegionEditor(self, self.io, self.connection, world, regions, self.navigate,
                                   self.notify_mutation, flags=flags)

    def notify_mutation(self):
        self.refresh()
        self.refresh_map()

    def show_on_map(self, table):
        selected = table.selection()
        world = self.worlds.get(self.world.get())
        if not selected or not world:
            return

        def done(reply):
            points = reply["region"].get("points")
            if points:
                self.navigate(world, points=points)
            else:
                self.status.set("This region applies to the entire world.")

        self.run("preview", "Locating region…", partial(worldguard, self.connection, world, "wg-detail",
                                                        id=selected[0], flags=False), done)

    def close(self):
        if self.editor and self.editor.window.winfo_exists():
            self.editor.window.destroy()


class RegionEditor(ServerPopup):
    def __init__(self, parent, io, connection, world, regions, navigate, updated, *, flags=False):
        super().__init__(parent, "WorldGuard Region" if len(regions) <= 1 else "WorldGuard Flags", io, connection)
        self.world, self.regions, self.navigate, self.updated = world, regions, navigate, updated
        self.flag_rows = {}
        self.detail = {}
        self.controls_list = []
        self.name = tk.StringVar(self.window, regions[0] if regions else "")
        self.priority = tk.StringVar(self.window, "0")
        self.parent_name = tk.StringVar(self.window)
        self.points = tk.StringVar(self.window)
        self.low = tk.StringVar(self.window, "0")
        self.high = tk.StringVar(self.window, "255")
        self.subject = tk.StringVar(self.window)
        self.subject_type = tk.StringVar(self.window, "Player name")
        self.subject_role = tk.StringVar(self.window, "Member")
        self.flag_query = tk.StringVar(self.window)
        self.flag_value = tk.StringVar(self.window)
        self.group = tk.StringVar(self.window, "Keep current")
        self.footer()
        self.tabs = ttk.Notebook(self.panel)
        self.tabs.pack(fill="both", expand=True)
        if len(regions) <= 1:
            boundary = ttk.Frame(self.tabs, padding=6)
            self.tabs.add(boundary, text="Region")
            self.build_region(boundary)
        if regions and len(regions) == 1:
            membership = ttk.Frame(self.tabs, padding=6)
            self.tabs.add(membership, text="Owners & Members")
            self.build_membership(membership)
        if regions:
            self.flag_tab = ttk.Frame(self.tabs, padding=6)
            self.tabs.add(self.flag_tab, text="Flags")
            self.build_flags(self.flag_tab)
            if flags:
                self.tabs.select(self.flag_tab)
            self.reload()
        self.controls()

    def add_button(self, parent, title, command, **pack):
        button = ttk.Button(parent, text=title, command=command)
        button.pack(**pack)
        self.controls_list.append(button)
        return button

    def build_region(self, page):
        for label, value in (("Region ID", self.name), ("Priority", self.priority), ("Parent", self.parent_name),
                             ("Points (X Z; X Z; …)", self.points), ("Min Y", self.low), ("Max Y", self.high)):
            toolbar = ttk.Frame(page)
            toolbar.pack(fill="x", pady=2)
            ttk.Label(toolbar, text=label, width=22).pack(side="left")
            editable = label != "Region ID" or not self.regions
            ttk.Entry(toolbar, textvariable=value, state="normal" if editable else "readonly").pack(side="left", fill="x", expand=True)
        row = ttk.Frame(page)
        row.pack(fill="x", pady=(7, 0))
        self.add_button(row, "Draw Rectangle", lambda: self.pick(False), side="left")
        self.add_button(row, "Draw Polygon", lambda: self.pick(True), side="left", padx=4)
        self.add_button(row, "Save Bounds" if self.regions else "Create Region", self.save_bounds, side="left")
        if self.regions:
            self.add_button(row, "Save Options", self.save_options, side="left", padx=4)
            self.add_button(row, "Delete…", self.delete, side="right")
        else:
            ttk.Label(page, text="Save the new region first to edit its priority and parent.").pack(anchor="w", pady=4)

    def build_membership(self, page):
        self.members = grid_table(page, (("Role", 75), ("Type", 80), ("Name", 180), ("Identifier", 260)), height=8)
        row = ttk.Frame(page)
        row.pack(fill="x", pady=(5, 0))
        ttk.Combobox(row, textvariable=self.subject_role, values=("Member", "Owner"),
                     width=9, state="readonly").pack(side="left")
        ttk.Combobox(row, textvariable=self.subject_type, values=("Player name", "UUID", "Group"),
                     width=13, state="readonly").pack(side="left", padx=4)
        ttk.Entry(row, textvariable=self.subject).pack(side="left", fill="x", expand=True)
        self.add_button(row, "Add", self.add_subject, side="left", padx=4)
        self.add_button(row, "Remove Selected", self.remove_subject, side="left")

    def build_flags(self, page):
        search = ttk.Entry(page, textvariable=self.flag_query)
        search.pack(fill="x", pady=(0, 4))
        ttk.Label(page, text="Filter flags · Unset flags inherit or use the plugin default.").pack(anchor="w")
        self.flag_table = grid_table(page, (("Flag", 170), ("Explicit", 130), ("Group", 90),
                                           ("Inherited", 145), ("Default", 100)), height=9)
        self.flag_table.bind("<<TreeviewSelect>>", self.select_flag)
        self.flag_query.trace_add("write", lambda *_: self.render_flags())
        bar = ttk.Frame(page)
        bar.pack(fill="x", pady=(6, 0))
        self.value_box = ttk.Combobox(bar, textvariable=self.flag_value, width=24)
        self.value_box.pack(side="left", fill="x", expand=True)
        self.group_box = ttk.Combobox(bar, textvariable=self.group, state="readonly", width=13,
                                     values=("Keep current", "Default", "All", "Members", "Owners",
                                             "Nonmembers", "Nonowners", "None"))
        self.group_box.pack(side="left", padx=4)
        self.add_button(bar, "Apply Flag", lambda: self.apply_flag(False), side="left")
        self.add_button(bar, "Unset Flag", lambda: self.apply_flag(True), side="left", padx=(4, 0))
        if len(self.regions) > 1:
            ttk.Label(page, text=f"The selected flag will change in {len(self.regions)} regions. Values shown are from the first.").pack(anchor="w")

    def controls(self):
        for button in self.controls_list:
            button.configure(state="disabled" if self.busy else "normal")

    def call(self, action, label="Saving region…", receive=None, **params):
        self.run(label, receive or self.after_save, partial(self.request_worldguard, action, **params))

    def request_worldguard(self, action, connection, **params):
        return worldguard(connection, self.world, action, **params)

    def reload(self):
        self.call("wg-detail", "Reading region…", self.show, id=self.regions[0], flags=True)

    def show(self, data):
        self.detail = data["region"]
        if not self.window.winfo_exists():
            return
        row = self.detail
        self.priority.set(str(row["priority"]))
        self.parent_name.set(row.get("parent", ""))
        self.points.set(point_text(row.get("selection", ())))
        self.low.set(str(row.get("minY", 0)))
        self.high.set(str(row.get("maxY", 255)))
        if hasattr(self, "members"):
            self.members.delete(*self.members.get_children())
            for role, key in (("Owner", "owners"), ("Member", "members")):
                for contact in row[key]:
                    self.members.insert("", "end", values=(role, contact["kind"], contact["label"], contact["key"]))
        if "flags" in data and hasattr(self, "flag_table"):
            self.flag_rows = {flag["name"]: flag for flag in data["flags"]}
            self.render_flags()
        self.status.set(f"{row['id']} · {row['ownerCount']} owners · {row['memberCount']} members")

    def render_flags(self):
        selected = self.flag_table.selection()
        self.flag_table.delete(*self.flag_table.get_children())
        for name, row in self.flag_rows.items():
            if self.flag_query.get().casefold() in name.casefold():
                inherited = row.get("inherited", "")
                if "parent" in row:
                    inherited += " · " + row["parent"]
                self.flag_table.insert("", "end", iid=name, values=(name, row.get("value", "—"),
                                       row.get("group", ""), inherited, row.get("default", "")))
        if selected and self.flag_table.exists(selected[0]):
            self.flag_table.selection_set(selected[0])

    def select_flag(self, _event):
        selected = self.flag_table.selection()
        if not selected:
            return
        row = self.flag_rows[selected[0]]
        self.flag_value.set(row.get("value", ""))
        self.value_box.configure(values=row.get("choices", ()), state="readonly" if "choices" in row else "normal")
        self.group_box.configure(state="readonly" if row.get("groupSupported") else "disabled")
        self.group.set("Keep current")

    def apply_flag(self, unset):
        selected = self.flag_table.selection()
        if not selected:
            return
        params = {"ids": self.regions, "flag": selected[0], "unset": unset, "value": self.flag_value.get()}
        group = self.group.get()
        if self.flag_rows[selected[0]].get("groupSupported") and group != "Keep current":
            params["group"] = "" if group == "Default" else group.lower()
        self.call("wg-flags", **params)

    def after_save(self, _data):
        self.updated()
        if self.regions:
            self.reload()
        else:
            self.window.destroy()

    def pick(self, polygon):
        self.window.withdraw()

        def receive(points):
            if not self.window.winfo_exists():
                return
            self.window.deiconify()
            self.window.lift()
            if points:
                self.points.set(point_text(points))

        self.navigate(self.world, selection="polygon" if polygon else "rectangle", callback=receive)

    def save_bounds(self):
        try:
            points = selection_points(self.points.get())
            low, high = int(self.low.get()), int(self.high.get())
        except ValueError as error:
            self.status.set(str(error))
            return
        self.call("wg-redefine" if self.regions else "wg-define", id=self.name.get().strip(),
                  points=points, minY=low, maxY=high)

    def save_options(self):
        try:
            priority = int(self.priority.get())
        except ValueError:
            self.status.set("Priority must be an integer.")
            return
        self.call("wg-options", id=self.regions[0], priority=priority, parent=self.parent_name.get().strip())

    def add_subject(self):
        kind = {"Player name": "name", "UUID": "uuid", "Group": "group"}[self.subject_type.get()]
        self.call("wg-member", id=self.regions[0], owner=self.subject_role.get() == "Owner",
                  add=True, kind=kind, key=self.subject.get().strip())

    def remove_subject(self):
        selected = self.members.selection()
        if selected:
            role, kind, _label, key = self.members.item(selected[0], "values")
            self.call("wg-member", id=self.regions[0], owner=(role == "Owner"), add=False, kind=kind, key=key)

    def delete(self):
        if messagebox.askyesno("Delete Region", f"Delete {self.regions[0]} and detach its child regions?",
                               parent=self.window):
            self.call("wg-delete", receive=self.deleted, id=self.regions[0])

    def deleted(self, _reply):
        self.updated()
        self.window.destroy()
