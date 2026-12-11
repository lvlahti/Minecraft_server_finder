"""Operator actions and selection tools attached to the world map."""

from math import floor, isfinite
import sqlite3
from time import monotonic
import tkinter as tk
from tkinter import colorchooser, messagebox, simpledialog, ttk
from uuid import uuid4

from .minecraft_window import when_finished
from .operator_bridge import BridgeError, fetch_roster, request_json
from .operator_ssh import SSHError
from .operator_tools import essentials_locations
from .player_status import HISTORY_LABELS, fetch_status, ui_time

OPERATIONS = {"teleport": "Teleport Players Here", "warp": "Create Warp Here", "jail": "Create Jail Here"}
LAYERS = {"player": "Players", "spawn": "Spawn", "warp": "Warps", "jail": "Jails", "pin": "Saved markers", "event": "Events"}
EVENT_LIMIT = 29_999_984


def area_corners(start, end):
    left, right = sorted((start[0], end[0]))
    top, bottom = sorted((start[1], end[1]))
    return ((left, top), (right, top), (right, bottom), (left, bottom)), right-left+1, bottom-top+1


class MapTools:
    def __init__(self, panel):
        self.panel = panel
        self.pins = []
        self.events = []
        self.follow = None
        self.follow_name = None
        self.event_job = None
        self.event_time = 0
        self.event_key = None
        self.event_types = None
        self.has_essentials = False
        self.can_teleport = False
        self.selecting = tk.BooleanVar(panel)
        self.layers = {key: tk.BooleanVar(panel, key != "event") for key in LAYERS}
        self.event_filter = tk.StringVar(panel, "All events")
        self.info = tk.StringVar(panel)
        self.start = self.end = self.preview = None
        self.destination_dialog = None

    def build(self, bar):
        ttk.Button(bar, text="Find…", command=self.find).pack(side="left", padx=(4, 0))
        ttk.Button(bar, text="Layers…", command=self.layers_dialog).pack(side="left", padx=(4, 0))
        ttk.Checkbutton(bar, text="Select Area", variable=self.selecting, command=self.clear_area).pack(side="left", padx=4)
        ttk.Button(bar, text="Copy Area", command=self.copy_area).pack(side="left")

    def reset(self, keep_follow=False):
        if not keep_follow:
            self.follow = self.follow_name = None
        self.pins = []
        self.events = []
        self.event_key = None
        self.start = self.end = self.preview = None
        self.info.set("")
        if self.destination_dialog and self.destination_dialog.winfo_exists():
            self.destination_dialog.destroy()
        self.destination_dialog = None

    def all_points(self):
        panel = self.panel
        return [*panel.markers, *self.pins, *self.events, *([panel.event] if panel.event else [])]

    def visible_points(self):
        rows = [row for row in self.all_points() if self.layers[row["type"]].get() or row is self.panel.event]
        if self.preview:
            rows.append(self.preview)
        return rows

    def block_at(self, event):
        x, z = self.panel.to_world(event.x, event.y)
        return floor(x), floor(z)

    def menu(self, event):
        panel = self.panel
        if not panel.world_id:
            return
        marker = next((panel.canvas_markers[tag] for tag in panel.canvas.gettags("current")
                       if tag in panel.canvas_markers), None)
        x, z = self.block_at(event)
        point = marker if marker else {"x": x + .5, "z": z + .5, "world": panel.world_id}
        menu = tk.Menu(panel, tearoff=False)
        if self.can_teleport:
            menu.add_command(label="Teleport Players Here…", command=lambda: self.destination(point, "teleport"))
        if self.has_essentials:
            menu.add_command(label="Create Warp Here…", command=lambda: self.destination(point, "warp"))
            menu.add_command(label="Create Jail Here…", command=lambda: self.destination(point, "jail"))
        menu.add_separator()
        menu.add_command(label="Copy Coordinates", command=lambda: self.copy_point(point))
        menu.add_command(label="Center on Map", command=lambda: self.center(point))
        menu.add_command(label="Add Marker…", command=lambda: self.edit_pin(point))
        menu.add_command(label="Select Area", command=self.begin_area)
        if marker:
            menu.add_separator()
            if marker["type"] == "player" and marker.get("uuid"):
                menu.add_command(label="Follow Player", command=lambda: self.follow_player(marker))
            if marker["type"] == "pin":
                menu.add_command(label="Edit Marker…", command=lambda: self.edit_pin(marker, editing=True))
                menu.add_command(label="Delete Marker", command=lambda: self.change_pins(remove=marker["id"]))
            if marker["type"] in ("warp", "jail") and self.has_essentials:
                menu.add_command(label=f"Delete {marker['type'].title()}…", command=lambda: self.delete_location(marker))
            if marker["type"] == "event":
                menu.add_command(label="Event Details…", command=lambda: self.event_detail(marker))
        if self.follow:
            menu.add_command(label="Stop Following", command=self.stop_follow)
        self.panel.regions.add_menu(menu, event)
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()
        return "break"

    def copy_point(self, point):
        coordinates = f"X {point['x']:g}, Z {point['z']:g}" if point.get("y") is None else (
            f"X {point['x']:g}, Y {point['y']:g}, Z {point['z']:g}")
        self.copy(f"{self.panel.world_name.get()} · {coordinates}")

    def copy(self, text):
        self.panel.clipboard_clear()
        self.panel.clipboard_append(text)
        self.info.set(f"Copied · {text}")

    def center(self, point):
        self.panel.center = point["x"], point["z"]
        self.panel.draw()
        self.panel.schedule(0)

    def begin_area(self):
        self.selecting.set(True)
        self.clear_area()

    def clear_area(self):
        self.start = self.end = None
        self.info.set("Drag between opposite corners to select an area." if self.selecting.get() else "")
        self.panel.draw_area()

    def selection_start(self, event):
        self.start = self.end = self.block_at(event)
        self.selection_update(event)

    def selection_update(self, event):
        if self.start is None:
            return
        self.end = self.block_at(event)
        self.info.set(self.area_text())
        self.panel.draw_area()

    def area_text(self):
        corners, width, length = area_corners(self.start, self.end)
        joined = "  |  ".join(f"X {x}, Z {z}" for x, z in corners)
        return f"{self.panel.world_name.get()} · {width} × {length} blocks · {joined}"

    def copy_area(self):
        if self.start is not None and self.end is not None:
            self.copy(self.area_text())

    def follow_player(self, marker):
        self.follow, self.follow_name = marker["uuid"], marker["name"]
        self.info.set(f"Following {self.follow_name}. Drag the map to stop.")
        self.center(marker)
        self.panel.marker_at = 0

    def stop_follow(self):
        if self.follow:
            self.follow = self.follow_name = None
            self.info.set("Stopped following player.")

    def update_follow(self, point):
        if not self.follow:
            return False
        if not point or point.get("uuid") != self.follow:
            if point is None:
                self.stop_follow()
                self.info.set("The followed player is offline.")
            return False
        panel = self.panel
        if point.get("world") != panel.world_id:
            for name, world in panel.worlds.items():
                if world["world"] == point.get("world"):
                    panel.world_name.set(name)
                    panel.select_world(keep_follow=True)
                    self.info.set(f"Following {self.follow_name}. Drag the map to stop.")
                    break
            else:
                panel.worlds_dirty = True
                return False
        center = point["x"], point["z"]
        moved = panel.center != center
        panel.center = center
        return moved

    def change_pins(self, change=None, remove=None):
        panel = self.panel
        namespace = panel.namespace()
        token = panel.generation
        job = panel.io.submit(panel.store.markers, namespace, change, remove)

        def done(task):
            if token != panel.generation:
                return
            try:
                self.pins = task.result()
                panel.draw()
            except (OSError, sqlite3.Error) as error:
                self.info.set(f"Could not update local markers. {error}")

        when_finished(panel, job, done)

    def edit_pin(self, point, editing=False):
        name = simpledialog.askstring("Map Marker", "Marker name", parent=self.panel,
                                      initialvalue=point["name"] if editing else "")
        if name is None or not name.strip():
            return
        color = colorchooser.askcolor(initialcolor=point.get("color", "#ffce70"), title="Marker color", parent=self.panel)[1]
        if color:
            self.change_pins({"id": point["id"] if editing else str(uuid4()), "name": name.strip()[:80], "color": color,
                              "x": point["x"], "z": point["z"], "y": point.get("y")})

    def delete_location(self, marker):
        kind, name = marker["type"], marker["name"]
        if not messagebox.askyesno(f"Delete {kind.title()}", f"Delete {kind} {name} from the server?",
                                   default="no", parent=self.panel):
            return
        panel = self.panel
        token = panel.generation
        job = panel.io.submit(essentials_locations, panel.connected,
                              {"action": f"{kind}-delete", "name": name})

        def done(task):
            if token != panel.generation:
                return
            try:
                task.result()
                self.info.set(f"Deleted {kind} {name}.")
                panel.marker_at = 0
                panel.schedule(0)
            except (BridgeError, SSHError) as error:
                self.info.set(str(error))

        when_finished(panel, job, done)

    def find(self):
        if not self.panel.world_id:
            return
        dialog = tk.Toplevel(self.panel)
        dialog.title(f"Find on Map — {self.panel.world_name.get()}")
        dialog.transient(self.panel.winfo_toplevel())
        body = ttk.Frame(dialog, padding=8)
        body.pack(fill="both", expand=True)
        query = ttk.Entry(body)
        query.pack(fill="x")
        ttk.Label(body, text="Search names or enter X Z coordinates.").pack(anchor="w")
        choices = tk.Listbox(body, width=48, height=12, exportselection=False)
        choices.pack(fill="both", expand=True, pady=5)
        rows = []

        def update(_event=None):
            term = query.get().strip().casefold()
            rows[:] = [row for row in self.all_points() if term in row["name"].casefold()]
            choices.delete(0, "end")
            for row in rows:
                choices.insert("end", f"{row['name']} · {row['type'].title()}")

        def go(_event=None):
            selected = choices.curselection()
            try:
                x, z = map(float, query.get().replace(",", " ").split())
                if not all(isfinite(value) and abs(value) <= EVENT_LIMIT for value in (x, z)):
                    raise ValueError
                point = {"x": x, "z": z}
            except ValueError:
                if not selected:
                    return
                point = rows[selected[0]]
            self.stop_follow()
            self.center(point)
            dialog.destroy()

        ttk.Button(body, text="Go to Point", command=go).pack(side="right")
        query.bind("<KeyRelease>", update)
        query.bind("<Return>", go)
        choices.bind("<Double-1>", go)
        update()
        query.focus_set()

    def layers_dialog(self):
        dialog = tk.Toplevel(self.panel)
        dialog.title("Map Layers")
        dialog.transient(self.panel.winfo_toplevel())
        body = ttk.Frame(dialog, padding=8)
        body.pack(fill="both", expand=True)

        def change():
            self.panel.draw()
            self.event_time = 0
            self.poll_events()

        for key, label in LAYERS.items():
            ttk.Checkbutton(body, text=("PlayerStatus events (last 24 hours)" if key == "event" else label),
                            variable=self.layers[key], command=change).pack(anchor="w")
        box = ttk.Combobox(body, textvariable=self.event_filter, state="readonly", width=28,
                           values=self.event_choices())
        box.pack(fill="x", pady=5)
        box.bind("<<ComboboxSelected>>", lambda _event: change())
        self.layer_box = box
        ttk.Button(body, text="Close", command=dialog.destroy).pack(side="right")

    def event_choices(self):
        return ("All events", *self.event_types) if self.event_types is not None else ("All events",)

    def poll_events(self):
        panel = self.panel
        if not self.layers["event"].get() or not panel.world_id or self.event_job:
            return
        left, top = panel.to_world(0, 0)
        right, bottom = panel.to_world(panel.canvas.winfo_width(), panel.canvas.winfo_height())
        bounds = tuple(max(-EVENT_LIMIT, min(EVENT_LIMIT, floor(value))) for value in (left, right, top, bottom))
        key = (panel.world_id, self.event_filter.get(), *bounds)
        if key == self.event_key and monotonic() - self.event_time < 10:
            return
        if monotonic() - self.event_time < .8:
            return
        self.event_time = monotonic()
        self.event_key = key
        token = panel.generation
        known_types = self.event_types
        world, filter_name, *_ = key

        def read():
            types = known_types
            if types is None:
                caps = fetch_status(panel_connection, {"action": "capabilities"})
                if not caps.get("mapAudit") or not caps.get("auditAllowed"):
                    raise BridgeError("Event layer needs the updated PlayerStatus and Bridge audit access.")
                types = {HISTORY_LABELS.get(metric, metric): metric for metric in caps.get("auditMetrics", ())}
            result = fetch_status(panel_connection, {"action": "audit-map", "world": world,
                **dict(zip(("minX", "maxX", "minZ", "maxZ"), bounds)), "metric": types.get(filter_name, "")})
            return types, result

        panel_connection = panel.connected
        self.event_job = panel.io.submit(read)

        def finish(job):
            self.event_job = None
            if token != panel.generation:
                return
            try:
                self.event_types, result = job.result()
                self.events = [event | {"type": "event", "name": HISTORY_LABELS.get(event["metric"], event["metric"])}
                               for event in result["events"]]
                if getattr(self, "layer_box", None) is not None and self.layer_box.winfo_exists():
                    self.layer_box.configure(values=self.event_choices())
                if result.get("more"):
                    self.info.set("Showing the latest 240 events in this view. Zoom in for more detail.")
                panel.draw()
            except (BridgeError, SSHError) as error:
                self.events = []
                self.info.set(str(error))

        when_finished(panel, self.event_job, finish)

    def event_detail(self, marker):
        messagebox.showinfo(marker["name"], f"{marker.get('player', '')}\n{ui_time(marker.get('time'))}\n"
                            f"X {marker['x']}, Y {marker.get('y', '—')}, Z {marker['z']}\n{marker.get('detail', '')}",
                            parent=self.panel)

    def destination(self, point, kind):
        self.destination_dialog = MapDestination(self, point, kind).window


