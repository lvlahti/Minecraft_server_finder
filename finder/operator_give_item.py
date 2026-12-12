"""GiveItem dialog with live Minecraft item search and unlimited custom enchantments."""

from __future__ import annotations

from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path
import tkinter as tk
from tkinter import ttk
from zipfile import BadZipFile, ZipFile

from PIL import Image, ImageTk

from .item_icons import ItemIcons
from .mc_assets import discover_minecraft_archives
from .minecraft_window import when_finished
from .operator_bridge import give_item_options
from .operator_effects import EffectsDialog
from .theme import FACE, GOLD, ROW_ALT, resolve_font_family

FALLBACK_ITEMS: tuple[str, ...] = (
    "minecraft:apple",
    "minecraft:beacon",
    "minecraft:bedrock",
    "minecraft:bow",
    "minecraft:bread",
    "minecraft:chest",
    "minecraft:cobblestone",
    "minecraft:compass",
    "minecraft:cooked_beef",
    "minecraft:crafting_table",
    "minecraft:crossbow",
    "minecraft:diamond",
    "minecraft:diamond_axe",
    "minecraft:diamond_boots",
    "minecraft:diamond_chestplate",
    "minecraft:diamond_helmet",
    "minecraft:diamond_hoe",
    "minecraft:diamond_leggings",
    "minecraft:diamond_pickaxe",
    "minecraft:diamond_shovel",
    "minecraft:diamond_sword",
    "minecraft:dirt",
    "minecraft:elytra",
    "minecraft:emerald",
    "minecraft:enchanted_book",
    "minecraft:enchanted_golden_apple",
    "minecraft:ender_chest",
    "minecraft:ender_pearl",
    "minecraft:experience_bottle",
    "minecraft:feather",
    "minecraft:firework_rocket",
    "minecraft:fishing_rod",
    "minecraft:flint_and_steel",
    "minecraft:furnace",
    "minecraft:golden_apple",
    "minecraft:golden_carrot",
    "minecraft:grass_block",
    "minecraft:iron_axe",
    "minecraft:iron_bars",
    "minecraft:iron_boots",
    "minecraft:iron_chestplate",
    "minecraft:iron_helmet",
    "minecraft:iron_ingot",
    "minecraft:iron_leggings",
    "minecraft:iron_pickaxe",
    "minecraft:iron_sword",
    "minecraft:mace",
    "minecraft:nether_star",
    "minecraft:netherite_axe",
    "minecraft:netherite_boots",
    "minecraft:netherite_chestplate",
    "minecraft:netherite_helmet",
    "minecraft:netherite_ingot",
    "minecraft:netherite_leggings",
    "minecraft:netherite_pickaxe",
    "minecraft:netherite_sword",
    "minecraft:oak_log",
    "minecraft:oak_planks",
    "minecraft:obsidian",
    "minecraft:shield",
    "minecraft:shulker_box",
    "minecraft:spyglass",
    "minecraft:stick",
    "minecraft:stone",
    "minecraft:tnt",
    "minecraft:torch",
    "minecraft:totem_of_undying",
    "minecraft:trident",
    "minecraft:water_bucket",
    "minecraft:wind_charge",
)

