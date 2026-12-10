"""Read-only live world map for the Windows Operator Panel."""

from math import ceil, floor
from time import monotonic
import tkinter as tk
from tkinter import ttk

from PIL import Image, ImageTk

from .minecraft_window import when_finished
from .operator_bridge import BridgeError, request_json
from .operator_ssh import SSHError

COLUMNS, ROWS = 40, 28
WORLD_LIMIT = 29_999_984
UNLOADED = (36, 43, 49)
MARKER_COLORS = {"spawn": "#fff2a8", "warp": "#7bd5ef", "jail": "#f8998f",
                 "player": "#9cf090", "event": "#f6a2e9"}


class OperatorMap(ttk.Frame):
    def __init__(self, parent, io, connection):
        super().__init__(parent, padding=6)
        self.io, self.connection = io, connection
        self.connected = None
        self.job = None
        self.timer = None
        self.generation = 0
        self.worlds = {}
        self.worlds_dirty = True
        self.world_id = None
        self.center = (0.0, 0.0)
        self.step = 4
        self.markers = []
        self.event = None
        self.target = None
        self.terrain = None
        self.terrain_at = 0
        self.marker_at = 0
        self.image = None
        self.image_colors = None
        self.image_cell = None
        self.event_error = None
        self.drag = None
        self.world_name = tk.StringVar(self)
        self.status = tk.StringVar(self, "Connect to a server to open its map.")
        self.pointer = tk.StringVar(self)
        self.zoom = tk.StringVar(self)
        bar = ttk.Frame(self)
        bar.pack(fill="x", pady=(0, 5))
        ttk.Label(bar, text="World").pack(side="left", padx=(0, 4))
        self.world_box = ttk.Combobox(bar, state="readonly", width=24, textvariable=self.world_name)
        self.world_box.pack(side="left", padx=(0, 8))
        self.world_box.bind("<<ComboboxSelected>>", self.select_world)
        ttk.Button(bar, text="−", width=4, command=lambda: self.change_zoom(2)).pack(side="left")
        ttk.Button(bar, text="+", width=4, command=lambda: self.change_zoom(.5)).pack(side="left", padx=(3, 5))
        ttk.Label(bar, textvariable=self.zoom, width=15).pack(side="left")
        ttk.Button(bar, text="Go to Spawn", command=self.go_to_spawn).pack(side="left")
        ttk.Button(bar, text="Refresh", command=self.refresh).pack(side="right")
        self.canvas = tk.Canvas(self, background="#242b31", highlightthickness=0, relief="sunken", borderwidth=2,
                                takefocus=True)
        self.canvas.pack(fill="both", expand=True)
        self.canvas.bind("<Configure>", self.resize)
        self.canvas.bind("<Motion>", self.motion)
        self.canvas.bind("<Leave>", lambda _event: self.pointer.set(""))
        self.canvas.bind("<MouseWheel>", lambda e: self.change_zoom(.5 if e.delta > 0 else 2, e.x, e.y))
        self.canvas.bind("<ButtonPress-1>", self.start_drag)
        self.canvas.bind("<B1-Motion>", self.pan)
        self.canvas.bind("<ButtonRelease-1>", self.end_drag)
        self.canvas.tag_bind("marker", "<Enter>", lambda _event: self.canvas.configure(cursor="hand2"))
        self.canvas.tag_bind("marker", "<Leave>", lambda _event: self.canvas.configure(cursor=""))
        ttk.Label(self, textvariable=self.pointer).pack(anchor="e")
        ttk.Label(self, textvariable=self.status, wraplength=770).pack(anchor="w")
        legend = ttk.Frame(self)
        legend.pack(fill="x", pady=(4, 0))
        for kind, color in MARKER_COLORS.items():
            tk.Label(legend, text=kind.title(), background=color, foreground="#182024", padx=6).pack(side="left", padx=(0, 4))
        ttk.Label(legend, text="Drag to pan · Wheel to zoom · North is up").pack(side="right")
        self.bind("<Map>", lambda _event: self.sync(resume=True))
        self.bind("<Unmap>", lambda _event: self.cancel_timer())
        self.bind("<Destroy>", lambda _event: self.cancel_timer())
        self.draw()

    def cancel_timer(self):
        if self.timer is not None:
            self.after_cancel(self.timer)
            self.timer = None

    def schedule(self, ms):
        self.cancel_timer()
        if self.winfo_ismapped():
            self.timer = self.after(ms, self.tick)

    def sync(self, *, resume=False):
        connection = self.connection()
        changed = connection is not self.connected
        if changed:
            self.connected = connection
            self.generation += 1
            self.worlds.clear()
            self.worlds_dirty = True
            self.world_id = self.terrain = self.event = self.target = None
            self.markers = []
            self.event_error = None
            self.world_box.configure(values=())
            self.world_name.set("")
            self.status.set("Loading worlds…" if connection else "Connect to a server to open its map.")
            self.draw()
        if changed or resume:
            self.schedule(0)

    def focus_event(self, event, label):
        self.sync()
        self.target = {**event, "name": label, "type": "event"}
        if any(world["world"] == event["world"] for world in self.worlds.values()):
            self.locate_event()
        else:
            self.worlds_dirty = True
        self.schedule(0)

    def locate_event(self):
        if not self.target:
            return
        event, self.target = self.target, None
        for name, world in self.worlds.items():
            if world["world"] == event["world"]:
                self.world_name.set(name)
                self.select_world()
                self.event = event
                self.center = (event["x"] + .5, event["z"] + .5)
                self.step = 2
                self.draw()
                return
        self.event_error = f"The event world ({event.get('worldName', event['world'])}) is not loaded on this server."
        self.status.set(self.event_error)

    def select_world(self, _event=None):
        world = self.worlds.get(self.world_name.get())
        if not world:
            return
        self.world_id = world["world"]
        self.center = (world["x"], world["z"])
        self.generation += 1
        self.terrain = self.event = self.event_error = None
        self.markers = []
        self.marker_at = self.terrain_at = 0
        self.draw()
        self.schedule(0)

    def go_to_spawn(self):
        world = self.worlds.get(self.world_name.get())
        if world:
            self.center = (world["x"], world["z"])
            self.draw()
            self.schedule(0)

    def refresh(self):
        self.generation += 1
        self.worlds_dirty = True
        self.marker_at = self.terrain_at = 0
        self.schedule(0)

    def tick(self):
        self.timer = None
        if not self.connected or not self.winfo_ismapped() or self.job is not None:
            return
        if self.drag and self.drag[2]:
            self.schedule(250)
            return
        now = monotonic()
        key = self.terrain_key()
        if self.worlds_dirty:
            requests = [{"action": "map-worlds"}]
        else:
            requests = []
            if now - self.marker_at >= 3:
                requests.append({"action": "map-markers", "world": self.world_id})
            if self.terrain is None or self.terrain[0] != key or now - self.terrain_at >= 12:
                requests.append({"action": "map-terrain", "world": self.world_id, "x": key[0], "z": key[1], "step": key[2]})
        if not requests:
            self.schedule(1000)
            return

        token, connection = self.generation, self.connected
        self.job = self.io.submit(self.fetch, connection, requests)

        def finish(job):
            self.job = None
            if token != self.generation or connection is not self.connection():
                self.schedule(0)
                return
            try:
                for data in job.result():
                    if "worlds" in data:
                        self.worlds = {row["worldName"]: row for row in data["worlds"] if "world" in row}
                        self.world_box.configure(values=tuple(self.worlds))
                        self.worlds_dirty = not self.worlds
                        if self.worlds:
                            current = self.worlds.get(self.world_name.get())
                            if not current or current["world"] != self.world_id:
                                self.world_name.set(next(iter(self.worlds)))
                                self.select_world()
                            self.locate_event()
                            self.schedule(0)
                        else:
                            self.world_name.set("")
                            self.world_id = self.terrain = self.event = None
                            self.markers = []
                            self.draw()
                            self.status.set("No loaded worlds.")
                            self.schedule(3000)
                        return
                    if "markers" in data:
                        self.markers = data["markers"]
                        self.marker_at = monotonic()
                    if "colors" in data and key == self.terrain_key():
                        self.terrain = (key, data["colors"])
                        self.terrain_at = monotonic()
                self.draw()
                loaded = self.terrain and any(color is not None for color in self.terrain[1])
                if self.event_error:
                    self.status.set(self.event_error)
                else:
                    self.status.set("Live · Dark cells have no loaded terrain." if loaded else
                                    "No loaded terrain in this view. Live markers can still appear.")
                self.schedule(1000)
            except (BridgeError, SSHError) as error:
                self.status.set("The map requires Bridge 1.14.0 and server-settings enabled."
                                if isinstance(error, BridgeError) and error.status in (403, 404) else str(error))
                if not isinstance(error, BridgeError) or error.status not in (403, 404):
                    self.schedule(3000)

        when_finished(self, self.job, finish)

    @staticmethod
    def fetch(connection, requests):
        return [request_json(connection, "/v1/server-map", 512 * 1024, payload) for payload in requests]

    def cell_size(self):
        return max(10, ceil(self.canvas.winfo_width() / COLUMNS), ceil(self.canvas.winfo_height() / ROWS))

    def terrain_key(self):
        step = self.step
        x = min(WORLD_LIMIT, max(-WORLD_LIMIT, floor(self.center[0] / step - COLUMNS / 2) * step))
        z = min(WORLD_LIMIT, max(-WORLD_LIMIT, floor(self.center[1] / step - ROWS / 2) * step))
        return x, z, step

    def to_canvas(self, x, z):
        scale = self.cell_size() / self.step
        return ((x - self.center[0]) * scale + self.canvas.winfo_width() / 2,
                (z - self.center[1]) * scale + self.canvas.winfo_height() / 2)

    def to_world(self, x, y):
        scale = self.step / self.cell_size()
        return (self.center[0] + (x - self.canvas.winfo_width() / 2) * scale,
                self.center[1] + (y - self.canvas.winfo_height() / 2) * scale)

    def draw(self):
        canvas = self.canvas
        canvas.delete("all")
        self.zoom.set(f"{self.step} blocks / cell")
        if self.terrain and self.terrain[0][2] == self.step:
            (x, z, _), colors = self.terrain
            if len(colors) == COLUMNS * ROWS:
                cell = self.cell_size()
                if self.image_colors is not colors or self.image_cell != cell:
                    data = [UNLOADED if color is None else (color >> 16, color >> 8 & 255, color & 255) for color in colors]
                    image = Image.new("RGB", (COLUMNS, ROWS))
                    image.putdata(data)
                    self.image = ImageTk.PhotoImage(image.resize((COLUMNS * cell, ROWS * cell), Image.Resampling.NEAREST),
                                                    master=self)
                    self.image_colors, self.image_cell = colors, cell
                canvas.create_image(*self.to_canvas(x, z), anchor="nw", image=self.image)
        visible = [*self.markers, self.event] if self.event else self.markers
        for index, marker in enumerate(visible):
            x, y = self.to_canvas(marker["x"], marker["z"])
            if not (-20 <= x <= canvas.winfo_width() + 20 and -20 <= y <= canvas.winfo_height() + 20):
                continue
            color = MARKER_COLORS[marker["type"]]
            tag = f"point-{index}"
            canvas.create_oval(x - 4, y - 4, x + 4, y + 4, fill=color, outline="#11181d", tags=("marker", tag))
            canvas.create_text(x + 7, y, text=marker["name"], anchor="w", fill=color, tags=("marker", tag))
            canvas.tag_bind(tag, "<ButtonRelease-1>", lambda _event, item=marker: self.inspect_marker(item))

    def inspect_marker(self, marker):
        if self.drag and self.drag[2]:
            return
        self.status.set(f"{marker['name']} · X {marker['x']:.1f}  Y {marker['y']:.1f}  Z {marker['z']:.1f}")

    def change_zoom(self, factor, x=None, y=None):
        step = int(min(128, max(1, self.step * factor)))
        if step == self.step:
            return
        x = self.canvas.winfo_width() / 2 if x is None else x
        y = self.canvas.winfo_height() / 2 if y is None else y
        before = self.to_world(x, y)
        self.step = step
        after = self.to_world(x, y)
        self.shift(before[0] - after[0], before[1] - after[1])
        self.schedule(160)

    def shift(self, x, z):
        self.center = (min(WORLD_LIMIT, max(-WORLD_LIMIT, self.center[0] + x)),
                       min(WORLD_LIMIT, max(-WORLD_LIMIT, self.center[1] + z)))
        self.draw()

    def start_drag(self, event):
        self.drag = (event.x, event.y, False)

    def pan(self, event):
        if self.drag:
            x, y, _ = self.drag
            scale = self.step / self.cell_size()
            self.shift((x - event.x) * scale, (y - event.y) * scale)
            self.drag = (event.x, event.y, True)

    def end_drag(self, _event):
        if self.drag and self.drag[2]:
            self.schedule(160)
        self.drag = None

    def motion(self, event):
        x, z = self.to_world(event.x, event.y)
        self.pointer.set(f"X {floor(x):,}    Z {floor(z):,}")

    def resize(self, _event):
        self.draw()
        self.schedule(160)
