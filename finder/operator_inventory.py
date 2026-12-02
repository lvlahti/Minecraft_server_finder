"""A live, Windows-style editor for a single online player's inventory."""

from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, ttk

from PIL import Image, ImageTk

from .item_icons import ItemIcons
from .minecraft_window import when_finished
from .operator_bridge import BridgeConnection, BridgeError, InventorySlot, InventorySnapshot, OperatorPlayer, fetch_inventory, move_inventory
from .operator_ssh import SSHError

CELL = 44
GAP = 4
STEP = CELL + GAP
POLL_MS = 1000


class InventoryWindow:
    def __init__(self, parent: tk.Misc, io: ThreadPoolExecutor, connection: BridgeConnection, player: OperatorPlayer,
                 *, writable: bool, game_directory: Path, version: str, exports: Path | None,
                 keep_exports: Callable[[Path], None]) -> None:
        self.io = io
        self.connection = connection
        self.player = player
        self.writable = writable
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
        self.window.title(f"Inventory — {player.name}")
        self.window.transient(parent)
        self.window.resizable(False, False)
        self.window.protocol("WM_DELETE_WINDOW", self.close)
        self.window.bind("<Escape>", lambda _event: self.close())
        self.detail = tk.StringVar(self.window)
        self.status = tk.StringVar(self.window, value="Reading inventory…")
        panel = ttk.Frame(self.window, padding=10)
        panel.pack(fill="both", expand=True)
        ttk.Label(panel, text=player.name, style="Section.TLabel").pack(anchor="w")
        self.canvas = tk.Canvas(panel, width=566, height=260, background="#c8cdce", highlightthickness=0)
        self.canvas.pack(pady=(6, 2))
        ttk.Label(panel, textvariable=self.detail, wraplength=545, width=70).pack(fill="x")
        ttk.Label(panel, textvariable=self.status, wraplength=545, width=70).pack(fill="x", pady=(3, 0))
        controls = ttk.Frame(panel)
        controls.pack(fill="x", pady=(8, 0))
        ttk.Button(controls, text="Item Icons…", command=self.choose_icons).pack(side="left")
        ttk.Button(controls, text="Client JAR…", command=self.choose_client).pack(side="left", padx=5)
        ttk.Button(controls, text="Close", command=self.close).pack(side="right")
        self.build_cells()
        self.canvas.bind("<Motion>", self.hover)
        self.canvas.bind("<Leave>", lambda _event: self.detail.set(""))
        self.canvas.bind("<ButtonPress-1>", self.begin_drag)
        self.canvas.bind("<B1-Motion>", self.drag_item)
        self.canvas.bind("<ButtonRelease-1>", self.drop)
        self.poll()

    def build_cells(self) -> None:
        for label, x, y in (("Inventory", 8, 5), ("Hotbar", 8, 166), ("Equipment", 464, 5)):
            self.canvas.create_text(x, y, text=label, anchor="nw", fill="#183967")
        for index in range(36):
            self.cells[index] = (8 + index % 9 * STEP, 184 if index < 9 else 22 + (index // 9 - 1) * STEP)
        for row, (index, label) in enumerate(((39, "Head"), (38, "Chest"), (37, "Legs"), (36, "Feet"), (40, "Off hand"))):
            x, y = 464, 22 + row * STEP
            self.cells[index] = (x, y)
            self.canvas.create_text(x + CELL + 5, y + CELL // 2, text=label, anchor="w", fill="#17252a")
        for x, y in self.cells.values():
            self.canvas.create_rectangle(x, y, x + CELL, y + CELL, fill="#e0e5e6", outline="#7c8689")
            self.canvas.create_line(x + 1, y + CELL - 1, x + CELL - 1, y + CELL - 1, x + CELL - 1, y + 1, fill="white")

    def hit(self, x: int, y: int) -> int | None:
        return next((index for index, (left, top) in self.cells.items()
                     if left <= x < left + CELL and top <= y < top + CELL), None)

    def hover(self, event: tk.Event) -> None:
        slot = self.slots.get(self.hit(event.x, event.y))
        if slot is None:
            self.detail.set("")
            return
        name = slot.name or slot.item
        self.detail.set(f"{name}  ·  ×{slot.amount}  ·  {slot.section} {slot.slot}")

    def paint(self) -> None:
        self.canvas.delete("items")
        for index, slot in self.slots.items():
            left, top = self.cells[index]
            image = self.icons.get(slot.item)
            if image is not None:
                self.canvas.create_image(left + CELL // 2, top + CELL // 2, image=image, tags="items")
            else:
                self.canvas.create_text(left + CELL // 2, top + CELL // 2, text="?", fill="#40565a", tags="items")
            if slot.amount > 1:
                self.canvas.create_text(left + CELL - 4, top + CELL - 3, text=str(slot.amount),
                                        anchor="se", fill="#17252a", tags="items")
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
        if self.poll_timer is None:
            self.poll_timer = self.window.after(POLL_MS, self.poll)

    def poll(self) -> None:
        self.poll_timer = None
        if self.poll_task is not None or self.move_task is not None:
            self.schedule()
            return
        generation = self.generation
        self.poll_task = self.io.submit(fetch_inventory, self.connection, self.player.uuid)
        when_finished(self.window, self.poll_task, lambda task: self.finish_poll(generation, task))

    def finish_poll(self, generation: int, task: Future[InventorySnapshot]) -> None:
        self.poll_task = None
        if generation == self.generation and self.move_task is None:
            previous = self.snapshot
            try:
                self.apply_snapshot(task.result())
                if previous is None:
                    self.status.set("Live inventory. Drag an item to move or swap it." if self.writable else "Live inventory · Read only")
            except (BridgeError, SSHError) as error:
                self.snapshot = None
                self.status.set(str(error))
                if isinstance(error, BridgeError) and error.status == 404:
                    self.slots.clear()
                    self.paint()
        self.schedule()

    def apply_snapshot(self, snapshot: InventorySnapshot) -> None:
        changed = self.snapshot != snapshot
        self.snapshot = snapshot
        if changed:
            self.slots = {slot.index: slot for slot in snapshot.slots}
            self.paint()

    def begin_drag(self, event: tk.Event) -> None:
        index = self.hit(event.x, event.y)
        if (self.writable and self.snapshot is not None and self.snapshot.revision is not None
                and self.move_task is None and index in self.slots):
            self.drag = index, self.snapshot.revision

    def drag_item(self, event: tk.Event) -> None:
        if self.drag is None:
            return
        self.canvas.delete("drag")
        index, revision = self.drag
        if self.snapshot is not None and self.snapshot.revision == revision and index in self.slots:
            icon = self.icons.get(self.slots[index].item)
            if icon is not None:
                self.canvas.create_image(event.x, event.y, image=icon, tags="drag")
            else:
                self.canvas.create_rectangle(event.x - 14, event.y - 14, event.x + 14, event.y + 14,
                                             outline="#183967", width=2, tags="drag")

    def drop(self, event: tk.Event) -> None:
        self.canvas.delete("drag")
        drag, self.drag = self.drag, None
        target = self.hit(event.x, event.y)
        if drag is None or target is None or target == drag[0]:
            return
        source, revision = drag
        if self.snapshot is None or self.snapshot.revision != revision:
            self.status.set("The inventory changed. Select the item again.")
            return
        self.generation += 1
        self.status.set("Moving item…")
        self.move_task = self.io.submit(move_inventory, self.connection, self.player.uuid, revision, source, target)
        when_finished(self.window, self.move_task, self.finish_move)

    def finish_move(self, task: Future[InventorySnapshot]) -> None:
        self.move_task = None
        try:
            self.apply_snapshot(task.result())
            self.status.set("Item moved.")
        except (BridgeError, SSHError) as error:
            self.snapshot = None
            self.status.set(str(error))
        self.schedule()

    def close(self) -> None:
        if self.poll_timer is not None:
            self.window.after_cancel(self.poll_timer)
        if self.move_task is not None:
            self.move_task.cancel()
        self.window.destroy()
