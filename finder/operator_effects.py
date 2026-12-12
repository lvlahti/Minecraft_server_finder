"""Select live Minecraft effects for players or items."""

import tkinter as tk
from tkinter import ttk

from PIL import ImageTk

from .minecraft_window import when_finished
from .operator_bridge import BridgeError, request_json
from .operator_ssh import SSHError


INGREDIENTS = {
    "invisibility": "fermented_spider_eye", "night_vision": "golden_carrot",
    "speed": "sugar", "slowness": "fermented_spider_eye",
    "jump_boost": "rabbit_foot", "fire_resistance": "magma_cream",
    "water_breathing": "pufferfish", "instant_health": "glistering_melon_slice",
    "instant_damage": "fermented_spider_eye", "poison": "spider_eye",
    "regeneration": "ghast_tear", "strength": "blaze_powder",
    "weakness": "fermented_spider_eye", "slow_falling": "phantom_membrane",
    "turtle_master": "turtle_helmet", "resistance": "turtle_helmet",
    "infested": "stone", "oozing": "slime_block", "weaving": "cobweb",
    "wind_charged": "breeze_rod",
}


def load_effects(connection, artwork):
    response = request_json(connection, "/v1/player-action", 16384, {"action": "effect-catalog"})
    keys = response.get("effects")
    if not isinstance(keys, list) or any(not isinstance(key, str) or ":" not in key for key in keys):
        raise BridgeError("The Bridge returned an invalid effect catalog.")
    effects = {
        key: "minecraft:" + INGREDIENTS.get(key.split(":", 1)[1], "potion")
        for key in sorted(set(keys))
    }
    return effects, artwork.load(tuple(dict.fromkeys(effects.values())))


class EffectsDialog:
    def __init__(self, parent, io, connection, artwork, effects, on_apply, title="Potion Effects", *, on_clear=None):
        self.effects = {key: dict(value) for key, value in effects.items()}
        self.catalog = {}
        self.photos = {}
        self.window = window = tk.Toplevel(parent)
        window.title(title)
        window.transient(parent)
        window.geometry("570x480")
        window.minsize(470, 390)
        panel = ttk.Frame(window, padding=10)
        panel.pack(fill="both", expand=True)
        self.search = tk.StringVar(window)
        self.status = tk.StringVar(window, value="Loading effects from the server…")
        self.seconds = tk.StringVar(window, value="30")
        self.level = tk.StringVar(window, value="1")
        ttk.Entry(panel, textvariable=self.search).pack(fill="x", pady=(0, 6))
        results = ttk.Frame(panel)
        results.pack(fill="both", expand=True)
        self.table = ttk.Treeview(results, columns=("seconds", "level"), show=("tree", "headings"), selectmode="browse")
        self.table.heading("#0", text="Effect")
        self.table.column("#0", width=245)
        for key, label in (("seconds", "Seconds"), ("level", "Level")):
            self.table.heading(key, text=label)
            self.table.column(key, width=65, anchor="e")
        scroll = ttk.Scrollbar(results, command=self.table.yview)
        scroll.pack(side="right", fill="y")
        self.table.configure(yscrollcommand=scroll.set)
        self.table.pack(side="left", fill="both", expand=True)
        controls = ttk.Frame(panel)
        controls.pack(fill="x", pady=(6, 0))
        for label, variable in (("Seconds", self.seconds), ("Level", self.level)):
            ttk.Label(controls, text=label).pack(side="left", padx=(0, 4))
            ttk.Entry(controls, textvariable=variable, width=7).pack(side="left", padx=(0, 8))
        ttk.Button(controls, text="Set", command=self.set_effect).pack(side="left", padx=(0, 4))
        ttk.Button(controls, text="Remove", command=self.remove).pack(side="left")
        footer = ttk.Frame(panel)
        footer.pack(fill="x", pady=(8, 0))
        ttk.Label(footer, textvariable=self.status, wraplength=360).pack(side="left", fill="x", expand=True)
        self.apply = ttk.Button(footer, text="Apply", command=lambda: window.destroy() if on_apply(self.effects) else None)
        self.apply.state(["disabled"])
        self.apply.pack(side="right")
        ttk.Button(footer, text="Cancel", command=window.destroy).pack(side="right", padx=5)
        if on_clear is not None:
            ttk.Button(controls, text="Clear All Effects",
                       command=lambda: window.destroy() if on_clear() else None).pack(side="left", padx=5)
        self.search.trace_add("write", lambda *_: self.render())
        self.table.bind("<Double-1>", lambda _event: self.set_effect())
        task = io.submit(load_effects, connection, artwork)
        when_finished(window, task, self.loaded)

    def loaded(self, job):
        try:
            self.catalog, pictures = job.result()
        except (BridgeError, SSHError) as error:
            self.status.set(f"Could not load effects. Update the server Bridge if needed. {error}")
            return
        self.photos = {key: ImageTk.PhotoImage(image, master=self.window)
                       for key, image in pictures.items() if image is not None}
        self.apply.state(["!disabled"])
        self.render()

    def render(self):
        selected = self.table.selection()
        self.table.delete(*self.table.get_children())
        query = self.search.get().strip().casefold()
        for key, ingredient in self.catalog.items():
            label = key.split(":", 1)[1].replace("_", " ").title()
            if query not in label.casefold() and query not in key:
                continue
            value = self.effects.get(key, {})
            self.table.insert("", "end", iid=key, text=label, image=self.photos.get(ingredient, ""),
                              values=(value.get("seconds", ""), value.get("level", "")))
        if selected and self.table.exists(selected[0]):
            self.table.selection_set(selected[0])
        self.status.set(f"{len(self.effects)} effects selected")

    def set_effect(self):
        selected = self.table.selection()
        if not selected:
            return
        try:
            seconds, level = int(self.seconds.get()), int(self.level.get())
            if not (1 <= seconds <= 107374182 and 1 <= level <= 256):
                raise ValueError
        except ValueError:
            self.status.set("Enter 1–107,374,182 seconds and a level from 1 to 256.")
            return
        if len(self.effects) >= 32 and selected[0] not in self.effects:
            self.status.set("Choose up to 32 effects.")
            return
        self.effects[selected[0]] = {"seconds": seconds, "level": level}
        self.render()

    def remove(self):
        selected = self.table.selection()
        if selected:
            self.effects.pop(selected[0], None)
            self.render()
