"""The Operator Panel's WorldEdit selection, editing, and clipboard tools."""

from functools import partial
import tkinter as tk
from tkinter import messagebox, simpledialog, ttk
from uuid import uuid4

from .minecraft_window import when_finished
from .operator_bridge import BridgeError, request_json
from .operator_regions import grid_table, point_text, selection_points
from .operator_ssh import SSHError


def worldedit(connection, session, action, **options):
    return request_json(connection, "/v1/worldedit", 128 * 1024,
                        {"session": session, "action": action, **options})


OPERATIONS = ("Set", "Replace", "Walls", "Outline", "Stack", "Move", "Copy", "Cut", "Paste")


class WorldEditPanel(ttk.Frame):
    def __init__(self, parent, io, connection, navigate, define) -> None:
        super().__init__(parent, padding=6)
        self.io, self.connection, self.navigate, self.define = io, connection, navigate, define
        self.session = str(uuid4())
        self.worlds = {}
        self.guard = False
        self.job = None
        self.preview = None
        self.status = tk.StringVar(self)
        self.summary = tk.StringVar(self)
        self.world = tk.StringVar(self)
        self.points = tk.StringVar(self)
        self.low, self.high = tk.StringVar(self, "64"), tk.StringVar(self, "64")
        self.operation = tk.StringVar(self, "Set")
        self.pattern, self.mask = tk.StringVar(self, "minecraft:stone"), tk.StringVar(self)
        self.destination = tk.StringVar(self, "0 64 0")
        self.direction = tk.StringVar(self, "1 0 0")
        self.move_fill = tk.StringVar(self)
        self.count = tk.StringVar(self, "1")
        self.ignore_air = tk.BooleanVar(self, True)
        self.limit, self.history = tk.StringVar(self), tk.StringVar(self)
        self.preview_label = tk.StringVar(self, "Preview an operation to see its destination and block count.")
        self.buttons = []

        header = ttk.Frame(self)
        header.pack(fill="x")
        ttk.Label(header, text="World").pack(side="left")
        self.world_box = ttk.Combobox(header, state="readonly", textvariable=self.world, width=25)
        self.world_box.pack(side="left", padx=6)
        ttk.Label(header, textvariable=self.summary).pack(side="right")
        ttk.Label(self, textvariable=self.status).pack(side="bottom", anchor="w", pady=(5, 0))
        self.tabs = ttk.Notebook(self)
        self.tabs.pack(fill="both", expand=True, pady=(5, 0))
        self.selection_tab = self.add_tab("Selection")
        self.edit_tab = self.add_tab("Edit")
        self.clipboard_tab = self.add_tab("Clipboard & Schematics")
        self.settings_tab = self.add_tab("Settings")
        self.build_selection()
        self.build_edit()
        self.build_clipboard()
        self.build_settings()
        self.tabs.bind("<<NotebookTabChanged>>", lambda _event: self.refresh())
        for value in (self.world, self.points, self.low, self.high, self.operation, self.pattern,
                      self.mask, self.destination, self.direction, self.move_fill, self.count, self.ignore_air):
            value.trace_add("write", self.invalidate)

    def add_tab(self, name):
        page = ttk.Frame(self.tabs, padding=7)
        self.tabs.add(page, text=name)
        return page

    def button(self, parent, name, command, **pack):
        control = ttk.Button(parent, text=name, command=command)
        control.pack(**pack)
        self.buttons.append(control)
        return control

    def field(self, parent, label, variable):
        row = ttk.Frame(parent)
        row.pack(fill="x", pady=3)
        ttk.Label(row, text=label, width=24).pack(side="left")
        ttk.Entry(row, textvariable=variable).pack(side="left", fill="x", expand=True)
        return row

    def build_selection(self):
        page = self.selection_tab
        self.field(page, "Points (X Z; X Z; …)", self.points)
        self.field(page, "Min Y", self.low)
        self.field(page, "Max Y", self.high)
        row = ttk.Frame(page)
        row.pack(fill="x", pady=(7, 0))
        self.button(row, "Draw Rectangle", lambda: self.pick("rectangle"), side="left")
        self.button(row, "Draw Polygon", lambda: self.pick("polygon"), side="left", padx=5)
        self.button(row, "Show on Map", self.show_selection, side="left")
        self.define_button = self.button(row, "Create WorldGuard Region…", self.define_region, side="left", padx=5)
        self.selection_text = tk.StringVar(self)
        ttk.Label(page, textvariable=self.selection_text).pack(anchor="w", pady=6)

    def build_edit(self):
        page = self.edit_tab
        top = ttk.Frame(page)
        top.pack(fill="x")
        ttk.Label(top, text="Operation", width=24).pack(side="left")
        ttk.Combobox(top, textvariable=self.operation, values=OPERATIONS, state="readonly", width=13).pack(side="left")
        self.field(page, "Pattern", self.pattern)
        self.field(page, "Mask (source/filter)", self.mask)
        self.field(page, "Stack/Move offset X Y Z", self.direction)
        self.field(page, "Move fill (optional)", self.move_fill)
        self.field(page, "Stack copies", self.count)
        paste = self.field(page, "Paste target X Y Z", self.destination)
        self.button(paste, "Pick X/Z on Map", lambda: self.pick("point"), side="left", padx=(4, 0))
        ttk.Checkbutton(page, text="Ignore air when pasting", variable=self.ignore_air).pack(anchor="w", pady=3)
        row = ttk.Frame(page)
        row.pack(fill="x", pady=(7, 0))
        self.button(row, "Preview", self.request_preview, side="left")
        self.button(row, "Preview on Map", self.show_preview, side="left", padx=5)
        self.apply_button = self.button(row, "Apply…", self.apply, side="left")
        self.button(row, "Undo…", lambda: self.history_action("undo"), side="right")
        self.button(row, "Redo…", lambda: self.history_action("redo"), side="right", padx=4)
        ttk.Label(page, textvariable=self.preview_label, wraplength=650).pack(anchor="w", pady=6)
        self.controls()

    def build_clipboard(self):
        page = self.clipboard_tab
        toolbar = ttk.Frame(page)
        toolbar.pack(fill="x", pady=(0, 5))
        for label, operation in (("Copy selection", "Copy"), ("Cut selection", "Cut"), ("Paste clipboard", "Paste")):
            self.button(toolbar, label, partial(self.choose_operation, operation), side="left", padx=(0, 5))
        transforms = ttk.Frame(page)
        transforms.pack(fill="x", pady=(0, 5))
        for label, options in (("Rotate 90°", {"transform": "rotate", "turns": 1}),
                               ("Flip X", {"transform": "flip-x"}), ("Flip Z", {"transform": "flip-z"}),
                               ("Reset transform", {"transform": "reset"})):
            self.button(transforms, label, partial(self.run, "we-transform", **options), side="left", padx=(0, 5))
        self.schematics = grid_table(page, (("Schematic on server", 430),))
        footer = ttk.Frame(page)
        footer.pack(fill="x", pady=(5, 0))
        self.button(footer, "Refresh", self.refresh, side="left")
        self.button(footer, "Load", lambda: self.schematic("load"), side="left", padx=4)
        self.button(footer, "Save Clipboard…", lambda: self.schematic("save"), side="left")
        self.button(footer, "Delete…", lambda: self.schematic("delete"), side="right")

    def build_settings(self):
        page = self.settings_tab
        self.field(page, "Maximum blocks per operation", self.limit)
        self.field(page, "History entries per panel", self.history)
        self.button(page, "Save Settings", self.save_settings, side="top", anchor="w", pady=4)
        ttk.Label(page, text="Panel limits respect the server's WorldEdit block limit. Clipboard and undo history live in this connection.",
                  wraplength=580).pack(anchor="w", pady=4)

    def update_roster(self, roster):
        worlds = {item.name: item.uuid for item in roster.worlds}
        if worlds != self.worlds:
            self.worlds = worlds
            self.world_box.configure(values=tuple(worlds))
            if self.world.get() not in worlds:
                self.world.set(next(iter(worlds), ""))
        self.guard = roster.world_guard
        self.controls()

    def controls(self):
        for button in self.buttons:
            button.configure(state="disabled" if self.job is not None else "normal")
        self.apply_button.configure(state="normal" if self.job is None and self.preview else "disabled")
        if hasattr(self, "define_button"):
            self.define_button.configure(state="normal" if self.job is None and self.guard else "disabled")

    def choose_operation(self, operation):
        self.operation.set(operation)
        self.tabs.select(self.edit_tab)

    def invalidate(self, *_):
        self.preview = None
        self.preview_label.set("Preview an operation to see its destination and block count.")
        try:
            points = selection_points(self.points.get())
            xs, zs = [row["x"] for row in points], [row["z"] for row in points]
            width, length = max(xs) - min(xs) + 1, max(zs) - min(zs) + 1
            height = int(self.high.get()) - int(self.low.get()) + 1
            if height < 1:
                raise ValueError
            self.selection_text.set(f"Bounds {width:,} × {height:,} × {length:,} · {width * length * height:,} blocks in bounds")
        except ValueError:
            self.selection_text.set("Enter opposite corners or draw a polygon.")
        self.controls()

    def world_id(self):
        return self.worlds.get(self.world.get())

    def selection(self):
        if not self.world_id():
            raise ValueError("Choose a world first.")
        return {"points": selection_points(self.points.get()), "minY": int(self.low.get()), "maxY": int(self.high.get())}

    def pick(self, mode):
        world = self.world_id()
        if not world:
            return

        def done(points):
            if not self.winfo_exists() or not points:
                return
            if mode == "point":
                point = points[0]
                try:
                    y = int(self.destination.get().split()[1])
                except (ValueError, IndexError):
                    y = 64
                self.destination.set(f"{point['x']} {y} {point['z']}")
            else:
                self.points.set(point_text(points))

        self.navigate(world, selection=mode, callback=done)

    def show_selection(self):
        try:
            points = self.selection()["points"]
        except ValueError as error:
            self.status.set(str(error))
            return
        self.navigate(self.world_id(), points=points, preview={"points": points})

    def define_region(self):
        try:
            data = self.selection()
        except ValueError as error:
            self.status.set(str(error))
            return
        self.define(self.world_id(), data)

    def payload(self):
        operation = self.operation.get().lower()
        world = self.world_id()
        if world is None:
            raise ValueError("Choose a world first.")
        body = {"world": world, "operation": operation, "mask": self.mask.get().strip()}
        if operation in ("set", "replace", "walls", "outline"):
            body["pattern"] = self.pattern.get().strip()
        elif operation == "move":
            body["pattern"] = self.move_fill.get().strip()
        if operation != "paste":
            body.update(self.selection())
        if operation in ("move", "stack", "paste"):
            vector = self.destination if operation == "paste" else self.direction
            x, y, z = map(int, vector.get().replace(",", " ").split())
            if operation == "paste":
                body.update(x=x, y=y, z=z, ignoreAir=self.ignore_air.get())
            else:
                body.update(dx=x, dy=y, dz=z, count=int(self.count.get()) if operation == "stack" else 1)
        return body

    def request_preview(self):
        try:
            params = self.payload()
        except ValueError:
            self.status.set("Enter valid selection points, heights, and whole-number coordinates.")
            return

        def receive(reply):
            try:
                if self.payload() != params:
                    return
            except ValueError:
                return
            self.preview = params, reply
            low, high = reply["minimum"], reply["maximum"]
            self.preview_label.set(f"Up to {reply['volume']:,} blocks · X {low['x']}–{high['x']} · Y {low['y']}–{high['y']} · Z {low['z']}–{high['z']}")
            self.status.set("Preview ready.")

        self.run("we-preview", receive, **params)

    def show_preview(self):
        if not self.preview:
            self.request_preview()
            return
        params, reply = self.preview
        low, high = reply["minimum"], reply["maximum"]
        bounds = [{"x": low["x"], "z": low["z"]}, {"x": high["x"] + 1, "z": high["z"] + 1}]
        self.navigate(params["world"], points=bounds, preview={"points": bounds})

    def apply(self):
        if not self.preview:
            return
        params, reply = self.preview
        operation = params["operation"].title()
        if params["operation"] != "copy" and not messagebox.askyesno(
                operation, f"{operation} up to {reply['volume']:,} blocks in {self.world.get()}?",
                parent=self.winfo_toplevel()):
            return

        def done(data):
            self.preview = None
            self.update_info(data)
            self.status.set(f"{operation} complete · {data['changed']:,} blocks changed.")

        self.run("we-apply", done, confirmed=True, **params)

    def history_action(self, action):
        if messagebox.askyesno(action.title(), f"{action.title()} the last WorldEdit operation in this panel?",
                               parent=self.winfo_toplevel()):
            self.run(f"we-{action}")

    def schematic(self, action):
        if action == "save":
            name = simpledialog.askstring("Save Schematic", "Name", parent=self.winfo_toplevel())
        else:
            selected = self.schematics.selection()
            name = self.schematics.item(selected[0], "values")[0] if selected else None
        if not name:
            return
        if action == "delete" and not messagebox.askyesno("Delete Schematic", f"Delete {name} from the server?",
                                                           parent=self.winfo_toplevel()):
            return
        self.run(f"we-{action}", name=name)

    def save_settings(self):
        try:
            limit, history = int(self.limit.get()), int(self.history.get())
        except ValueError:
            self.status.set("Enter whole-number limits.")
            return
        self.run("we-save-settings", limit=limit, history=history)

    def refresh(self):
        if self.winfo_ismapped():
            self.run("we-schematics" if self.tabs.select() == str(self.clipboard_tab) else "we-settings")

    def run(self, action, receive=None, **params):
        if self.job is not None:
            return
        if action in {"we-transform", "we-load", "we-save-settings"}:
            self.invalidate()
        self.status.set("Reading WorldEdit…" if action in ("we-settings", "we-schematics") else "Contacting WorldEdit…")
        self.job = self.io.submit(worldedit, self.connection, self.session, action, **params)
        self.controls()

        def done(task):
            self.job = None
            try:
                data = task.result()
                if receive:
                    receive(data)
                else:
                    self.update_info(data)
                    self.status.set("WorldEdit updated." if action not in ("we-settings", "we-schematics") else "")
            except (BridgeError, SSHError, KeyError, ValueError) as error:
                self.status.set(str(error))
            self.controls()

        when_finished(self, self.job, done)

    def update_info(self, data):
        self.summary.set(f"{'Clipboard ready' if data['clipboard'] else 'Clipboard empty'} · {data['undo']} undo / {data['redo']} redo · {data['effectiveLimit']:,} blocks")
        self.limit.set(str(data["limit"]))
        self.history.set(str(data["history"]))
        if "schematics" in data:
            selected = self.schematics.selection()
            self.schematics.delete(*self.schematics.get_children())
            for name in data["schematics"]:
                self.schematics.insert("", "end", iid=name, values=(name,))
            if selected and self.schematics.exists(selected[0]):
                self.schematics.selection_set(selected[0])
