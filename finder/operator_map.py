"""Live world map for the Windows Operator Panel."""

from base64 import b64decode
from binascii import Error as Base64Error
from collections import OrderedDict
from math import ceil, floor, log2
import sqlite3
from time import monotonic, time
from uuid import uuid4, uuid5
import zlib
import tkinter as tk
from tkinter import filedialog, simpledialog, ttk

from PIL import Image, ImageTk

from . import native_core
from .map_controls import MapTools, area_corners
from .map_regions import MapRegions
from .map_store import BACKGROUND, TILE_SIZE, MapStore, Tile, terrain_image, terrain_order
from .minecraft_window import when_finished
from .operator_bridge import BridgeError, request_json
from .operator_ssh import SSHError

MIN_SCALE, MAX_SCALE = 1 / 32, 16
WORLD_LIMIT = 29_999_984
MARKER_COLORS = {"spawn": "#fff2a8", "warp": "#7bd5ef", "jail": "#f8998f",
                 "player": "#9cf090", "event": "#f6a2e9", "pin": "#ffce70", "preview": "#ffffff"}


class OperatorMap(ttk.Frame):
    def __init__(self, parent, io, connection, cache_path):
        super().__init__(parent, padding=6)
        self.io, self.connection = io, connection
        self.connected = None
        self.job = None
        self.viewer = uuid4()
        self.store = MapStore(cache_path)
        self.tiles = OrderedDict()
        self.checked = {}
        self.disk_view = None
        self.initial_view = True
        self.overlay = None
        self.overlay_loaded = False
        self.show_overlay = tk.BooleanVar(self, True)
        self.drag_offset = 0.0, 0.0
        self.timer = None
        self.generation = 0
        self.worlds = {}
        self.worlds_dirty = True
        self.world_id = None
        self.center = (0.0, 0.0)
        self.scale = 2
        self.markers = []
        self.event = None
        self.target = None
        self.marker_at = 0
        self.terrain = {}
        self.texture_cache = OrderedDict()
        self.texture_pixels = 0
        self.paint_job = None
        self.fullscreen = False

        self.event_error = None
        self.drag = None
        self.space_held = False
        self.player_heads = {}
        self.world_name = tk.StringVar(self)
        self.status = tk.StringVar(self, "Connect to a server to open its map.")
        self.pointer = tk.StringVar(self)
        self.zoom = tk.StringVar(self)
        self.tools = MapTools(self)
        self.regions = MapRegions(self)
        self.canvas_markers = {}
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
        self.expand = ttk.Button(bar, text="Fullscreen", command=self.toggle_map)
        self.expand.pack(side="right", padx=4)
        self.import_button = ttk.Button(bar, text="Import PNG…", command=self.import_png, state="disabled")
        self.import_button.pack(side="right", padx=(0, 4))
        ttk.Checkbutton(bar, text="Imported layer", variable=self.show_overlay, command=self.draw).pack(side="right")
        actions = ttk.Frame(self)
        actions.pack(fill="x", pady=(0, 5))
        self.tools.build(actions)
        self.regions.build(actions)
        self.canvas = tk.Canvas(self, background="#242b31", highlightthickness=0, relief="sunken", borderwidth=2,
                                takefocus=True)
        self.canvas.pack(fill="both", expand=True)
        self.canvas.bind("<Configure>", self.resize)
        self.canvas.bind("<Motion>", self.motion)
        self.canvas.bind("<Leave>", lambda _event: self.pointer.set(""))
        self.canvas.bind("<MouseWheel>", lambda e: self.change_zoom(.5 if e.delta > 0 else 2, e.x, e.y))
        self.canvas.bind("<ButtonPress-1>", self.start_drag)
        self.canvas.bind("<Button-3>", self.tools.menu)
        self.canvas.bind("<B1-Motion>", self.pan)
        self.canvas.bind("<ButtonRelease-1>", self.end_drag)
        self.winfo_toplevel().bind("<KeyPress-space>", self.space_pressed, add="+")
        self.winfo_toplevel().bind("<KeyRelease-space>", self.space_released, add="+")
        self.canvas.bind("<FocusOut>", self.space_released)
        self.canvas.bind("<Escape>", self.escape_map)
        self.canvas.tag_bind("marker", "<ButtonRelease-1>", self.click_marker)
        self.canvas.tag_bind("marker", "<Enter>", lambda _event: self.canvas.configure(cursor="hand2"))
        self.canvas.tag_bind("marker", "<Leave>", lambda _event: self.canvas.configure(cursor=""))
        ttk.Label(self, textvariable=self.pointer).pack(anchor="e")
        ttk.Label(self, textvariable=self.status, wraplength=770).pack(anchor="w")
        ttk.Label(self, textvariable=self.tools.info, wraplength=820).pack(anchor="w")
        ttk.Label(self, textvariable=self.regions.info, wraplength=950).pack(anchor="w")
        legend = ttk.Frame(self)
        legend.pack(fill="x", pady=(4, 0))
        for kind, color in MARKER_COLORS.items():
            if kind == "preview":
                continue
            tk.Label(legend, text=kind.title(), background=color, foreground="#182024", padx=6).pack(side="left", padx=(0, 4))
        ttk.Label(legend, text="Space + drag to pan · Wheel to zoom · North is up").pack(side="right")
        self.bind("<Map>", lambda _event: self.sync(resume=True))
        self.bind("<Unmap>", self.leave_map)
        self.winfo_toplevel().bind("<Escape>", self.exit_if_fullscreen, add="+")
        self.bind("<Destroy>", self.stop_rendering)
        self.draw()

    def leave_map(self, _event):
        self.cancel_timer()
        if self.fullscreen:
            self.toggle_map()

    def exit_if_fullscreen(self, event):
        if self.fullscreen and event.widget != self.canvas:
            return self.toggle_map()

    def stop_rendering(self, _event):
        self.cancel_timer()
        if self.paint_job is not None:
            self.after_cancel(self.paint_job)
            self.paint_job = None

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
            self.world_id = self.event = self.target = None
            self.regions.pending = None
            self.regions.reset_world()
            self.clear_tiles()
            self.tools.reset()
            self.tools.event_types = None
            self.tools.event_filter.set("All events")
            self.import_button.state(["disabled"])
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
                self.scale = 4
                self.draw()
                return
        self.event_error = f"The event world ({event.get('worldName', event['world'])}) is not loaded on this server."
        self.status.set(self.event_error)

    def select_world(self, _event=None, *, keep_follow=False):
        world = self.worlds.get(self.world_name.get())
        if not world:
            return
        self.world_id = world["world"]
        self.regions.reset_world()
        self.center = (world["x"], world["z"])
        self.generation += 1
        self.event = self.event_error = None
        self.clear_tiles()
        self.tools.reset(keep_follow)
        self.tools.change_pins()
        self.import_button.state(["!disabled"])
        self.markers = []
        self.marker_at = 0
        self.draw()
        self.schedule(0)

    def go_to_spawn(self):
        self.tools.stop_follow()
        world = self.worlds.get(self.world_name.get())
        if world:
            self.center = (world["x"], world["z"])
            self.draw()
            self.schedule(0)

    def namespace(self):
        ssh = self.connected.ssh
        return f"{ssh.host.lower()}:{ssh.bridge_port}", self.world_id

    def clear_tiles(self):
        self.texture_cache.clear()
        self.texture_pixels = 0
        self.tiles.clear()
        self.checked.clear()
        self.disk_view = None
        self.initial_view = True
        self.overlay = None
        self.overlay_loaded = False

    def refresh(self):
        self.generation += 1
        self.worlds_dirty = True
        self.marker_at = 0
        self.checked.clear()
        self.schedule(0)

    def import_png(self):
        if not self.world_id:
            return
        filename = filedialog.askopenfilename(parent=self, title="Import a world map PNG",
                                              filetypes=[("PNG image", "*.png")])
        if not filename:
            return
        coordinate = dict(parent=self, minvalue=-WORLD_LIMIT, maxvalue=WORLD_LIMIT)
        x = simpledialog.askinteger("Import Map PNG", "World X at the image's left edge", **coordinate)
        if x is None:
            return
        z = simpledialog.askinteger("Import Map PNG", "World Z at the image's top edge", **coordinate)
        if z is None:
            return
        step = simpledialog.askfloat("Import Map PNG", "Blocks per image pixel", initialvalue=1,
                                     minvalue=.03125, maxvalue=128, parent=self)
        if step is None:
            return
        token = self.generation
        task = self.io.submit(self.store.import_overlay, self.namespace(), filename, x, z, step)

        def finish(job):
            if token != self.generation:
                return
            try:
                self.overlay = job.result()
                self.overlay_loaded = True
                self.show_overlay.set(True)
                self.draw()
            except (OSError, ValueError, sqlite3.Error, Image.DecompressionBombError) as error:
                self.status.set(str(error))

        when_finished(self, task, finish)

    def tick(self):
        self.timer = None
        if not self.connected or not self.winfo_ismapped() or self.job is not None:
            return
        if self.drag and self.drag[2]:
            self.schedule(250)
            return
        requests = []
        now = monotonic()
        if self.worlds_dirty:
            requests.append({"action": "map-worlds"})
            visible = ()
        else:
            visible = self.visible_tiles()
            if not self.overlay_loaded or self.disk_view != frozenset(visible) and any(
                key not in self.tiles for key in visible
            ):
                self.restore_tiles(visible, self.visible_tiles(margin=1))
                return
            self.tools.poll_events()
            self.regions.poll()
            if now - self.marker_at >= (1 if self.tools.follow else 3):
                marker_request = {"action": "map-markers", "world": self.world_id}
                if self.tools.follow:
                    marker_request["follow"] = self.tools.follow
                requests.append(marker_request)
            nearby = self.visible_tiles(margin=1)
            candidates = (*sorted(visible, key=lambda key: self.checked.get(key, 0)),
                          *(key for key in nearby if key not in visible and key not in self.checked))
            for tile in candidates:
                cached = self.tiles.get(tile)
                last = self.checked.get(tile)
                if last is None or now - last >= (.7 if cached and cached.pending else 30):
                    x, z, step = tile
                    requests.append({"action": "map-image", "world": self.world_id, "x": x, "z": z, "step": step,
                                     "width": TILE_SIZE, "height": TILE_SIZE, "viewer": str(uuid5(self.viewer, str(tile))),
                                     "known": cached.revision if cached else ""})
                    break
        if not requests:
            self.schedule(600)
            return

        token, connection = self.generation, self.connected
        namespace = self.namespace() if self.world_id else None
        self.job = self.io.submit(self.fetch, connection, requests, self.store, namespace)

        def finish(job):
            self.job = None
            if token != self.generation or connection is not self.connection():
                self.schedule(0)
                return
            try:
                redraw = False
                for data in job.result():
                    if "worlds" in data:
                        self.tools.has_essentials = bool(data.get("essentials"))
                        self.tools.can_teleport = bool(data.get("mapActions"))
                        self.worlds = {row["worldName"]: row for row in data["worlds"] if "world" in row}
                        self.world_box.configure(values=tuple(self.worlds))
                        self.worlds_dirty = not self.worlds
                        if self.worlds:
                            current = self.worlds.get(self.world_name.get())
                            if not current or current["world"] != self.world_id:
                                self.world_name.set(next(iter(self.worlds)))
                                self.select_world()
                            self.locate_event()
                            self.regions.arrive(checked=True)
                            self.schedule(0)
                        else:
                            self.world_name.set("")
                            self.world_id = self.event = None
                            self.clear_tiles()
                            self.import_button.state(["disabled"])
                            self.markers = []
                            self.draw()
                            self.status.set("No loaded worlds.")
                            self.regions.arrive(checked=True)
                            self.schedule(3000)
                        return
                    if "markers" in data:
                        redraw |= self.markers != data["markers"]
                        self.markers = data["markers"]
                        self.marker_at = monotonic()
                        if any(request.get("follow") == self.tools.follow for request in requests):
                            redraw |= self.tools.update_follow(data.get("followed"))
                            if token != self.generation:
                                self.draw()
                                self.schedule(0)
                                return
                    if (key := data.get("tile")) is not None:
                        if key not in self.checked:
                            redraw = True
                        self.checked[key] = monotonic()
                        if (frame := data.get("frame")) is not None:
                            previous = self.tiles.get(key)
                            if previous is not None and frame.revision and previous.revision == frame.revision:
                                frame = Tile(previous.image, frame.revision, frame.pending, previous.updated)
                            else:
                                redraw = True
                            self.remember(key, frame)
                        elif key in self.tiles:
                            previous = self.tiles[key]
                            self.remember(key, Tile(previous.image, previous.revision, data["pending"], previous.updated))
                        elif data["pending"]:
                            self.checked[key] = monotonic() - 29.3
                if redraw and (not self.drag or not self.drag[2]):
                    self.draw()
                if self.event_error:
                    self.status.set(self.event_error)
                elif any(key not in self.checked or self.tiles.get(key) and self.tiles[key].pending for key in visible):
                    self.status.set("Loading map tiles…")
                else:
                    self.status.set("Live · Saved terrain is cached on this computer.")
                self.schedule(200)
            except (BridgeError, SSHError, Base64Error, zlib.error) as error:
                self.status.set("The map requires Bridge 1.15.0 and server-settings enabled."
                                if isinstance(error, BridgeError) and error.status in (400, 403, 404) else str(error))
                if not isinstance(error, BridgeError) or error.status not in (400, 403, 404):
                    self.schedule(3000)

        when_finished(self, self.job, finish)

    def remember(self, key, tile):
        self.tiles[key] = tile
        self.tiles.move_to_end(key)
        while len(self.tiles) > 160:
            self.tiles.popitem(last=False)
        if len(self.checked) > 500:
            oldest = min(self.checked, key=self.checked.get)
            self.checked.pop(oldest)

    def restore_tiles(self, view, nearby):
        token = self.generation
        step = view[0][2] if view else 128
        keys = tuple(dict.fromkeys((*nearby, *self.visible_tiles(step * 2), *self.visible_tiles(max(1, step // 2)))))
        self.job = self.io.submit(self.store.read, self.namespace(),
                                  tuple(key for key in keys if key not in self.tiles), not self.overlay_loaded)

        def finish(job):
            self.job = None
            if token == self.generation:
                cached, overlay = job.result()
                for key, tile in cached.items():
                    self.remember(key, tile)
                    self.checked.setdefault(key, monotonic())
                if not self.overlay_loaded:
                    self.overlay = overlay
                    self.overlay_loaded = True
                self.disk_view = frozenset(view)
                if self.initial_view:
                    self.initial_view = False
                    for key in view:
                        self.checked.pop(key, None)
                if (cached or overlay is not None) and (not self.drag or not self.drag[2]):
                    self.draw()
            self.schedule(0)

        when_finished(self, self.job, finish)

    @staticmethod
    def fetch(connection, requests, store, namespace):
        responses = []
        for payload in requests:
            data = request_json(connection, "/v1/server-map", 512 * 1024, payload)
            if "compressed" in data or "image" in data:
                size = (payload["width"], payload["height"])
                expected = size[0] * size[1] * 3
                if "compressed" in data:
                    stream = zlib.decompressobj()
                    pixels = stream.decompress(b64decode(data["compressed"], validate=True), expected + 1)
                    if not stream.eof or stream.unused_data:
                        raise BridgeError("Bridge returned an incomplete map image.")
                else:
                    pixels = b64decode(data["image"], validate=True)
                if len(pixels) != expected:
                    raise BridgeError("Bridge returned an incomplete map image.")
                image = native_core.surface(pixels, size)
                if image is None:
                    image = terrain_image(Image.frombytes("RGB", size, pixels))
                tile = Tile(image,
                            data.get("revision", ""), data["pending"], time())
                if data["available"] or not data["pending"]:
                    data["frame"] = tile
                    if data["available"]:
                        store.write(namespace, (payload["x"], payload["z"], payload["step"]), tile)
            if payload["action"] == "map-image":
                data["tile"] = payload["x"], payload["z"], payload["step"]
            responses.append(data)
        return responses

    def visible_tiles(self, step=None, *, margin=0):
        width = self.canvas.winfo_width()
        height = self.canvas.winfo_height()
        plan = native_core.visible(self.center, self.scale, width, height, step, margin)
        if plan is not None:
            return plan
        if step is None:
            minimum = max(1, width / (TILE_SIZE * 2.5 * self.scale),
                          height / (TILE_SIZE * 1.8 * self.scale))
            step = min(128, 2 ** ceil(log2(minimum)))
        if step > 128:
            return ()
        span = TILE_SIZE * step
        left, top = self.to_world(0, 0)
        right, bottom = self.to_world(width, height)
        keys = [(max(-WORLD_LIMIT, x), max(-WORLD_LIMIT, z), step)
                for z in range((floor(top / span) - margin) * span, (ceil(bottom / span) + margin) * span, span)
                for x in range((floor(left / span) - margin) * span, (ceil(right / span) + margin) * span, span)
                if -WORLD_LIMIT - span < x <= WORLD_LIMIT and -WORLD_LIMIT - span < z <= WORLD_LIMIT]
        keys.sort(key=lambda key: (key[0] + span / 2 - self.center[0]) ** 2
                                  + (key[1] + span / 2 - self.center[1]) ** 2)
        return tuple(keys)

    def to_canvas(self, x, z):
        return ((x - self.center[0]) * self.scale + self.canvas.winfo_width() / 2,
                (z - self.center[1]) * self.scale + self.canvas.winfo_height() / 2)

    def to_world(self, x, y):
        return (self.center[0] + (x - self.canvas.winfo_width() / 2) / self.scale,
                self.center[1] + (y - self.canvas.winfo_height() / 2) / self.scale)

    def toggle_map(self):
        window = self.winfo_toplevel()
        tabs = self.master
        self.fullscreen = not self.fullscreen
        if self.fullscreen:
            self.previous_fullscreen = window.attributes("-fullscreen")
            self.siblings = [w for w in tabs.master.grid_slaves() if w != tabs]
            for widget in self.siblings:
                widget.grid_remove()
            ttk.Style(self).layout("MapOnly.TNotebook.Tab", [])
            tabs.configure(style="MapOnly.TNotebook")
            window.attributes("-fullscreen", True)
        else:
            tabs.configure(style="Workspace.TNotebook")
            for widget in self.siblings:
                widget.grid()
            window.attributes("-fullscreen", self.previous_fullscreen)
        self.expand.configure(text="Exit Fullscreen" if self.fullscreen else "Fullscreen")
        if self.winfo_ismapped():
            self.canvas.focus_set()
        return "break"

    def escape_map(self, _event):
        if self.regions.pick_mode:
            self.regions.finish(False)
        elif self.fullscreen:
            return self.toggle_map()

    def click_marker(self, _event):
        for tag in self.canvas.gettags("current"):
            if tag in self.canvas_markers:
                self.inspect_marker(self.canvas_markers[tag])
                break

    def draw(self):
        if self.paint_job is None:
            self.paint_job = self.after(12, self.paint)

    def paint(self):
        self.paint_job = None
        canvas = self.canvas
        self.drag_offset = 0.0, 0.0
        self.zoom.set(f"{self.scale:g} px / block")
        width, height = canvas.winfo_width(), canvas.winfo_height()
        verified = set(self.visible_tiles()).intersection(self.checked)
        frames = [(x, z, step, tile.image) for (x, z, step), tile in
                  sorted(self.tiles.items(), key=lambda entry: (entry[0] in verified, terrain_order(entry)))]
        if self.overlay and self.show_overlay.get():
            overlay = self.overlay
            frames.append((overlay.x, overlay.z, overlay.step, overlay.image))
        visible = {}
        for x, z, step, image in frames:
            left, top = map(round, self.to_canvas(x, z))
            scale = self.scale * step
            w, h = round(image.width * scale), round(image.height * scale)
            if w < 1 or h < 1 or left >= width+128 or top >= height+128 or left+w <= -128 or top+h <= -128:
                continue
            # Clip very large tiles to reusable 256-pixel boundaries during close zoom.
            x0, y0 = max(0, (-left-128)//256*256), max(0, (-top-128)//256*256)
            x1 = min(w, ceil((width-left+128)/256)*256)
            y1 = min(h, ceil((height-top+128)/256)*256)
            key = (id(image), scale, x0, y0, x1, y1)
            if key in self.terrain and key not in self.texture_cache:
                cached = self.terrain[key][1]
                self.texture_cache[key] = cached
                self.texture_pixels += cached[1].width() * cached[1].height()
            cached = self.texture_cache.get(key)
            if cached is None:
                part = image.transform((x1-x0, y1-y0), Image.Transform.AFFINE,
                                       (1/scale, 0, x0/scale, 0, 1/scale, y0/scale),
                                       Image.Resampling.NEAREST if scale >= 1 else Image.Resampling.BICUBIC)
                cached = image, ImageTk.PhotoImage(part, master=self)
                self.texture_cache[key] = cached
                self.texture_pixels += part.width * part.height
            self.texture_cache.move_to_end(key)
            if key in self.terrain:
                handle = self.terrain[key][0]
                canvas.coords(handle, left+x0, top+y0)
            else:
                handle = canvas.create_image(left+x0, top+y0, anchor="nw", image=cached[1], tags=("map-content",))
            visible[key] = handle, cached
        for key in self.terrain.keys() - visible.keys():
            canvas.delete(self.terrain[key][0])
        if list(visible) != list(self.terrain):
            for handle, _ in reversed(visible.values()):
                canvas.tag_lower(handle)
        self.terrain = visible
        while self.texture_pixels > 16000000 or len(self.texture_cache) > 400:
            _, (_, photo) = self.texture_cache.popitem(last=False)
            self.texture_pixels -= photo.width() * photo.height()
        canvas.delete("marker", "world-region")
        self.draw_area()
        self.regions.draw()
        self.canvas_markers.clear()
        for index, marker in enumerate(self.tools.visible_points()):
            x, y = self.to_canvas(marker["x"], marker["z"])
            if not (-20 <= x <= canvas.winfo_width() + 20 and -20 <= y <= canvas.winfo_height() + 20):
                continue
            color = marker.get("color", MARKER_COLORS[marker["type"]])
            tag = f"point-{index}"
            self.canvas_markers[tag] = marker
            tags = ("map-content", "marker", tag)
            head = self.player_heads.get(marker["name"].casefold()) if marker["type"] == "player" else None
            if head is None:
                canvas.create_oval(x - 4, y - 4, x + 4, y + 4, fill=color, outline="#11181d", tags=tags)
            else:
                canvas.create_image(x, y, image=head, tags=tags)
            canvas.create_text(x + (13 if head else 7), y, text=marker["name"], anchor="w", fill=color, tags=tags)


    def inspect_marker(self, marker):
        if self.drag and self.drag[2] or self.tools.selecting.get() or self.regions.pick_mode or self.space_held:
            return
        if marker["type"] == "event":
            self.tools.event_detail(marker)
        else:
            y = f"  Y {marker['y']:.1f}" if marker.get("y") is not None else ""
            self.tools.info.set(f"{marker['name']} · X {marker['x']:.1f}{y}  Z {marker['z']:.1f}")

    def draw_area(self):
        canvas = self.canvas
        canvas.delete("selection-area")
        if self.tools.start is None or self.tools.end is None:
            return
        corners, _, _ = area_corners(self.tools.start, self.tools.end)
        left, top = self.to_canvas(*corners[0])
        right, bottom = self.to_canvas(corners[2][0] + 1, corners[2][1] + 1)
        canvas.create_rectangle(left, top, right, bottom, outline="#fff2a8", dash=(4, 3), width=2,
                                tags=("map-content", "selection-area"))

    def change_zoom(self, factor, x=None, y=None):
        scale = min(MAX_SCALE, max(MIN_SCALE, self.scale / factor))
        if scale == self.scale:
            return
        x = self.canvas.winfo_width() / 2 if x is None else x
        y = self.canvas.winfo_height() / 2 if y is None else y
        before = self.to_world(x, y)
        self.scale = scale
        after = self.to_world(x, y)
        self.shift(before[0] - after[0], before[1] - after[1])
        self.schedule(160)

    def shift(self, x, z):
        self.center = (min(WORLD_LIMIT, max(-WORLD_LIMIT, self.center[0] + x)),
                       min(WORLD_LIMIT, max(-WORLD_LIMIT, self.center[1] + z)))
        self.draw()

    def start_drag(self, event):
        self.canvas.focus_set()
        if self.regions.pick_mode and not self.space_held:
            self.regions.start(event)
            return
        if self.tools.selecting.get() and not self.space_held:
            self.tools.selection_start(event)
            return
        self.drag = (event.x, event.y, False)

    def pan(self, event):
        if self.regions.pick_mode and self.drag is None:
            self.regions.move(event)
            return
        if self.tools.selecting.get() and self.drag is None:
            self.tools.selection_update(event)
            return
        if self.drag:
            self.tools.stop_follow()
            x, y, _ = self.drag
            old_x, old_z = self.center
            self.center = (min(WORLD_LIMIT, max(-WORLD_LIMIT, old_x + (x - event.x) / self.scale)),
                           min(WORLD_LIMIT, max(-WORLD_LIMIT, old_z + (y - event.y) / self.scale)))
            dx, dy = (old_x - self.center[0]) * self.scale, (old_z - self.center[1]) * self.scale
            self.canvas.move("map-content", dx, dy)
            self.drag_offset = self.drag_offset[0] + dx, self.drag_offset[1] + dy
            if max(map(abs, self.drag_offset)) > 180:
                self.draw()
            self.drag = (event.x, event.y, True)
            self.motion(event)

    def end_drag(self, event):
        if self.regions.pick_mode and self.drag is None:
            self.regions.move(event)
            return
        if self.tools.selecting.get() and self.drag is None:
            self.tools.selection_update(event)
            return
        if self.drag and self.drag[2]:
            self.draw()
            self.schedule(0)
        self.drag = None

    def space_pressed(self, event):
        if self.winfo_ismapped() and (event.widget is self.canvas or
                self.canvas.winfo_containing(*self.canvas.winfo_pointerxy()) is self.canvas):
            self.space_held = True
            return "break"
        return None

    def space_released(self, _event):
        self.space_held = False

    def set_player_heads(self, images):
        if images != self.player_heads:
            self.player_heads = images
            if self.winfo_ismapped() and not (self.drag and self.drag[2]):
                self.draw()

    def motion(self, event):
        x, z = self.to_world(event.x, event.y)
        self.pointer.set(f"X {floor(x):,}    Z {floor(z):,}")
        self.regions.motion(event)

    def resize(self, _event):
        self.draw()
        self.schedule(160)