MINECRAFT_ENCHANTMENTS: tuple[tuple[str, str], ...] = (
    ("minecraft:sharpness", "Sharpness"),
    ("minecraft:smite", "Smite"),
    ("minecraft:bane_of_arthropods", "Bane of Arthropods"),
    ("minecraft:knockback", "Knockback"),
    ("minecraft:fire_aspect", "Fire Aspect"),
    ("minecraft:looting", "Looting"),
    ("minecraft:sweeping_edge", "Sweeping Edge"),
    ("minecraft:efficiency", "Efficiency"),
    ("minecraft:silk_touch", "Silk Touch"),
    ("minecraft:unbreaking", "Unbreaking"),
    ("minecraft:fortune", "Fortune"),
    ("minecraft:power", "Power"),
    ("minecraft:punch", "Punch"),
    ("minecraft:flame", "Flame"),
    ("minecraft:infinity", "Infinity"),
    ("minecraft:luck_of_the_sea", "Luck of the Sea"),
    ("minecraft:lure", "Lure"),
    ("minecraft:loyalty", "Loyalty"),
    ("minecraft:impaling", "Impaling"),
    ("minecraft:riptide", "Riptide"),
    ("minecraft:channeling", "Channeling"),
    ("minecraft:multishot", "Multishot"),
    ("minecraft:quick_charge", "Quick Charge"),
    ("minecraft:piercing", "Piercing"),
    ("minecraft:mending", "Mending"),
    ("minecraft:protection", "Protection"),
    ("minecraft:fire_protection", "Fire Protection"),
    ("minecraft:feather_falling", "Feather Falling"),
    ("minecraft:blast_protection", "Blast Protection"),
    ("minecraft:projectile_protection", "Projectile Protection"),
    ("minecraft:respiration", "Respiration"),
    ("minecraft:aqua_affinity", "Aqua Affinity"),
    ("minecraft:thorns", "Thorns"),
    ("minecraft:depth_strider", "Depth Strider"),
    ("minecraft:frost_walker", "Frost Walker"),
    ("minecraft:soul_speed", "Soul Speed"),
    ("minecraft:swift_sneak", "Swift Sneak"),
    ("minecraft:density", "Density"),
    ("minecraft:breach", "Breach"),
    ("minecraft:wind_burst", "Wind Burst"),
    ("minecraft:binding_curse", "Curse of Binding"),
    ("minecraft:vanishing_curse", "Curse of Vanishing"),
)

_ENCHANT_LABELS = {key: label for key, label in MINECRAFT_ENCHANTMENTS}
_ITEM_CATALOG_CACHE: dict[str, tuple[str, ...]] = {}


def display_item_name(item_id: str) -> str:
    """Convert minecraft:diamond_sword -> Diamond Sword."""
    name = item_id.split(":", 1)[-1].replace("/", " ")
    return " ".join(part.upper() if part == "tnt" else part.capitalize() for part in name.split("_") if part)


def discover_minecraft_items(game_directory: Path | None = None) -> tuple[str, ...]:
    """Build the full catalog of Minecraft item IDs from installed client JARs."""
    cache_key = str(game_directory or "")
    if cache_key in _ITEM_CATALOG_CACHE:
        return _ITEM_CATALOG_CACHE[cache_key]

    found: set[str] = set()
    for archive in discover_minecraft_archives(game_directory):
        if archive.suffix.lower() != ".jar":
            continue
        try:
            with ZipFile(archive) as zf:
                for entry in zf.namelist():
                    if entry.startswith("assets/minecraft/items/") and entry.endswith(".json"):
                        stem = entry.removeprefix("assets/minecraft/items/").removesuffix(".json")
                        if stem and "/" not in stem:
                            found.add(f"minecraft:{stem}")
                    elif entry.startswith("assets/minecraft/models/item/") and entry.endswith(".json"):
                        stem = entry.removeprefix("assets/minecraft/models/item/").removesuffix(".json")
                        if stem and "/" not in stem and not stem.endswith("_blocking"):
                            found.add(f"minecraft:{stem}")
                if len(found) >= 200:
                    break
        except (OSError, BadZipFile, RuntimeError):
            continue

    if not found:
        found.update(FALLBACK_ITEMS)
    catalog = tuple(sorted(found))
    _ITEM_CATALOG_CACHE[cache_key] = catalog
    return catalog


