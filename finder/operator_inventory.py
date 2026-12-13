"""A classic inventory viewer and live editor."""

from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, ttk

from PIL import Image, ImageTk

from .confirmation import confirm_reset
from .item_icons import ItemIcons
from .minecraft_window import when_finished
from .operator_bridge import (
    BridgeConnection, BridgeError, InventorySlot, InventorySnapshot, OfflinePlayer, OperatorPlayer,
    clear_inventory, fetch_inventory, fetch_offline_inventory, move_inventory, trash_inventory,
)
from .mc_assets import load_slot_silhouette
from .operator_ssh import SSHError
from .theme import (
    FACE,
    INV_BG,
    INV_BORDER_DARK,
    INV_BORDER_LIGHT,
    INV_SILHOUETTE,
    INV_SLOT_BG,
    INV_SLOT_LIGHT,
    INV_SLOT_SHADOW,
    INV_TEXT,
    TEXT,
    TOOLTIP_BG,
    TOOLTIP_BORDER,
    resolve_font_family,
    sanitize_minecraft_text,
)

CELL = 44
GAP = 4
STEP = CELL + GAP
POLL_MS = 1000
TRASH_BOUNDS = (16, 250, 186, 286)


class InventoryWindow:
    def __init__(self, parent: tk.Misc, io: ThreadPoolExecutor, connection: BridgeConnection,
                 player: OperatorPlayer | OfflinePlayer,
                 *, writable: bool, game_directory: Path, version: str, exports: Path | None,
                 keep_exports: Callable[[Path], None], trash: bool = False, clear: bool = False, edit_item=None) -> None:
        self.io = io
        self.connection = connection
        self.player = player
        self.offline = isinstance(player, OfflinePlayer)
        self.writable = writable and not self.offline
        self.trash = self.writable and trash
        self.can_clear = self.writable and clear
        self.game_directory = game_directory
        self.version = version
        self.keep_exports = keep_exports
        self.artwork = ItemIcons(game_directory, version, exports)
        self.icons: dict[str, ImageTk.PhotoImage | None] = {}
        self.icon_task: Future[dict[str, Image.Image | None]] | None = None
        self.snapshot: InventorySnapshot | None = None
        self.slots: dict[int, InventorySlot] = {}
        self.cells: dict[int, tuple[int, int]] = {}
        self.drag: tuple[int, str] | None = None
        self.poll_task: Future[InventorySnapshot] | None = None
        self.poll_timer: str | None = None
        self.move_task: Future[InventorySnapshot] | None = None
        self.generation = 0

        self.window = tk.Toplevel(parent)
        self.window.configure(background=FACE)
        name = player.name or player.uuid
        self.window.title(f"Inventory — {name}")
        self.window.transient(parent)
        self.window.resizable(True, True)
        self.window.minsize(420, 274)
        self.window.protocol("WM_DELETE_WINDOW", self.close)
        self.window.bind("<Escape>", lambda _event: self.close())
        self.font_family = resolve_font_family(self.window)
        self.silhouette_photos: list[ImageTk.PhotoImage] = []
        self.detail = tk.StringVar(self.window)
        self.status = tk.StringVar(self.window, value="Reading inventory…")
        panel = ttk.Frame(self.window, padding=10)
        panel.pack(fill="both", expand=True)
        ttk.Label(panel, text=name, style="Title.TLabel").pack(anchor="w")
        canvas_h = 304 if self.trash else 264
        tooltip_outer = tk.Frame(panel, background=TOOLTIP_BG, padx=2, pady=2)
        tooltip_outer.pack(side="bottom", fill="x", pady=(3, 0))
        tooltip_border = tk.Frame(tooltip_outer, background=TOOLTIP_BORDER, padx=2, pady=2)
        tooltip_border.pack(fill="both", expand=True)
        tooltip_inner = tk.Frame(tooltip_border, background=TOOLTIP_BG, padx=8, pady=4)
        tooltip_inner.pack(fill="both", expand=True)
        tk.Label(
            tooltip_inner, textvariable=self.detail, anchor="w", justify="left",
            background=TOOLTIP_BG, foreground=TEXT, font=(self.font_family, 9),
            wraplength=545,
        ).pack(fill="x")
        ttk.Label(panel, textvariable=self.status, wraplength=390).pack(side="bottom", fill="x", pady=(3, 0))
        controls = ttk.Frame(panel)
        controls.pack(side="bottom", fill="x", pady=(6, 0))
        ttk.Button(controls, text="Item Icons…", command=self.choose_icons).pack(side="left")
        ttk.Button(controls, text="Client JAR…", command=self.choose_client).pack(side="left", padx=5)
        self.clear_button = ttk.Button(controls, text="Clear Inventory", command=self.clear_all, state="disabled")
        if self.can_clear:
            self.clear_button.pack(side="left")
        if self.offline:
            ttk.Button(controls, text="Refresh", command=self.poll).pack(side="left")
        ttk.Button(controls, text="Close", command=self.close).pack(side="right")
        viewport = ttk.Frame(panel)
        viewport.pack(fill="both", expand=True, pady=(6, 4))
        viewport.columnconfigure(0, weight=1)
        viewport.rowconfigure(0, weight=1)
        self.canvas = tk.Canvas(viewport, width=604, height=canvas_h, scrollregion=(0, 0, 604, canvas_h),
                                background=FACE, highlightthickness=0)
        self.canvas.grid(row=0, column=0, sticky="nsew")
        vertical = ttk.Scrollbar(viewport, orient="vertical", command=self.canvas.yview)
        horizontal = ttk.Scrollbar(viewport, orient="horizontal", command=self.canvas.xview)
        vertical.grid(row=0, column=1, sticky="ns")
        horizontal.grid(row=1, column=0, sticky="ew")
        self.canvas.configure(xscrollcommand=horizontal.set, yscrollcommand=vertical.set)
        self.build_cells()
        if self.writable and edit_item:
            def studio_menu(event):
                slot = self.slots.get(self.hit(event.x,event.y))
                if not slot or not self.snapshot or self.move_task:
                    return
                revision = self.snapshot.revision
                menu = tk.Menu(self.window,tearoff=False)
                menu.add_command(label="Edit in Item Studio...",command=lambda: edit_item(player,slot,revision))
                try:
                    menu.tk_popup(event.x_root,event.y_root)
                finally:
                    menu.destroy()
            self.canvas.bind("<Button-3>",studio_menu)
        self.canvas.bind("<Motion>", self.hover)
        self.canvas.bind("<Leave>", self.leave_canvas)
        self.canvas.bind("<ButtonPress-1>", self.begin_drag)
        self.canvas.bind("<B1-Motion>", self.drag_item)
        self.canvas.bind("<ButtonRelease-1>", self.drop)
        self.poll()

    def draw_equipment_silhouette(self, slot_index: int, x: int, y: int) -> None:
        """Draw the real Minecraft empty-slot silhouette sprite underneath items."""
        cx = x + CELL // 2
        cy = y + CELL // 2
        sprite_names = {39: "helmet", 38: "chestplate", 37: "leggings", 36: "boots", 40: "shield"}
        sprite_name = sprite_names.get(slot_index)
        if sprite_name is not None:
            sprite = load_slot_silhouette(sprite_name, game_directory=self.game_directory)
            if sprite is not None:
                photo = ImageTk.PhotoImage(sprite, master=self.window)
                self.silhouette_photos.append(photo)
                self.canvas.create_image(cx, cy, image=photo, tags="items")
                return

        s = INV_SILHOUETTE
        if slot_index == 39:  # Helmet
            self.canvas.create_rectangle(cx - 11, cy - 9, cx + 11, cy + 5, fill=s, outline="", tags="items")
            self.canvas.create_rectangle(cx - 7, cy - 12, cx + 7, cy - 9, fill=s, outline="", tags="items")
            self.canvas.create_rectangle(cx - 5, cy - 1, cx + 5, cy + 7, fill=INV_SLOT_BG, outline="", tags="items")
        elif slot_index == 38:  # Chestplate
            self.canvas.create_rectangle(cx - 13, cy - 10, cx + 13, cy - 2, fill=s, outline="", tags="items")
            self.canvas.create_rectangle(cx - 8, cy - 10, cx + 8, cy + 11, fill=s, outline="", tags="items")
            self.canvas.create_rectangle(cx - 4, cy - 10, cx + 4, cy - 6, fill=INV_SLOT_BG, outline="", tags="items")
        elif slot_index == 37:  # Leggings
            self.canvas.create_rectangle(cx - 9, cy - 11, cx + 9, cy - 3, fill=s, outline="", tags="items")
            self.canvas.create_rectangle(cx - 9, cy - 4, cx - 2, cy + 11, fill=s, outline="", tags="items")
            self.canvas.create_rectangle(cx + 2, cy - 4, cx + 9, cy + 11, fill=s, outline="", tags="items")
        elif slot_index == 36:  # Boots
            self.canvas.create_rectangle(cx - 10, cy - 5, cx - 2, cy + 10, fill=s, outline="", tags="items")
            self.canvas.create_rectangle(cx - 12, cy + 4, cx - 2, cy + 10, fill=s, outline="", tags="items")
            self.canvas.create_rectangle(cx + 2, cy - 5, cx + 10, cy + 10, fill=s, outline="", tags="items")
            self.canvas.create_rectangle(cx + 2, cy + 4, cx + 12, cy + 10, fill=s, outline="", tags="items")
        elif slot_index == 40:  # Shield / Off-hand
            self.canvas.create_rectangle(cx - 9, cy - 12, cx + 9, cy + 5, fill=s, outline="", tags="items")
            self.canvas.create_rectangle(cx - 6, cy + 5, cx + 6, cy + 9, fill=s, outline="", tags="items")
            self.canvas.create_rectangle(cx - 3, cy + 9, cx + 3, cy + 12, fill=s, outline="", tags="items")
            self.canvas.create_rectangle(cx - 5, cy - 7, cx + 5, cy + 2, fill=INV_SLOT_BG, outline="", tags="items")

    def build_cells(self) -> None:
        w = int(self.canvas["width"])
        h = int(self.canvas["height"])
        # Classic vanilla Minecraft #C6C6C6 container panel with pixel-beveled border
        self.canvas.create_rectangle(0, 0, w - 1, h - 1, fill="#000000", outline="#000000")
        self.canvas.create_rectangle(2, 2, w - 3, h - 3, fill=INV_BG, outline="")
        # Outer white top/left bevel and dark gray bottom/right bevel
        for i in range(2, 6):
            self.canvas.create_line(2, i, w - 3 - (i - 2), i, fill=INV_BORDER_LIGHT)
            self.canvas.create_line(i, 2, i, h - 3 - (i - 2), fill=INV_BORDER_LIGHT)
            self.canvas.create_line(2 + (i - 2), h - 1 - i, w - 3, h - 1 - i, fill=INV_BORDER_DARK)
            self.canvas.create_line(w - 1 - i, 2 + (i - 2), w - 1 - i, h - 3, fill=INV_BORDER_DARK)

        label_font = (self.font_family, 10)
        for label, x, y in (("Inventory", 16, 10), ("Hotbar", 16, 173), ("Equipment", 472, 10)):
            self.canvas.create_text(x, y, text=label, anchor="nw", fill=INV_TEXT, font=label_font)
        for index in range(36):
            self.cells[index] = (16 + index % 9 * STEP, 194 if index < 9 else 30 + (index // 9 - 1) * STEP)
        for row, (index, label) in enumerate(((39, "Head"), (38, "Chest"), (37, "Legs"), (36, "Feet"), (40, "Off hand"))):
            x, y = 472, 30 + row * STEP
            self.cells[index] = (x, y)
            self.canvas.create_text(x + CELL + 8, y + CELL // 2, text=label, anchor="w", fill=INV_TEXT, font=(self.font_family, 9))
        for index, (x, y) in self.cells.items():
            # Authentic Minecraft 3D recessed slot: #8B8B8B interior, #373737 top/left, #FFFFFF bottom/right
            self.canvas.create_rectangle(x, y, x + CELL, y + CELL, fill=INV_SLOT_BG, outline="")
            self.canvas.create_line(x, y, x + CELL - 1, y, fill=INV_SLOT_SHADOW, width=2)
            self.canvas.create_line(x, y, x, y + CELL - 1, fill=INV_SLOT_SHADOW, width=2)
            self.canvas.create_line(x + 2, y + CELL - 1, x + CELL, y + CELL - 1, fill=INV_SLOT_LIGHT, width=2)
            self.canvas.create_line(x + CELL - 1, y + 2, x + CELL - 1, y + CELL, fill=INV_SLOT_LIGHT, width=2)
            # Neutral corner pixels matching vanilla slots
            self.canvas.create_rectangle(x + CELL - 2, y, x + CELL, y + 2, fill=INV_SLOT_BG, outline="")
            self.canvas.create_rectangle(x, y + CELL - 2, x + 2, y + CELL, fill=INV_SLOT_BG, outline="")
        if self.trash:
            left, top, right, bottom = TRASH_BOUNDS
            self.canvas.create_rectangle(left, top, right, bottom, fill="#8B7272", outline=INV_SLOT_SHADOW, width=2, tags="trash")
            self.canvas.create_line(left + 2, bottom - 1, right, bottom - 1, fill=INV_SLOT_LIGHT, width=2)
            self.canvas.create_line(right - 1, top + 2, right - 1, bottom, fill=INV_SLOT_LIGHT, width=2)
            self.canvas.create_rectangle(left + 11, top + 12, left + 22, top + 24, outline="#AA0000", width=2)
            self.canvas.create_line(left + 9, top + 10, left + 24, top + 10, fill="#AA0000", width=2)
            self.canvas.create_line(left + 15, top + 7, left + 19, top + 7, fill="#AA0000", width=2)
            self.canvas.create_text(left + 32, (top + bottom) // 2, text="Trash · Delete",
                                    anchor="w", fill="#3F1414", font=(self.font_family, 8, "bold"))

    def leave_canvas(self, _event: tk.Event) -> None:
        self.canvas.delete("hover")
        self.detail.set("")

    def hit_trash(self, x: int, y: int) -> bool:
        left, top, right, bottom = TRASH_BOUNDS
        return self.trash and left <= x < right and top <= y < bottom

    def hit(self, x: int, y: int) -> int | None:
        return next((index for index, (left, top) in self.cells.items()
                     if left <= x < left + CELL and top <= y < top + CELL), None)

    def hover(self, event: tk.Event) -> None:
        self.canvas.delete("hover")
        x, y = self.canvas.canvasx(event.x), self.canvas.canvasy(event.y)
        if self.hit_trash(x, y):
            left, top, right, bottom = TRASH_BOUNDS
            self.canvas.create_rectangle(left + 2, top + 2, right - 2, bottom - 2,
                                         outline="#FF5555", width=2, tags="hover")
            self.detail.set("Drop a stack here to permanently delete it.")
            return
        index = self.hit(x, y)
        if index is not None:
            left, top = self.cells[index]
            self.canvas.create_rectangle(left + 2, top + 2, left + CELL - 2, top + CELL - 2,
                                         outline="#FFFFFF", width=2, tags="hover")
        slot = self.slots.get(index)
        if slot is None:
            self.detail.set("")
            return
        name = slot.name or slot.item
        self.detail.set(sanitize_minecraft_text(f"{name}  *  ×{slot.amount}  *  {slot.section} {slot.slot}"))

    def paint(self) -> None:
        self.canvas.delete("items")
        self.silhouette_photos.clear()
        for index in range(36, 41):
            if index not in self.slots and index in self.cells:
                x, y = self.cells[index]
                self.draw_equipment_silhouette(index, x, y)
        count_font = (self.font_family, 10, "bold")
        for index, slot in self.slots.items():
            left, top = self.cells[index]
            image = self.icons.get(slot.item)
            if image is not None:
                self.canvas.create_image(left + CELL // 2, top + CELL // 2, image=image, tags="items")
            else:
                kind = slot.item.split(":", 1)[-1]
                initials = "".join(part[:1] for part in kind.split("_") if part)[:3].upper()
                self.canvas.create_rectangle(left + 8, top + 8, left + CELL - 8, top + CELL - 8,
                                             fill="#d2d9bf", outline="#394739", width=2, tags="items")
                self.canvas.create_text(left + CELL // 2, top + CELL // 2, text=initials or "–",
                                        fill="#354333", font=count_font, tags="items")
            if slot.amount > 1:
                self.canvas.create_text(left + CELL - 2, top + CELL - 1, text=str(slot.amount),
                                        anchor="se", fill="#3F3F3F", font=count_font, tags="items")
                self.canvas.create_text(left + CELL - 4, top + CELL - 3, text=str(slot.amount),
                                        anchor="se", fill="#FFFFFF", font=count_font, tags="items")
        self.canvas.tag_raise("hover")
        self.load_icons()

    def choose_icons(self) -> None:
        folder = filedialog.askdirectory(title="Choose your Minecraft item icon export", parent=self.window)
        if folder:
            self.use_artwork(Path(folder))

    def choose_client(self) -> None:
        path = filedialog.askopenfilename(title="Choose your Minecraft client JAR", filetypes=(("Client archives", "*.jar *.zip"),),
                                         parent=self.window)
        if path:
            self.use_artwork(Path(path))

    def use_artwork(self, path: Path) -> None:
        self.keep_exports(path)
        self.artwork = ItemIcons(self.game_directory, self.version, path)
        self.icons.clear()
        self.paint()

    def load_icons(self) -> None:
        if self.icon_task is not None:
            return
        needed = tuple(dict.fromkeys(slot.item for slot in self.slots.values() if slot.item not in self.icons))
        if needed:
            source = self.artwork
            self.icon_task = self.io.submit(source.load, needed)
            when_finished(self.window, self.icon_task, lambda task: self.finish_icons(source, task))

    def finish_icons(self, source: ItemIcons, task: Future[dict[str, Image.Image | None]]) -> None:
        self.icon_task = None
        if source is not self.artwork:
            self.load_icons()
            return
        for item, image in task.result().items():
            self.icons[item] = ImageTk.PhotoImage(image, master=self.window) if image is not None else None
        visible = {slot.item for slot in self.slots.values()}
        for item in list(self.icons):
            if len(self.icons) <= 256:
                break
            if item not in visible:
                del self.icons[item]
        self.paint()

    def schedule(self) -> None:
        if not self.offline and self.poll_timer is None:
            self.poll_timer = self.window.after(POLL_MS, self.poll)

    def poll(self) -> None:
        self.poll_timer = None
        if self.poll_task is not None or self.move_task is not None:
            self.schedule()
            return
        generation = self.generation
        fetch = fetch_offline_inventory if self.offline else fetch_inventory
        self.poll_task = self.io.submit(fetch, self.connection, self.player.uuid)
        when_finished(self.window, self.poll_task, lambda task: self.finish_poll(generation, task))

    def finish_poll(self, generation: int, task: Future[InventorySnapshot]) -> None:
        self.poll_task = None
        if generation == self.generation and self.move_task is None:
            previous = self.snapshot
            try:
                self.apply_snapshot(task.result())
                if previous is None:
                    if self.offline:
                        self.status.set("Saved inventory · Read only")
                    elif self.writable:
                        self.status.set("Live inventory. Drag an item to move or swap it.")
                    else:
                        self.status.set("Live inventory · Read only")
            except (BridgeError, SSHError) as error:
                self.snapshot = None
                self.status.set(str(error))
                if isinstance(error, BridgeError) and error.status == 404:
                    self.slots.clear()
                    self.paint()
        self.clear_controls()
        self.schedule()

    def apply_snapshot(self, snapshot: InventorySnapshot) -> None:
        changed = self.snapshot != snapshot
        self.snapshot = snapshot
        if changed:
            self.slots = {slot.index: slot for slot in snapshot.slots}
            self.paint()

    def begin_drag(self, event: tk.Event) -> None:
        self.drag = None
        index = self.hit(self.canvas.canvasx(event.x), self.canvas.canvasy(event.y))
        if (self.writable and self.snapshot is not None and self.snapshot.revision is not None
                and self.move_task is None and index in self.slots):
            self.drag = index, self.snapshot.revision

    def drag_item(self, event: tk.Event) -> None:
        if self.drag is None:
            return
        x, y = self.canvas.canvasx(event.x), self.canvas.canvasy(event.y)
        self.canvas.delete("drag")
        if self.trash:
            self.canvas.itemconfigure("trash", fill="#B83B3B" if self.hit_trash(x, y) else "#8B7272")
        index, revision = self.drag
        if self.snapshot is not None and self.snapshot.revision == revision and index in self.slots:
            icon = self.icons.get(self.slots[index].item)
            if icon is not None:
                self.canvas.create_image(x, y, image=icon, tags="drag")
            else:
                self.canvas.create_rectangle(x - 14, y - 14, x + 14, y + 14,
                                             outline="#FFFF55", width=2, tags="drag")

    def drop(self, event: tk.Event) -> None:
        self.canvas.delete("drag")
        if self.trash:
            self.canvas.itemconfigure("trash", fill="#8B7272")
        drag, self.drag = self.drag, None
        x, y = self.canvas.canvasx(event.x), self.canvas.canvasy(event.y)
        trash = self.hit_trash(x, y)
        target = self.hit(x, y)
        if drag is None or (not trash and (target is None or target == drag[0])):
            return
        source, revision = drag
        if self.snapshot is None or self.snapshot.revision != revision:
            self.status.set("The inventory changed. Select the item again.")
            return
        self.generation += 1
        if trash:
            self.status.set("Deleting stack…")
            self.move_task = self.io.submit(trash_inventory, self.connection, self.player.uuid, revision, source)
        else:
            self.status.set("Moving item…")
            self.move_task = self.io.submit(move_inventory, self.connection, self.player.uuid, revision, source, target)
        self.clear_controls()
        message = "Stack deleted." if trash else "Item moved."
        when_finished(self.window, self.move_task, lambda task: self.finish_write(message, task))

    def clear_controls(self) -> None:
        ready = self.can_clear and self.move_task is None and self.snapshot and self.snapshot.revision and self.slots
        self.clear_button.configure(state="normal" if ready else "disabled")

    def clear_all(self) -> None:
        snapshot = self.snapshot
        if not self.can_clear or self.move_task is not None or not snapshot or not snapshot.revision or not self.slots:
            return
        if not confirm_reset(self.window, "Delete all items and equipment in this inventory?"):
            return
        if not self.snapshot or self.snapshot.revision != snapshot.revision or self.move_task is not None:
            self.status.set("The inventory changed. Review it before clearing again.")
            return
        self.generation += 1
        self.drag = None
        self.canvas.delete("drag")
        self.status.set("Clearing inventory…")
        self.move_task = self.io.submit(clear_inventory, self.connection, self.player.uuid, snapshot.revision)
        self.clear_controls()
        when_finished(self.window, self.move_task, lambda task: self.finish_write("Inventory cleared.", task))

    def finish_write(self, message: str, task: Future[InventorySnapshot]) -> None:
        self.move_task = None
        try:
            self.apply_snapshot(task.result())
            self.status.set(message)
        except (BridgeError, SSHError) as error:
            self.snapshot = None
            self.status.set(str(error))
        self.clear_controls()
        self.schedule()

    def close(self) -> None:
        if self.poll_timer is not None:
            self.window.after_cancel(self.poll_timer)
        if self.move_task is not None:
            self.move_task.cancel()
        self.window.destroy()
