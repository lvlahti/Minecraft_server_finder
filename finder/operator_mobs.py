"""World-specific mob controls for the operator panel."""

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from math import isfinite
import tkinter as tk
from tkinter import messagebox, ttk

from PIL import Image, ImageDraw, ImageTk

from .minecraft_window import when_finished
from .operator_bridge import BridgeConnection, BridgeError, OperatorWorld, decimal_field, number_field, request_json, text_field
from .operator_ssh import SSHError
from .operator_tools import EntityRule, boolean
from .operator_world import ServerPopup, add_scrollbars


FLAGS = (("natural", "Natural spawning"), ("loot", "Mob loot"), ("griefing", "Mob griefing"))


def display_name(key: str) -> str:
    return key.removeprefix("minecraft:").replace("_", " ").title()


@dataclass(frozen=True, slots=True)
class MobRow:
    entity: EntityRule
    overrides: int


@dataclass(frozen=True, slots=True)
class MobList:
    rows: tuple[MobRow, ...]
    flags: tuple[bool, ...]
    changed: int
    skipped: int


@dataclass(frozen=True, slots=True)
class MobAttribute:
    key: str
    default: float
    override: float | None


def mob_request(connection: BridgeConnection, world: str, action: str = "mob-list", **params):
    try:
        return request_json(connection, "/v1/mobs", 256 * 1024, {"action": action, "world": world, **params})
    except BridgeError as error:
        if error.status == 404 and "world" not in str(error).lower():
            raise BridgeError("Update Minecraft Finder Bridge to 1.18.0 or later to use Mobs.", 404) from None
        raise


def load_mobs(connection: BridgeConnection, world: str, action: str = "mob-list", **params) -> MobList:
    reply = mob_request(connection, world, action, **params)
    try:
        if not isinstance(reply["mobs"], list):
            raise ValueError
        rows = tuple(MobRow(EntityRule(text_field(row["type"], 100), text_field(row["category"], 50),
                                      boolean(row["enabled"]), number_field(row["loaded"]),
                                      number_field(row["saved"])), number_field(row["overrides"]))
                     for row in reply["mobs"])
        if len({row.entity.kind for row in rows}) != len(rows):
            raise ValueError
        return MobList(rows, tuple(boolean(reply[key]) for key, _ in FLAGS),
                       number_field(reply.get("changed", 0)), number_field(reply.get("skipped", 0)))
    except (ValueError, TypeError, KeyError):
        raise BridgeError("The Bridge returned an invalid mob list.") from None


def load_attributes(connection: BridgeConnection, world: str, kind: str,
                    action: str = "mob-attributes", **params) -> tuple[MobAttribute, ...]:
    reply = mob_request(connection, world, action, type=kind, **params)
    try:
        if not isinstance(reply["attributes"], list):
            raise ValueError
        return tuple(sorted((MobAttribute(text_field(row["id"], 100), decimal_field(row["default"]),
                                          decimal_field(row["override"]) if "override" in row else None)
                             for row in reply["attributes"]), key=lambda row: row.key))
    except (ValueError, TypeError, KeyError, OverflowError):
        raise BridgeError("The Bridge returned invalid mob attributes.") from None