class MapDestination:
    def __init__(self, tools, point, kind):
        self.tools, self.panel, self.kind = tools, tools.panel, kind
        self.connection = self.panel.connected
        self.base = {key: point[key] for key in ("world", "x", "z")}
        self.window = tk.Toplevel(self.panel)
        self.window.title(OPERATIONS[kind])
        self.window.transient(self.panel.winfo_toplevel())
        self.window.protocol("WM_DELETE_WINDOW", self.close)
        self.window.bind("<Escape>", lambda _event: self.close())
        self.y = tk.StringVar(self.window)
        self.status = tk.StringVar(self.window)
        self.name = tk.StringVar(self.window)
        self.players = ()
        self.busy = False
        body = ttk.Frame(self.window, padding=9)
        body.pack(fill="both", expand=True)
        ttk.Label(body, text=f"{self.panel.world_name.get()} · X {point['x']:g}, Z {point['z']:g}").pack(anchor="w")
        if kind == "teleport":
            ttk.Label(body, text="Online players · Ctrl or Shift to select more than one").pack(anchor="w", pady=(5, 2))
            list_area = ttk.Frame(body)
            list_area.pack(fill="both", expand=True)
            self.list = tk.Listbox(list_area, selectmode="extended", height=10, width=36, exportselection=False)
            scroll = ttk.Scrollbar(list_area, command=self.list.yview)
            self.list.configure(yscrollcommand=scroll.set)
            scroll.pack(side="right", fill="y")
            self.list.pack(side="left", fill="both", expand=True)
            self.list.bind("<<ListboxSelect>>", lambda _event: self.controls())
        else:
            ttk.Label(body, text=f"{kind.title()} name").pack(anchor="w", pady=(5, 2))
            ttk.Entry(body, textvariable=self.name).pack(fill="x")
        row = ttk.Frame(body)
        row.pack(fill="x", pady=(7, 0))
        ttk.Label(row, text="Y override · blank for automatic").pack(side="left", padx=(0, 5))
        field = ttk.Entry(row, width=9, textvariable=self.y)
        field.pack(side="left")
        if point.get("y") is not None:
            ttk.Button(row, text="Use Marker Y", command=lambda: self.y.set(f"{point['y']:g}")).pack(side="left", padx=4)
        self.preview = ttk.Button(row, text="Preview", command=self.load_preview)
        self.preview.pack(side="right")
        ttk.Label(body, textvariable=self.status, wraplength=390).pack(anchor="w", pady=8)
        buttons = ttk.Frame(body)
        buttons.pack(fill="x")
        self.submit_button = ttk.Button(buttons, text="Teleport" if kind == "teleport" else "Create",
                                        command=self.submit)
        self.submit_button.pack(side="left", padx=(0, 5))
        ttk.Button(buttons, text="Close", command=self.close).pack(side="right")
        self.load_preview(initial=True)

    def close(self):
        self.tools.preview = None
        self.window.destroy()
        self.panel.draw()

    def controls(self):
        self.preview.state(["disabled"] if self.busy else ["!disabled"])
        selected = self.kind != "teleport" or self.list.curselection()
        self.submit_button.state(["!disabled"] if not self.busy and selected else ["disabled"])

    def coordinates(self):
        request = self.base.copy()
        value = self.y.get().strip()
        if value:
            number = float(value)
            if not isfinite(number) or abs(number) > EVENT_LIMIT:
                raise ValueError
            request["y"] = number
        return request

    def get_point(self, payload, action="map-point"):
        return request_json(self.connection, "/v1/server-map", 32 * 1024, {"action": action, **payload})

    def run(self, read, render):
        if self.busy or self.connection is not self.panel.connected:
            return
        self.busy = True
        self.status.set("Reading destination…")
        self.controls()
        job = self.panel.io.submit(read)

        def finish(task):
            self.busy = False
            if self.connection is not self.panel.connected:
                self.close()
                return
            try:
                render(task.result())
            except (BridgeError, SSHError) as error:
                self.status.set(str(error))
            if self.window.winfo_exists():
                self.controls()

        when_finished(self.window, job, finish)

    def load_preview(self, initial=False):
        try:
            payload = self.coordinates()
        except ValueError:
            self.status.set("Enter a valid Y coordinate or leave it blank.")
            return

        def read():
            roster = fetch_roster(self.connection).players if initial and self.kind == "teleport" else None
            try:
                point = self.get_point(payload)
            except (BridgeError, SSHError) as error:
                point = error
            return roster, point

        def render(result):
            roster, point = result
            if roster is not None:
                self.players = roster
                for player in roster:
                    self.list.insert("end", player.name)
            if isinstance(point, Exception):
                self.tools.preview = None
                self.panel.draw()
                self.status.set(str(point))
                return
            self.tools.preview = point | {"name": f"Destination · Y {point['y']:g}", "type": "preview"}
            self.panel.draw()
            self.status.set(f"Destination Y {point['y']:g} · {'manual height' if 'y' in payload else 'automatic safe surface'}")

        self.run(read, render)

    def submit(self):
        try:
            payload = self.coordinates()
        except ValueError:
            self.status.set("Enter a valid Y coordinate or leave it blank.")
            return
        if self.kind == "teleport":
            selected = {self.players[index].uuid: self.players[index].name for index in self.list.curselection()}
            if not 1 <= len(selected) <= 40:
                self.status.set("Select between 1 and 40 online players.")
                return

            def render(data):
                results = data["results"]
                moved = sum(row["status"] == "moved" for row in results)
                notes = [f"{selected[row['uuid']]} ({row['status']})" for row in results if row["status"] != "moved"]
                self.status.set(f"Teleported {moved} / {len(selected)} at Y {data['y']:g}."
                                + ("  " + ", ".join(notes) if notes else ""))
                self.list.selection_clear(0, "end")
                self.panel.marker_at = 0
                self.panel.schedule(0)

            self.run(lambda: self.get_point(payload | {"players": list(selected)}, "map-teleport"), render)
        else:
            name = self.name.get().strip()
            if not name or len(name) > 64 or not all(char.isalnum() or char in "_-" for char in name):
                self.status.set("Enter a name using letters, numbers, underscores, or hyphens.")
                return

            def write():
                point = self.get_point(payload)
                essentials_locations(self.connection, {"action": f"{self.kind}-set", "name": name,
                    **{key: point[key] for key in ("world", "x", "y", "z")}})
                return point

            def render(data):
                self.tools.info.set(f"Created {self.kind} {name} at Y {data['y']:g}.")
                self.panel.marker_at = 0
                self.close()
                self.panel.schedule(0)

            self.run(write, render)
