"""WorldGuard overlays and map-based choices for the operator tools."""

from functools import partial
from math import ceil, floor
from time import monotonic
import tkinter as tk
from tkinter import ttk

from .minecraft_window import when_finished
from .operator_bridge import BridgeError
from .operator_regions import names, worldguard
from .operator_ssh import SSHError


class MapRegions:
    def __init__(self, map_panel):
        self.map = map_panel
        self.allowed = False
        self.visible = tk.BooleanVar(map_panel, True)
        self.regions = []
        self.key = None
        self.requested = 0
        self.task = None
        self.editor = None
        self.lookup = {}
        self.pending = None
        self.pick_mode = None
        self.pick_world = None
        self.callback = None
        self.points = []
        self.preview = None
        self.hovered = ()
        self.info = tk.StringVar(map_panel)

    def build(self, bar):
        self.layer = ttk.Checkbutton(bar, text="WorldGuard Regions", variable=self.visible, command=self.toggle)
        self.layer.pack(side="left", padx=7)
        self.layer.state(["disabled"])
        self.finish_button = ttk.Button(bar, text="Use Selection", command=lambda: self.finish(True), state="disabled")
        self.finish_button.pack(side="right")
        self.cancel_button = ttk.Button(bar, text="Cancel Selection", command=lambda: self.finish(False), state="disabled")
        self.cancel_button.pack(side="right", padx=4)

    def setup(self, allowed, editor):
        self.allowed, self.editor = allowed, editor
        self.layer.configure(state="normal" if allowed else "disabled")
        if not allowed:
            self.invalidate(clear=True)
        elif self.map.winfo_ismapped():
            self.map.schedule(0)

    def toggle(self):
        self.invalidate(clear=True)
        self.map.draw()
        self.map.schedule(0)

    def invalidate(self, *, clear=False):
        self.key = None
        self.requested = 0
        if clear:
            self.regions = []
            self.hovered = ()
            self.info.set("")

    def navigate(self, world, *, points=None, selection=None, callback=None, preview=None):
        self.pending = (world, points, selection, callback, preview)
        self.arrive()

    def arrive(self, checked=False):
        if self.pending is None:
            return
        world, points, selection, callback, preview = self.pending
        match = next((name for name, data in self.map.worlds.items() if data["world"] == world), None)
        if match is None:
            if checked:
                self.pending = None
                self.info.set("That world is not loaded.")
                if callback:
                    callback(None)
            else:
                self.map.refresh()
            return
        self.pending = None
        if self.map.world_id != world:
            self.map.world_name.set(match)
            self.map.select_world()
        if points:
            xs, zs = [point["x"] for point in points], [point["z"] for point in points]
            self.map.center = ((min(xs) + max(xs)) / 2, (min(zs) + max(zs)) / 2)
            size = max(max(xs) - min(xs), max(zs) - min(zs), 1)
            pixels = max(240, min(self.map.canvas.winfo_width(), self.map.canvas.winfo_height()))
            self.map.scale = min(8, max(1 / 32, (pixels - 104) / size))
        if selection:
            self.finish(False)
            if self.map.tools.selecting.get():
                self.map.tools.selecting.set(False)
                self.map.tools.clear_area()
            self.pick_mode, self.pick_world, self.callback = selection, world, callback
            self.points = []
            self.finish_button.configure(state="disabled")
            self.cancel_button.configure(state="normal")
            instruction = {"polygon": "Click each vertex, then Use Selection.",
                           "rectangle": "Drag between opposite corners, then Use Selection.",
                           "point": "Click a destination, then Use Selection."}[selection]
            self.info.set(instruction + " Hold Space to pan.")
        self.preview = preview
        self.map.canvas.focus_set()
        self.map.draw()
        self.map.schedule(0)

    def reset_world(self):
        if self.callback is not None and self.pick_world != self.map.world_id:
            self.finish(False)
        self.preview = None
        self.invalidate(clear=True)

    def finish(self, accepted):
        if self.callback is None:
            return
        points = self.points if accepted else None
        callback, self.callback = self.callback, None
        self.pick_mode = self.pick_world = None
        self.points = []
        self.finish_button.configure(state="disabled")
        self.cancel_button.configure(state="disabled")
        self.info.set("")
        self.map.draw()
        callback(points)

    def start(self, event):
        x, z = self.map.to_world(event.x, event.y)
        point = {"x": floor(x), "z": floor(z)}
        if self.pick_mode == "polygon":
            if len(self.points) < 64 and point not in self.points:
                self.points.append(point)
        elif self.pick_mode == "rectangle":
            self.points = [point, point]
        else:
            self.points = [point]
        required = {"polygon": 3, "rectangle": 2, "point": 1}[self.pick_mode]
        self.finish_button.configure(state="normal" if len(self.points) >= required else "disabled")
        self.map.draw()

    def move(self, event):
        if self.pick_mode == "rectangle" and len(self.points) == 2:
            x, z = self.map.to_world(event.x, event.y)
            self.points[1] = {"x": floor(x), "z": floor(z)}
            self.draw_selection()

    def draw_selection(self):
        self.map.canvas.delete("world-selection")
        points = self.points
        if self.preview and not points:
            points = self.preview.get("points", [])
        if len(points) < 2:
            if points:
                x, y = self.map.to_canvas(points[0]["x"], points[0]["z"])
                self.map.canvas.create_oval(x - 3, y - 3, x + 3, y + 3, fill="#ffcf76",
                                            tags=("map-content", "world-selection"))
            return
        coords = [self.map.to_canvas(point["x"], point["z"]) for point in points]
        if len(coords) == 2:
            self.map.canvas.create_rectangle(*coords[0], *coords[1], outline="#ffcf76", dash=(5, 3), width=2,
                                             tags=("map-content", "world-selection"))
        else:
            self.map.canvas.create_polygon(*coords, fill="", outline="#ffcf76", dash=(5, 3), width=2,
                                           tags=("map-content", "world-selection"))

    def poll(self):
        map_panel = self.map
        if not self.allowed or not self.visible.get() or self.task is not None or not map_panel.world_id:
            return
        canvas = map_panel.canvas
        left, top = map_panel.to_world(0, 0)
        right, bottom = map_panel.to_world(canvas.winfo_width(), canvas.winfo_height())
        border = 29_999_984
        step = max(16, ceil(64 / map_panel.scale))
        lower = lambda value: max(-border, min(border, floor(value / step) * step))
        upper = lambda value: max(-border, min(border, ceil(value / step) * step))
        bounds = (lower(left), upper(right), lower(top), upper(bottom))
        key = (map_panel.connected, map_panel.world_id, bounds)
        if key == self.key and monotonic() - self.requested < 12:
            return
        self.key, self.requested = key, monotonic()
        self.task = map_panel.io.submit(worldguard, map_panel.connected, map_panel.world_id, "wg-map",
                                        **dict(zip(("minX", "maxX", "minZ", "maxZ"), bounds, strict=True)))

        def done(task):
            self.task = None
            if self.key != key or not self.visible.get() or map_panel.connected is not key[0]:
                return
            try:
                data = task.result()
                self.regions = data["regions"]
            except (BridgeError, SSHError, KeyError, ValueError) as error:
                self.info.set(str(error))
                return
            if data.get("more"):
                self.info.set("Zoom in to see the rest of the regions in this view.")
            if not (map_panel.drag and map_panel.drag[2]):
                map_panel.draw()

        when_finished(map_panel, self.task, done)

    def draw(self):
        self.lookup.clear()
        canvas = self.map.canvas
        if self.visible.get():
            for index, row in enumerate(reversed(self.regions)):
                points = row.get("points", ())
                if len(points) < 3:
                    continue
                coords = [self.map.to_canvas(point["x"], point["z"]) for point in points]
                xs, ys = zip(*coords, strict=True)
                if max(xs) < 0 or min(xs) > canvas.winfo_width() or max(ys) < 0 or min(ys) > canvas.winfo_height():
                    continue
                tag = f"world-region-{index}"
                self.lookup[tag] = row
                canvas.create_polygon(*coords, fill="#82dbed", stipple="gray25", outline="#8bdeef", width=1,
                                      tags=("map-content", "world-region", tag))
                if max(xs) - min(xs) >= 45 and max(ys) - min(ys) >= 14:
                    label = names(row, "owners").split(", ", 1)[0] or row["id"]
                    canvas.create_text((min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2,
                                       text=label, fill="#e1fbff", tags=("map-content", "world-region", tag))
        self.draw_selection()

    def at(self, event):
        rows = []
        for item in reversed(self.map.canvas.find_overlapping(event.x, event.y, event.x, event.y)):
            for tag in self.map.canvas.gettags(item):
                row = self.lookup.get(tag)
                if row and row not in rows:
                    rows.append(row)
        return rows

    def motion(self, event):
        if self.pick_mode:
            return
        rows = self.at(event)
        ids = tuple(row["id"] for row in rows)
        if ids == self.hovered:
            return
        self.hovered = ids
        if rows:
            row = rows[0]
            detail = f"{row['id']} · Owners {names(row, 'owners') or '—'} · Members {names(row, 'members') or '—'}"
            detail += f" · Y {row['minY']} to {row['maxY']} · Priority {row['priority']}"
            if flags := row.get("quickFlags"):
                detail += " · " + ", ".join(f"{flag}: {value}" for flag, value in flags.items())
            if len(rows) > 1:
                detail += f" · {len(rows)} regions here"
            self.info.set(detail)
        else:
            self.info.set("")

    def add_menu(self, menu, event):
        rows = self.at(event)
        if not rows or self.editor is None:
            return
        submenu = tk.Menu(menu, tearoff=False)
        for row in rows:
            submenu.add_command(label=row["id"], command=partial(self.editor, row["world"], row["id"]))
        menu.add_cascade(label="Edit WorldGuard Region", menu=submenu)