class MobsPanel(ttk.Frame):
    def __init__(self, parent: tk.Misc, io: ThreadPoolExecutor, connection: Callable,
                 active: Callable[[], bool]) -> None:
        super().__init__(parent, padding=6)
        self.io, self.connection, self.active = io, connection, active
        self.current_connection = None
        self.worlds: dict[str, str] = {}
        self.snapshot: MobList | None = None
        self.dialog = None
        self.task = None
        self.requested = False
        self.world = tk.StringVar(self)
        self.search = tk.StringVar(self)
        self.filter = tk.StringVar(self, "All")
        self.status = tk.StringVar(self, "Connect to a server to manage mobs.")

        toolbar = ttk.Frame(self)
        toolbar.pack(fill="x")
        ttk.Label(toolbar, text="World").pack(side="left")
        self.world_box = ttk.Combobox(toolbar, textvariable=self.world, state="disabled", width=24)
        self.world_box.pack(side="left", padx=(5, 12))
        self.world_box.bind("<<ComboboxSelected>>", self.change_world)
        ttk.Label(toolbar, text="Search").pack(side="left")
        self.search_box = ttk.Entry(toolbar, textvariable=self.search)
        self.search_box.pack(side="left", fill="x", expand=True, padx=5)
        self.filter_box = ttk.Combobox(toolbar, textvariable=self.filter, state="readonly", width=12,
                                       values=("All", "Enabled", "Disabled", "Customized"))
        self.filter_box.pack(side="left", padx=5)
        self.refresh_button = ttk.Button(toolbar, text="Refresh", command=self.refresh)
        self.refresh_button.pack(side="right")

        options = ttk.Labelframe(self, text="World rules", padding=5)
        options.pack(fill="x", pady=6)
        self.flags = {}
        for key, label in FLAGS:
            value = tk.BooleanVar(self)
            check = ttk.Checkbutton(options, text=label, variable=value,
                                    command=lambda name=key: self.change_flag(name))
            check.pack(side="left", padx=(0, 12))
            self.flags[key] = value, check

        frame = ttk.Frame(self)
        frame.pack(fill="both", expand=True)
        frame.rowconfigure(0, weight=1)
        frame.columnconfigure(0, weight=1)
        self.table = ttk.Treeview(frame, columns=("allowed", "loaded", "saved", "overrides"), selectmode="browse")
        self.check_images = {checked: self.checkbox_image(checked) for checked in (False, True)}
        for key, label, width in (("#0", "Mob / Minecraft spawn category", 245), ("allowed", "Enabled", 74),
                                  ("loaded", "Loaded", 75), ("saved", "Archived", 85),
                                  ("overrides", "Overrides", 85)):
            self.table.heading(key, text=label)
            self.table.column(key, width=width, stretch=key == "#0", anchor="w" if key == "#0" else "center")
        self.table.grid(sticky="nsew")
        add_scrollbars(frame, self.table, 0, horizontal=True)
        self.table.bind("<ButtonRelease-1>", self.check_clicked)
        self.table.bind("<space>", lambda _event: self.toggle(self.selected()))
        self.table.bind("<<TreeviewSelect>>", lambda _event: self.controls())

        footer = ttk.Frame(self)
        footer.pack(fill="x", pady=(6, 0))
        self.attributes_button = ttk.Button(footer, text="Attributes…", command=self.open_attributes)
        self.attributes_button.pack(side="right")
        ttk.Label(footer, textvariable=self.status, wraplength=585).pack(side="left", fill="x", expand=True)
        self.rows: dict[str, MobRow] = {}
        self.search.trace_add("write", lambda *_: self.render())
        self.filter.trace_add("write", lambda *_: self.render())
        self.controls()

    def sync(self, worlds: tuple[OperatorWorld, ...] = ()) -> None:
        connection = self.connection()
        if connection is not self.current_connection:
            if self.dialog is not None and self.dialog.window.winfo_exists():
                self.dialog.window.destroy()
            if self.task is not None:
                self.task.cancel()
            self.task = None
            self.snapshot = None
            self.requested = False
            self.world.set("")
            self.current_connection = connection
            self.status.set("Connect to a server to manage mobs." if connection is None else "Choose a world.")
            self.render()
        self.worlds = {world.name: world.uuid for world in worlds}
        self.world_box.configure(values=tuple(self.worlds))
        if self.world.get() not in self.worlds:
            self.world.set(next(iter(self.worlds), ""))
            self.snapshot = None
            self.requested = False
            self.render()
        if self.active() and self.worlds and not self.requested:
            self.refresh()

    def controls(self) -> None:
        idle = self.task is None
        selectable = idle and bool(self.worlds)
        self.world_box.configure(state="readonly" if selectable else "disabled")
        self.refresh_button.configure(state="normal" if selectable else "disabled")
        self.attributes_button.configure(state="normal" if idle and self.selected() else "disabled")
        for _, check in self.flags.values():
            check.configure(state="normal" if idle and self.snapshot else "disabled")

    def selected(self) -> MobRow | None:
        selected = self.table.selection()
        return self.rows.get(selected[0]) if selected else None

    def render(self) -> None:
        selected = self.table.selection()
        opened = {item for item in self.table.get_children() if self.table.item(item, "open")}
        old_groups = set(self.table.get_children())
        children = self.table.get_children()
        if children:
            self.table.delete(*children)
        self.rows.clear()
        search = self.search.get().casefold().strip()
        view = self.filter.get()
        if self.snapshot:
            for row in self.snapshot.rows:
                entity = row.entity
                name = display_name(entity.kind)
                group = display_name(entity.category)
                if search and not any(search in term.casefold() for term in (name, entity.kind, group)):
                    continue
                if (view == "Enabled" and not entity.enabled or view == "Disabled" and entity.enabled
                        or view == "Customized" and not row.overrides):
                    continue
                group_id = f"group:{entity.category}"
                if not self.table.exists(group_id):
                    self.table.insert("", "end", iid=group_id, text=group,
                                      open=group_id in opened or group_id not in old_groups or bool(search))
                self.rows[entity.kind] = row
                self.table.insert(group_id, "end", iid=entity.kind, text=name, image=self.check_images[entity.enabled],
                                  values=("On" if entity.enabled else "Off", entity.loaded, entity.saved, row.overrides))
            for (value, _), enabled in zip(self.flags.values(), self.snapshot.flags, strict=True):
                value.set(enabled)
        if selected and self.table.exists(selected[0]):
            self.table.selection_set(selected[0])
        self.controls()

    def change_world(self, _event) -> None:
        self.snapshot = None
        for value, _ in self.flags.values():
            value.set(False)
        self.render()
        self.refresh()

    def refresh(self) -> None:
        self.run("mob-list")

    def run(self, action: str, **params) -> None:
        connection = self.current_connection
        world = self.worlds.get(self.world.get())
        if self.task is not None or connection is None or world is None:
            return
        self.requested = True
        self.status.set("Reading mobs…" if action == "mob-list" else "Applying server change…")
        self.task = self.io.submit(load_mobs, connection, world, action, **params)
        self.controls()
        when_finished(self, self.task, lambda task: self.finished(task, action))

    def finished(self, task, action: str) -> None:
        if task is not self.task:
            return
        self.task = None
        try:
            self.snapshot = task.result()
            if action == "mob-toggle":
                self.status.set(f"{self.snapshot.changed:,} moved or restored. {self.snapshot.skipped:,} could not be moved or restored.")
            else:
                self.status.set(f"{len(self.snapshot.rows)} species · Loaded and archived counts for the selected world.")
        except (BridgeError, SSHError) as error:
            self.status.set(str(error))
        self.render()

    def check_clicked(self, event) -> None:
        if self.table.identify_column(event.x) == "#1" or "image" in self.table.identify_element(event.x, event.y):
            self.toggle(self.rows.get(self.table.identify_row(event.y)))

    def checkbox_image(self, checked: bool) -> ImageTk.PhotoImage:
        side = max(14, round(self.winfo_fpixels("11p")))
        image = Image.new("RGBA", (side, side), "#ffffff")
        draw = ImageDraw.Draw(image)
        draw.line((0, side - 1, 0, 0, side - 1, 0), fill="#666666")
        draw.line((1, side - 2, 1, 1, side - 2, 1), fill="#282828")
        draw.line((1, side - 1, side - 1, side - 1, side - 1, 1), fill="#dcdcdc")
        if checked:
            draw.line((side * .22, side * .52, side * .43, side * .72, side * .79, side * .26),
                      fill="#161616", width=max(2, side // 6), joint="curve")
        return ImageTk.PhotoImage(image, master=self)

    def toggle(self, row: MobRow | None) -> None:
        if row is None or self.task is not None:
            return
        entity = row.entity
        self.run("mob-toggle", type=entity.kind, enabled=not entity.enabled)

    def change_flag(self, key: str) -> None:
        if key == "natural":
            self.run("mob-natural", enabled=self.flags[key][0].get())
        else:
            self.run("mob-world-rule", rule=key, enabled=self.flags[key][0].get())

    def open_attributes(self) -> None:
        row = self.selected()
        world = self.worlds.get(self.world.get())
        if row is None or world is None or self.current_connection is None:
            return
        if self.dialog is not None and self.dialog.window.winfo_exists():
            self.dialog.window.lift()
            return
        self.dialog = MobAttributesWindow(self, self.io, self.current_connection, world, self.world.get(),
                                          row.entity.kind, self.refresh)


class MobAttributesWindow(ServerPopup):
    def __init__(self, parent, io, connection, world, world_name, kind, changed) -> None:
        super().__init__(parent, f"{display_name(kind)} Attributes — {world_name}", io, connection)
        self.world, self.kind, self.changed = world, kind, changed
        self.rows: dict[str, MobAttribute] = {}
        self.value = tk.StringVar(self.window)
        self.footer()
        ttk.Label(self.panel, text="Overrides apply to existing and future mobs of this type in this world.",
                  wraplength=525).pack(anchor="w", pady=(0, 5))
        frame = ttk.Frame(self.panel)
        frame.pack(fill="both", expand=True)
        frame.rowconfigure(0, weight=1)
        frame.columnconfigure(0, weight=1)
        self.table = ttk.Treeview(frame, columns=("attribute", "default", "override"), show="headings",
                                  selectmode="browse", height=12)
        for key, label, width in (("attribute", "Attribute", 210), ("default", "Default", 90), ("override", "Override", 90)):
            self.table.heading(key, text=label)
            self.table.column(key, width=width, stretch=key == "attribute")
        self.table.grid(sticky="nsew")
        add_scrollbars(frame, self.table, 0)
        self.table.bind("<<TreeviewSelect>>", self.select)
        buttons = ttk.Frame(self.panel)
        buttons.pack(fill="x", pady=(6, 0))
        ttk.Label(buttons, text="Base value").pack(side="left")
        self.entry = ttk.Entry(buttons, textvariable=self.value, width=15)
        self.entry.pack(side="left", padx=5)
        self.entry.bind("<Return>", lambda _event: self.edit(False))
        self.apply_button = ttk.Button(buttons, text="Apply", command=lambda: self.edit(False))
        self.apply_button.pack(side="left")
        self.reset_button = ttk.Button(buttons, text="Reset", command=lambda: self.edit(True))
        self.reset_button.pack(side="left", padx=5)
        self.run("Reading attributes…", self.show, load_attributes, world, kind)

    def current(self) -> MobAttribute | None:
        selected = self.table.selection()
        return self.rows.get(selected[0]) if selected else None

    def select(self, _event=None) -> None:
        row = self.current()
        self.value.set(f"{row.default if row.override is None else row.override:g}" if row else "")
        self.controls()

    def controls(self) -> None:
        row = self.current()
        enabled = "normal" if row and not self.busy else "disabled"
        self.entry.configure(state=enabled)
        self.apply_button.configure(state=enabled)
        self.reset_button.configure(state="normal" if row and row.override is not None and not self.busy else "disabled")

    def show(self, rows: tuple[MobAttribute, ...]) -> None:
        current = self.current()
        self.table.delete(*self.table.get_children())
        self.rows = {row.key: row for row in rows}
        for row in rows:
            self.table.insert("", "end", iid=row.key,
                              values=(display_name(row.key), f"{row.default:g}",
                                      "—" if row.override is None else f"{row.override:g}"))
        if current and current.key in self.rows:
            self.table.selection_set(current.key)
        self.status.set("Select an attribute to edit." if rows else "This species has no editable attributes.")
        self.select()

    def edit(self, reset: bool) -> None:
        row = self.current()
        if row is None or self.busy:
            return
        params = {"attribute": row.key}
        if not reset:
            try:
                value = float(self.value.get())
                if not isfinite(value):
                    raise ValueError
            except ValueError:
                messagebox.showerror("Invalid value", "Enter a finite number.", parent=self.window)
                return
            params["value"] = value

        def operation(connection):
            action = "mob-attribute-reset" if reset else "mob-attribute-set"
            return load_attributes(connection, self.world, self.kind, action, **params)

        def applied(rows):
            self.show(rows)
            self.status.set("Attribute reset." if reset else "Attribute applied.")
            self.changed()

        self.run("Saving attribute…", applied, operation)