class GiveItemDialog:
    def __init__(
        self,
        parent: tk.Misc,
        io: ThreadPoolExecutor,
        target_label: str,
        game_directory: Path,
        version: str,
        exports: Path | None,
        on_submit: Callable[[dict], bool],
        *,
        connection=None,
        managed_items: bool = False,
        item_customization: bool = False,
    ) -> None:
        self.io = io
        self.on_submit = on_submit
        self.closed = False
        self.artwork = ItemIcons(game_directory, version, exports)
        self.catalog = discover_minecraft_items(game_directory)
        self.filtered: tuple[str, ...] = self.catalog
        self.selected_item = "minecraft:diamond_sword" if "minecraft:diamond_sword" in self.catalog else self.catalog[0]
        self.enchantments: dict[str, int] = {}
        self.effects: dict[str, dict] = {}
        self.item_name = tk.StringVar(parent)
        self.hit_limit = tk.StringVar(parent)
        self.effect_trigger = tk.StringVar(parent, value="On consume")
        self.ttl_mode = tk.StringVar(parent, value="Unlimited")
        self.ttl_minutes = tk.StringVar(parent, value="5")
        self.row_photos: dict[str, ImageTk.PhotoImage] = {}
        self.preview_photo: ImageTk.PhotoImage | None = None
        self.icon_task: Future[dict[str, Image.Image | None]] | None = None
        self.icon_gen = 0

        self.window = tk.Toplevel(parent)
        self.window.withdraw()
        self.window.configure(background=FACE)
        self.window.title(f"GiveItem — {target_label}")
        self.window.transient(parent)
        self.window.minsize(760, 510)
        self.window.protocol("WM_DELETE_WINDOW", self.close)
        self.window.bind("<Escape>", lambda _event: self.close())

        font_family = resolve_font_family(self.window)
        self.item_search = tk.StringVar(self.window)
        self.custom_item = tk.StringVar(self.window, value=self.selected_item)
        self.amount = tk.StringVar(self.window, value="1")
        self.enchant_search = tk.StringVar(self.window)
        self.enchant_choice = tk.StringVar(self.window, value="Sharpness (minecraft:sharpness)")
        self.enchant_level = tk.StringVar(self.window, value="1")
        self.preview_title = tk.StringVar(self.window, value=display_item_name(self.selected_item))
        self.status = tk.StringVar(self.window, value=f"Ready to give item to {target_label}.")

        panel = ttk.Frame(self.window, padding=10)
        panel.pack(fill="both", expand=True)
        panel.columnconfigure(0, weight=3)
        panel.columnconfigure(1, weight=2)
        panel.rowconfigure(1, weight=1)

        ttk.Label(panel, text=f"Give Item -> {target_label}", style="Section.TLabel").grid(
            row=0, column=0, columnspan=2, sticky="w", pady=(0, 6)
        )

        # Left pane: Item search + scrollable icon list + preview + amount
        left = ttk.LabelFrame(panel, text="Choose Minecraft item", padding=8)
        left.grid(row=1, column=0, sticky="nsew", padx=(0, 8))
        left.columnconfigure(0, weight=1)
        left.rowconfigure(1, weight=1)

        search_row = ttk.Frame(left)
        search_row.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 6))
        ttk.Label(search_row, text="Search item").pack(side="left", padx=(0, 6))
        self.search_entry = ttk.Entry(search_row, textvariable=self.item_search)
        self.search_entry.pack(side="left", fill="x", expand=True)

        style = ttk.Style(self.window)
        style.configure("GiveItem.Treeview", rowheight=26)
        self.item_table = ttk.Treeview(
            left, style="GiveItem.Treeview", columns=("id",), show=("tree", "headings"), selectmode="browse", height=12
        )
        self.item_table.heading("#0", text="Item")
        self.item_table.heading("id", text="Minecraft ID")
        self.item_table.column("#0", width=215, minwidth=150, stretch=True)
        self.item_table.column("id", width=185, minwidth=120, stretch=True)
        self.item_table.tag_configure("alternate", background=ROW_ALT)
        self.item_table.grid(row=1, column=0, sticky="nsew")
        item_scroll = ttk.Scrollbar(left, command=self.item_table.yview)
        item_scroll.grid(row=1, column=1, sticky="ns")
        self.item_table.configure(yscrollcommand=item_scroll.set)
        self.item_table.bind("<<TreeviewSelect>>", self.on_item_select)

        preview = ttk.Frame(left)
        preview.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(8, 0))
        preview.columnconfigure(1, weight=1)
        icon_slot = tk.Frame(preview, width=44, height=44)
        icon_slot.grid(row=0, column=0, rowspan=2, padx=(0, 8), sticky="w")
        icon_slot.pack_propagate(False)
        self.preview_icon = tk.Label(icon_slot, background="#8B8B8B", relief="sunken", borderwidth=2)
        self.preview_icon.pack(fill="both", expand=True)
        ttk.Label(preview, textvariable=self.preview_title, style="Section.TLabel").grid(row=0, column=1, sticky="w")
        id_row = ttk.Frame(preview)
        id_row.grid(row=1, column=1, sticky="ew", pady=(2, 0))
        id_row.columnconfigure(0, weight=1)
        ttk.Entry(id_row, textvariable=self.custom_item).grid(row=0, column=0, sticky="ew", padx=(0, 6))
        ttk.Label(id_row, text="Amount").grid(row=0, column=1, padx=(0, 4))
        ttk.Spinbox(id_row, from_=1, to=2304, textvariable=self.amount, width=6).grid(row=0, column=2, padx=(0, 4))
        for count in (1, 16, 64):
            ttk.Button(id_row, text=str(count), command=lambda c=count: self.amount.set(str(c))).grid(
                row=0, column=3 + (1 if count == 16 else 2 if count == 64 else 0), padx=(2, 0)
            )

        # Right pane: Enchantments (unlimited level up to 32767)
        right = ttk.LabelFrame(panel, text="Enchantments (Unlimited Level)", padding=8)
        right.grid(row=1, column=1, sticky="nsew")
        right.columnconfigure(0, weight=1)
        right.rowconfigure(4, weight=1)

        esearch = ttk.Frame(right)
        esearch.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 5))
        ttk.Label(esearch, text="Search enchant").pack(side="left", padx=(0, 6))
        ttk.Entry(esearch, textvariable=self.enchant_search).pack(side="left", fill="x", expand=True)

        self.enchant_box = ttk.Combobox(right, textvariable=self.enchant_choice, values=self._enchant_choices(""))
        self.enchant_box.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(0, 6))

        lvl_row = ttk.Frame(right)
        lvl_row.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(0, 6))
        ttk.Label(lvl_row, text="Level (1 - 32767)").pack(side="left", padx=(0, 6))
        self.level_entry = ttk.Entry(lvl_row, textvariable=self.enchant_level, width=9)
        self.level_entry.pack(side="left", padx=(0, 6))
        self.level_entry.bind("<Return>", lambda _event: self.add_enchantment())
        ttk.Button(lvl_row, text="Add Enchant", command=self.add_enchantment).pack(side="right")

        quick = ttk.Frame(right)
        quick.grid(row=3, column=0, columnspan=2, sticky="ew", pady=(0, 6))
        ttk.Label(quick, text="Quick level:").pack(side="left", padx=(0, 4))
        for lvl in (5, 10, 50, 100, 255):
            ttk.Button(quick, text=str(lvl), command=lambda v=lvl: self.enchant_level.set(str(v))).pack(
                side="left", padx=(0, 3)
            )

        self.enchant_table = ttk.Treeview(
            right, columns=("level",), show=("tree", "headings"), selectmode="browse", height=8
        )
        self.enchant_table.heading("#0", text="Enchantment")
        self.enchant_table.heading("level", text="Level")
        self.enchant_table.column("#0", width=185, minwidth=120, stretch=True)
        self.enchant_table.column("level", width=70, minwidth=55, anchor="e")
        self.enchant_table.tag_configure("alternate", background=ROW_ALT)
        self.enchant_table.grid(row=4, column=0, sticky="nsew")
        ebars = ttk.Scrollbar(right, command=self.enchant_table.yview)
        ebars.grid(row=4, column=1, sticky="ns")
        self.enchant_table.configure(yscrollcommand=ebars.set)

        ebuttons = ttk.Frame(right)
        ebuttons.grid(row=5, column=0, columnspan=2, sticky="ew", pady=(6, 0))
        ttk.Button(ebuttons, text="Remove", command=self.remove_enchantment).pack(side="left")
        ttk.Button(ebuttons, text="Clear Enchants", command=self.clear_enchantments).pack(side="left", padx=(6, 0))
        if connection is not None:
            self.effects_button = ttk.Button(right, text="Item Effects…", command=lambda: EffectsDialog(
                self.window, self.io, connection, self.artwork, self.effects, self.set_effects, "Item Effects"
            ))
            self.effects_button.grid(row=6, column=0, sticky="w", pady=(6, 0))
        if managed_items:
            behavior = ttk.Frame(right)
            behavior.grid(row=7, column=0, columnspan=2, sticky="ew", pady=(6, 0))
            ttk.Label(behavior, text="Apply effects").grid(row=0, column=0, sticky="w", padx=(0, 5))
            ttk.Combobox(behavior, textvariable=self.effect_trigger, width=15, state="readonly",
                         values=("On consume", "On hit", "While held")).grid(row=0, column=1, sticky="w")
            ttk.Label(behavior, text="Item lifetime").grid(row=1, column=0, sticky="w", padx=(0, 5))
            ttk.Combobox(behavior, textvariable=self.ttl_mode, width=15, state="readonly",
                         values=("Unlimited", "From creation", "While held")).grid(row=1, column=1, sticky="w")
            minutes = ttk.Entry(behavior, textvariable=self.ttl_minutes, width=6, state="disabled")
            minutes.grid(row=1, column=2, padx=(6, 0))
            ttk.Label(behavior, text="min").grid(row=1, column=3, padx=(4, 0))
            self.ttl_mode.trace_add("write", lambda *_: minutes.configure(
                state="disabled" if self.ttl_mode.get() == "Unlimited" else "normal"))
            if item_customization:
                ttk.Label(behavior, text="Custom name").grid(row=2, column=0, sticky="w", pady=(4, 0))
                ttk.Entry(behavior, textvariable=self.item_name, width=22).grid(
                    row=2, column=1, columnspan=3, sticky="ew", pady=(4, 0))
                ttk.Label(behavior, text="Successful hits").grid(row=3, column=0, sticky="w", pady=(4, 0))
                ttk.Entry(behavior, textvariable=self.hit_limit, width=8).grid(row=3, column=1, sticky="w", pady=(4, 0))
                ttk.Label(behavior, text="Blank = unlimited").grid(row=3, column=2, columnspan=2, sticky="w", pady=(4, 0))

        # Footer
        footer = ttk.Frame(panel)
        footer.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(8, 0))
        tk.Label(
            footer, textvariable=self.status, anchor="w", justify="left",
            background=FACE, foreground=GOLD, font=(font_family, 9), wraplength=510,
        ).pack(side="left", fill="x", expand=True)
        ttk.Button(footer, text="Close", command=self.close).pack(side="right", padx=(6, 0))
        self.give_button = ttk.Button(footer, text="Give Item", command=self.submit)
        self.give_button.pack(side="right")
        ttk.Button(footer, text="Preview…", command=self.preview_item).pack(side="right", padx=(0, 6))

        self.item_search.trace_add("write", lambda *_: self.render_items())
        self.enchant_search.trace_add("write", lambda *_: self._filter_enchants())
        self.render_items()
        self.load_preview_icon(self.selected_item)
        self.window.deiconify()
        self.search_entry.focus_set()

    @staticmethod
    def _enchant_choices(term: str) -> tuple[str, ...]:
        q = term.strip().casefold()
        return tuple(
            f"{label} ({key})" for key, label in MINECRAFT_ENCHANTMENTS
            if not q or q in label.casefold() or q in key.casefold()
        )

    def _filter_enchants(self) -> None:
        choices = self._enchant_choices(self.enchant_search.get())
        self.enchant_box.configure(values=choices)
        if choices and self.enchant_choice.get() not in choices:
            self.enchant_choice.set(choices[0])

    @staticmethod
    def _parse_enchant_id(raw: str) -> str:
        value = raw.strip()
        if "(" in value and value.endswith(")"):
            value = value.rsplit("(", 1)[1][:-1].strip()
        if ":" not in value and value:
            value = f"minecraft:{value.lower().replace(' ', '_')}"
        return value

    def add_enchantment(self) -> None:
        ench_id = self._parse_enchant_id(self.enchant_choice.get())
        if ":" not in ench_id:
            self.status.set("Choose or type a valid enchantment ID.")
            return
        try:
            level = int(self.enchant_level.get().strip())
            if not 1 <= level <= 32767:
                raise ValueError
        except ValueError:
            self.status.set("Enchantment level must be an integer between 1 and 32,767.")
            return
        self.enchantments[ench_id] = level
        self.render_enchantments()
        self.status.set(f"Added {_ENCHANT_LABELS.get(ench_id, display_item_name(ench_id))} {level}.")

    def remove_enchantment(self) -> None:
        selected = self.enchant_table.selection()
        if selected and selected[0] in self.enchantments:
            del self.enchantments[selected[0]]
            self.render_enchantments()

    def clear_enchantments(self) -> None:
        self.enchantments.clear()
        self.render_enchantments()

    def render_enchantments(self) -> None:
        self.enchant_table.delete(*self.enchant_table.get_children())
        for idx, (ench_id, level) in enumerate(self.enchantments.items()):
            label = _ENCHANT_LABELS.get(ench_id, display_item_name(ench_id))
            self.enchant_table.insert(
                "", "end", iid=ench_id, text=f"{label} ({ench_id})", values=(level,),
                tags=("alternate",) if idx % 2 else (),
            )

    def render_items(self) -> None:
        q = self.item_search.get().strip().casefold()
        if q:
            matches = tuple(
                item for item in self.catalog
                if q in item.casefold() or q in display_item_name(item).casefold()
            )
        else:
            matches = self.catalog
        self.filtered = matches[:180]
        self.item_table.delete(*self.item_table.get_children())
        self.row_photos.clear()
        for idx, item in enumerate(self.filtered):
            self.item_table.insert(
                "", "end", iid=item, text=display_item_name(item), values=(item,),
                tags=("alternate",) if idx % 2 else (),
            )
        if self.selected_item in self.filtered:
            self.item_table.selection_set(self.selected_item)
            self.item_table.see(self.selected_item)
        self.load_visible_icons()

    def load_visible_icons(self) -> None:
        if not self.filtered:
            return
        self.icon_gen += 1
        gen = self.icon_gen
        batch = self.filtered[:80]
        self.icon_task = self.io.submit(self.artwork.load, batch)
        when_finished(self.window, self.icon_task, lambda task: self._finish_icons(gen, task))

    def _finish_icons(self, gen: int, task: Future[dict[str, Image.Image | None]]) -> None:
        if self.closed or gen != self.icon_gen:
            return
        try:
            images = task.result()
        except Exception:
            return
        for item_id, pil_img in images.items():
            if pil_img is None or not self.item_table.exists(item_id):
                continue
            small = pil_img.resize((20, 20), Image.Resampling.NEAREST)
            photo = ImageTk.PhotoImage(small, master=self.window)
            self.row_photos[item_id] = photo
            self.item_table.item(item_id, image=photo)
        if self.selected_item in images and images[self.selected_item] is not None:
            self._set_preview_image(images[self.selected_item])

    def load_preview_icon(self, item_id: str) -> None:
        task = self.io.submit(self.artwork.load, (item_id,))
        when_finished(self.window, task, lambda done: self._finish_preview(item_id, done))

    def _finish_preview(self, item_id: str, task: Future[dict[str, Image.Image | None]]) -> None:
        if self.closed:
            return
        try:
            img = task.result().get(item_id)
        except Exception:
            img = None
        if img is not None and self.custom_item.get().strip() == item_id:
            self._set_preview_image(img)

    def _set_preview_image(self, pil_img: Image.Image) -> None:
        self.preview_photo = ImageTk.PhotoImage(pil_img.resize((36, 36), Image.Resampling.NEAREST), master=self.window)
        self.preview_icon.configure(image=self.preview_photo)

    def on_item_select(self, _event=None) -> None:
        selected = self.item_table.selection()
        if not selected:
            return
        item_id = selected[0]
        self.selected_item = item_id
        self.custom_item.set(item_id)
        self.preview_title.set(display_item_name(item_id))
        self.load_preview_icon(item_id)

    def set_effects(self, effects: dict) -> bool:
        self.effects = effects
        self.effects_button.configure(text=f"Item Effects ({len(effects)})…" if effects else "Item Effects…")
        return True

    def build_payload(self) -> dict:
        item_id = self.custom_item.get().strip()
        if ":" not in item_id and item_id:
            item_id = f"minecraft:{item_id.lower().replace(' ', '_')}"
        amount = int(self.amount.get().strip())
        payload = give_item_options(item_id, amount, self.enchantments)
        if self.effects:
            payload["effects"] = self.effects
            trigger = self.effect_trigger.get()
            if trigger != "On consume":
                payload["effectTrigger"] = {"On hit": "hit", "While held": "held"}[trigger]
        mode = self.ttl_mode.get()
        if mode != "Unlimited":
            try:
                minutes = int(self.ttl_minutes.get())
            except ValueError:
                minutes = 0
            if not 1 <= minutes <= 525600:
                raise ValueError("Lifetime must be between 1 and 525,600 minutes.")
            payload.update(ttlMode={"From creation": "wall", "While held": "held"}[mode], ttlMinutes=minutes)
        name = self.item_name.get().strip()
        if len(name) > 100 or any(ord(char) < 32 for char in name):
            raise ValueError("Use up to 100 characters for the item name.")
        if name:
            payload["customName"] = name
        hits = self.hit_limit.get().strip()
        if hits:
            if not hits.isascii() or not hits.isdecimal() or len(hits) > 7 or not 1 <= int(hits) <= 1_000_000:
                raise ValueError("Successful hits must be between 1 and 1,000,000.")
            payload["hitLimit"] = int(hits)
        return payload

    def preview_item(self) -> None:
        try:
            payload = self.build_payload()
        except ValueError as error:
            self.status.set(str(error))
            return
        dialog = tk.Toplevel(self.window)
        dialog.title("Item Preview")
        dialog.transient(self.window)
        dialog.geometry("460x390")
        panel = ttk.Frame(dialog, padding=12)
        panel.pack(fill="both", expand=True)
        header = ttk.Frame(panel)
        header.pack(fill="x", pady=(0, 8))
        icon = ttk.Label(header)
        icon.pack(side="left", padx=(0, 8))
        item = payload["item"]
        ttk.Label(header, text=payload.get("customName", display_item_name(item)), style="Section.TLabel",
                  wraplength=310).pack(anchor="w")
        ttk.Label(header, text=f"{item} · ×{payload['amount']}").pack(anchor="w")
        lines = [f"Lifetime: {self.ttl_mode.get()}", f"Successful hits: {payload.get('hitLimit', 'Unlimited')}"]
        if payload.get("ttlMinutes"):
            lines[0] += f" ({payload['ttlMinutes']} min)"
        if self.enchantments:
            lines += ["", "Enchantments", *(f"{display_item_name(key)} {level}" for key, level in self.enchantments.items())]
        if self.effects:
            lines += ["", f"Effects · {self.effect_trigger.get()}",
                      *(f"{display_item_name(key)} {value['level']} · {value['seconds']} s"
                        for key, value in self.effects.items())]
        content = tk.Text(panel, height=9, background=FACE, foreground=GOLD, wrap="word")
        content.pack(fill="both", expand=True)
        content.insert("1.0", "\n".join(lines))
        content.configure(state="disabled")
        ttk.Button(panel, text="Close", command=dialog.destroy).pack(anchor="e", pady=(7, 0))

        def show_icon(job):
            try:
                image = job.result().get(item)
            except (OSError, ValueError):
                return
            if image is not None:
                icon.photo = ImageTk.PhotoImage(image.resize((40, 40), Image.Resampling.NEAREST), master=dialog)
                icon.configure(image=icon.photo)

        when_finished(dialog, self.io.submit(self.artwork.load, (item,)), show_icon)

    def submit(self) -> None:
        try:
            payload = self.build_payload()
        except ValueError as error:
            self.status.set(str(error))
            return
        if self.on_submit(payload):
            self.close()
        else:
            self.status.set("Connect to a server with player management enabled.")

    def close(self) -> None:
        self.closed = True
        if self.window.winfo_exists():
            self.window.destroy()
