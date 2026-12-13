"""Item Studio for Paper servers running lvl_CustomItems."""
from copy import deepcopy
from datetime import datetime
import json
import re
from pathlib import Path
import tkinter as tk
from tkinter import ttk, filedialog, messagebox, simpledialog, colorchooser
from PIL import ImageTk

from .operator_give_item import GiveItemDialog, display_item_name, discover_minecraft_items
from .item_icons import ItemIcons
from .minecraft_window import when_finished
from .operator_bridge import request_json, give_item_options, BridgeError
from .operator_ssh import SSHError
from .operator_effects import EffectsDialog
from .operator_timelimit import exception_date
from .reason_editor import ReasonEditor
from .moderation_text import COLORS, reason_runs
from .storage import atomic_text
from .theme import TEXT, FACE, GOLD


ENCHANT_HELP = {
    "unbreaking":"Slows durability loss.", "mending":"Uses XP to repair the item.",
    "efficiency":"Increases mining speed.", "silk_touch":"Collects eligible blocks intact.",
    "fortune":"Improves drops from certain blocks.", "protection":"Reduces incoming damage.",
    "fire_protection":"Reduces fire damage.", "blast_protection":"Reduces explosion damage.",
    "projectile_protection":"Reduces projectile damage.", "feather_falling":"Reduces fall damage.",
    "respiration":"Extends underwater breathing.", "aqua_affinity":"Speeds underwater mining.",
    "depth_strider":"Improves underwater movement.", "frost_walker":"Freezes water underfoot.",
    "swift_sneak":"Speeds up sneaking.", "soul_speed":"Speeds up movement on soul blocks.",
    "binding_curse":"Prevents normal equipment removal.", "vanishing_curse":"Disappears on death.",
    "looting":"Improves mob drops.", "lure":"Reduces fishing wait time.",
    "luck_of_the_sea":"Improves fishing treasure chances.", "thorns":"Reflects damage.",
    "power":"Increases arrow damage.", "punch":"Adds arrow knockback.",
    "flame":"Ignites arrows.", "infinity":"Conserves ordinary arrows.",
    "sharpness":"Increases melee damage.", "smite":"Adds damage against undead.",
    "bane_of_arthropods":"Adds damage against arthropods.", "knockback":"Adds melee knockback.",
    "fire_aspect":"Ignites on hit.", "sweeping_edge":"Improves sweeping hits.",
    "riptide":"Propels the player in water or rain.", "channeling":"Calls lightning in thunderstorms.",
    "loyalty":"Returns a thrown trident.", "impaling":"Adds damage against aquatic creatures.",
    "piercing":"Allows arrows to pass through entities.", "quick_charge":"Reduces loading time.",
    "multishot":"Fires multiple projectiles.", "density":"Increases smash damage from falling.",
    "breach":"Reduces armor effectiveness.", "wind_burst":"Launches the player after a smash.",
}

TRIGGERS = ("right_click", "left_click", "hit", "projectile", "held", "equipped", "consume", "break",
            "place", "sneak", "jump", "damage", "kill", "low_health")
ACTIONS = ("effect", "Run Command", "home", "warp", "spawn", "location", "ender_chest", "crafting", "heal", "hunger",
           "particle", "sound", "message", "title", "action_bar", "time", "weather")
PARAMETERS = {"Run Command":"Command","home": "Home name (optional)", "warp": "Warp name", "location": "World X Y Z",
              "particle": "Particle ID", "sound": "Sound ID", "message": "Message", "title": "Title",
              "action_bar": "Action bar text", "time": "Ticks (0–23999)", "weather": "rain or clear"}
SLOTS = ("mainhand", "offhand", "head", "chest", "legs", "feet", "hand", "armor", "any")
HIDE = ("HIDE_ENCHANTS", "HIDE_ATTRIBUTES", "HIDE_UNBREAKABLE", "HIDE_DYE", "HIDE_ARMOR_TRIM",
        "HIDE_ADDITIONAL_TOOLTIP")
CATEGORIES = {"All": (), "Armor": ("helmet","chestplate","leggings","boots","elytra"),
              "Tools": ("pickaxe","axe","hoe","shovel","shears","rod","compass"),
              "Equipment": ("sword","bow","shield","trident","mace"), "Potions": ("potion","tipped_arrow"),
              "Spawn eggs": ("spawn_egg",), "Storage": ("chest","shulker_box","barrel","bundle"),
              "Building": ("planks","stairs","wall","brick","stone","block","slab","glass","log")}


def field(parent, label, value="", choices=None, *, editable=False):
    line = ttk.Frame(parent)
    line.pack(fill="x", pady=2)
    ttk.Label(line, text=label, width=19).pack(side="left")
    var = tk.StringVar(line, value)
    if choices:
        box = ttk.Combobox(line, textvariable=var, values=choices, width=15,
                           state="normal" if editable else "readonly")
    else:
        box = ttk.Entry(line, textvariable=var, width=14)
    box.pack(side="left", fill="x", expand=True)
    return var


def check(parent, label, value=False):
    var = tk.BooleanVar(parent, value)
    ttk.Checkbutton(parent, text=label, variable=var).pack(anchor="w", pady=1)
    return var


def integer(value, low, high, label):
    if not str(value).isdecimal() or not low <= int(value) <= high:
        raise ValueError(f"{label} must be between {low} and {high}.")
    return int(value)


def listbox(parent, height=6):
    box = ttk.Frame(parent)
    box.pack(fill="both", expand=True, pady=4)
    rows = tk.Listbox(box, background=FACE, foreground=TEXT, height=height, width=20, exportselection=False)
    scroll = ttk.Scrollbar(box, command=rows.yview)
    rows.configure(yscrollcommand=scroll.set)
    scroll.pack(side="right", fill="y")
    rows.pack(fill="both", expand=True)
    return rows


class ItemStudio(GiveItemDialog):
    def __init__(self, parent, io, target_label, game_directory, version, exports, on_submit, *,
                 connection, library, players, initial=None, **_):
        self.io, self.connection, self.on_submit = io, connection, on_submit
        self.library = library
        self.initial = initial
        self.target_label = target_label
        self.closed = False
        self.icon_gen = 0
        self.row_photos = {}
        self.artwork = ItemIcons(game_directory, version, exports)
        self.catalog = discover_minecraft_items(game_directory)
        self.selected_item = initial["item"] if initial else "minecraft:diamond_boots"
        self.window = w = tk.Toplevel(parent)
        w.withdraw()
        w.transient(parent)
        w.title("Item Studio")
        w.geometry(f"{min(1260,w.winfo_screenwidth()-32)}x{min(790,w.winfo_screenheight()-90)}")
        w.minsize(860,560)
        w.protocol("WM_DELETE_WINDOW", self.close)
        self.status = tk.StringVar(w,value="Choose an item or load a template.")
        self.custom_item = tk.StringVar(w,self.selected_item)
        self.preview_title = tk.StringVar(w,display_item_name(self.selected_item))
        self.item_search = tk.StringVar(w)
        self.enchantments = {}
        self.effect_names = {}
        self.rules = []
        self.attributes = []
        self.lore = []
        self.contents = []
        self.catalog_data = {}
        self.jobs = {}
        self.saved = {}
        self.kit = []
        self.history = []
        self.read_library()
        bar = ttk.Frame(w,padding=8)
        bar.pack(fill="x")
        ttk.Label(bar,text="Item Studio",style="Section.TLabel").pack(side="left")
        self.mode = tk.StringVar(w,"Advanced" if initial else "Simple")
        for mode in ("Advanced","Simple"):
            ttk.Radiobutton(bar,text=mode,value=mode,variable=self.mode,command=self.switch).pack(side="right",padx=6)
        bottom = ttk.Frame(w,padding=8)
        bottom.pack(side="bottom",fill="x")
        ttk.Button(bottom,text="Close",command=self.close).pack(side="right")
        ttk.Button(bottom,text="Apply to Slot" if initial else "Give Item",command=self.submit).pack(side="right",padx=6)
        if initial:
            ttk.Button(bottom,text="Give Copy",command=lambda:self.submit(copy=True)).pack(side="right")
        ttk.Button(bottom,text="Save Template…",command=self.save_template).pack(side="right")
        ttk.Label(bottom,textvariable=self.status,wraplength=460,foreground=GOLD).pack(side="left",expand=True,fill="x")
        body = ttk.Frame(w,padding=(8,0))
        body.pack(fill="both",expand=True)
        body.rowconfigure(0,weight=1)
        for i,weight in enumerate((3,5,3)):
            body.columnconfigure(i,weight=weight,uniform="studio")
        left = ttk.LabelFrame(body,text="Items",padding=6)
        left.grid(row=0,column=0,sticky="nsew")
        self.category = tk.StringVar(w,"All")
        ttk.Combobox(left,textvariable=self.category,values=tuple(CATEGORIES),state="readonly",width=12).pack(fill="x")
        ttk.Label(left,text="Search items").pack(anchor="w")
        self.search_entry = ttk.Entry(left,textvariable=self.item_search)
        self.search_entry.pack(fill="x",pady=4)
        self.item_table = ttk.Treeview(left,show="tree",selectmode="browse",height=7)
        self.item_table.column("#0",width=100)
        scroll = ttk.Scrollbar(left,command=self.item_table.yview)
        self.item_table.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right",fill="y")
        self.item_table.pack(fill="both",expand=True)
        self.item_table.bind("<<TreeviewSelect>>",self.on_item_select)
        self.item_table.bind("<MouseWheel>",lambda e:self.delay("icons",self.load_visible_icons,100),add="+")
        self.item_table.configure(yscrollcommand=lambda a,b:(scroll.set(a,b),self.delay("icons",self.load_visible_icons,100)))
        for v in (self.category,self.item_search):
            v.trace_add("write",lambda *_:self.delay("items",self.render_items,100))
        center = ttk.Frame(body,padding=(8,0))
        center.grid(row=0,column=1,sticky="nsew")
        self.section = tk.StringVar(w,"General")
        self.sections = ttk.Frame(center)
        self.sections.pack(fill="x",pady=(0,5))
        self.nav = {}
        for index in range(3):
            self.sections.columnconfigure(index,weight=1,uniform="section")
        self.pages = {}
        for name in ("General","Enchantments","Effects & Abilities","Attributes","Lifetime & Access","Item Details","Library & Kits"):
            self.pages[name] = ttk.Frame(center,padding=4)
        labels = ("General","Enchants","Abilities","Attributes","Lifetime","Details","Library & Kits")
        for name, label in zip(self.pages,labels):
            self.nav[name] = ttk.Button(self.sections,text=label,width=1,command=lambda n=name:self.change_page(n))
        right = ttk.LabelFrame(body,text="Live Preview",padding=6)
        right.grid(row=0,column=2,sticky="nsew")
        self.preview_icon = tk.Label(right,bg="#171020",height=1)
        self.preview_icon.pack(anchor="center")
        ttk.Label(right,textvariable=self.preview_title,wraplength=230).pack()
        self.preview = tk.Text(right,width=16,height=10,background="#13091e",foreground="#eddbff",
                               relief="solid",wrap="word",padx=8,pady=8)
        self.preview.pack(fill="both",expand=True,pady=6)
        self.recipient = tk.StringVar(w,"Original selection")
        ttk.Label(right,text=target_label,wraplength=230).pack(anchor="w")
        if not initial:
            ttk.Combobox(right,textvariable=self.recipient,values=("Original selection",*players),
                         state="readonly",width=12).pack(fill="x")
        self.general()
        self.enchants()
        self.abilities()
        self.modifiers()
        self.access()
        self.details = self.pages["Item Details"]
        self.library_page()
        self.custom_item.trace_add("write",lambda *_:self.delay("item",self.item_changed,200))
        self.render_items()
        self.item_changed()
        self.switch()
        if initial:
            self.restore(initial)
        self.update_preview()
        w.deiconify()
        self.search_entry.focus_set()

    def delay(self, key, callback, ms):
        if key in self.jobs:
            self.window.after_cancel(self.jobs[key])
        self.jobs[key] = self.window.after(ms,callback)

    def change_page(self,name):
        self.section.set(name)
        self.switch()

    def switch(self,_event=None):
        names = list(self.pages)
        if self.mode.get()=="Simple":
            names = names[:3] + names[-1:]
        for button in self.nav.values():
            button.grid_remove()
        if self.section.get() not in names:
            self.section.set("General")
        for index,name in enumerate(names):
            button=self.nav[name]
            span=3 if index==len(names)-1 else 1
            button.grid(row=index//3,column=index%3,columnspan=span,sticky="ew",padx=1,pady=1)
            button.state(["disabled"] if self.section.get()==name else ["!disabled"])
        for page in self.pages.values():
            page.pack_forget()
        self.pages[self.section.get()].pack(fill="both",expand=True)

    def render_items(self):
        term = self.item_search.get().casefold().replace(" ","_")
        suffixes = CATEGORIES[self.category.get()]
        self.filtered = tuple(k for k in self.catalog if term in k and (not suffixes or k.endswith(suffixes)))
        self.item_table.delete(*self.item_table.get_children())
        self.row_photos.clear()
        for key in self.filtered:
            self.item_table.insert("","end",iid=key,text=display_item_name(key))
        if self.selected_item in self.filtered:
            self.item_table.selection_set(self.selected_item)
            self.item_table.see(self.selected_item)
        self.load_visible_icons()

    def load_visible_icons(self):
        offset = int(self.item_table.yview()[0]*len(self.filtered))
        batch = tuple(k for k in self.filtered[offset:offset+60] if k not in self.row_photos)
        if batch:
            self.icon_gen += 1
            generation = self.icon_gen
            task = self.io.submit(self.artwork.load,batch)
            when_finished(self.window,task,lambda job:self._finish_icons(generation,job))

    def on_item_select(self,_event=None):
        if self.initial:
            self.status.set("Item type is fixed when editing an inventory slot.")
            return
        selected = self.item_table.selection()
        if selected:
            self.custom_item.set(selected[0])

    def item_changed(self):
        item = self.custom_item.get().strip()
        if getattr(self,"detail_item",None)!=item:
            self.effect_names={}
        self.selected_item = item
        self.preview_title.set(display_item_name(item))
        self.preview_icon.configure(image="",height=1)
        self.load_preview_icon(item)
        self.special_fields(item)
        self.catalog_data = {}
        if not self.connection or not item:
            return
        def received(job):
            if item!=self.custom_item.get():
                return
            try:
                data=job.result()
                self.catalog_data=data["enchants"]
                self.attribute_box.configure(values=data["attributes"])
                self.filter_enchants()
            except (BridgeError,SSHError,KeyError) as exc:
                self.status.set(str(exc))
        task=self.io.submit(request_json,self.connection,"/v1/player-action",262144,
                            {"action":"studio-catalog","item":item})
        when_finished(self.window,task,received)

    def _set_preview_image(self,image):
        super()._set_preview_image(image)
        self.preview_icon.configure(height=40)

    def general(self):
        page=self.pages["General"]
        ttk.Entry(page,textvariable=self.custom_item,state="readonly" if self.initial else "normal").pack(fill="x")
        self.amount=field(page,"Amount","1")
        self.name=field(page,"Custom name")
        ttk.Button(page,text="Format Name…",command=lambda:self.formatted(self.name.set,self.name.get())).pack(anchor="e")
        self.rarity=field(page,"Rarity","Default",("Default","COMMON","UNCOMMON","RARE","EPIC"))
        self.damage=field(page,"Damage taken")
        self.stack=field(page,"Stack size (1–99)")
        self.flags={}
        for key,label in (("unbreakable","Unbreakable"),("glow","Enchantment glow")):
            self.flags[key]=check(page,label)
        ttk.Button(page,text="Hide Tooltip Fields…",command=self.hide_fields).pack(anchor="w")
        self.hidden={name:tk.BooleanVar(page) for name in HIDE}
        ttk.Label(page,text="Lore").pack(anchor="w")
        self.lore_box=listbox(page,3)
        bar=ttk.Frame(page)
        bar.pack(fill="x")
        ttk.Button(bar,text="Add Line…",command=lambda:self.formatted(self.add_line)).pack(side="left")
        ttk.Button(bar,text="Edit…",command=self.edit_line).pack(side="left")
        ttk.Button(bar,text="Remove",command=lambda:self.remove(self.lore_box,self.lore)).pack(side="left")

    def formatted(self,save,old=""):
        dialog=tk.Toplevel(self.window)
        dialog.title("Format Text")
        editor=ReasonEditor(dialog,title="Select text to format",limit=160)
        editor.set(old)
        def apply():
            try:
                save(editor.get().text)
                dialog.destroy()
            except ValueError as error:
                editor.hint.set(str(error))
        ttk.Button(dialog,text="Apply",command=apply).pack(anchor="e")

    def add_line(self,line):
        self.lore.append(line)
        self.lore_box.insert("end",line)

    def edit_line(self):
        if self.lore_box.curselection():
            index=self.lore_box.curselection()[0]
            def update(line):
                self.lore[index]=line
                self.lore_box.delete(index)
                self.lore_box.insert(index,line)
            self.formatted(update,self.lore[index])

    def hide_fields(self):
        dialog=tk.Toplevel(self.window)
        dialog.title("Hidden Tooltip Fields")
        for name,var in self.hidden.items():
            ttk.Checkbutton(dialog,text=name[5:].replace("_"," ").title(),variable=var).pack(anchor="w")
        ttk.Button(dialog,text="Done",command=dialog.destroy).pack()

    @staticmethod
    def remove(box,entries):
        for index in reversed(box.curselection()):
            del entries[index]
            box.delete(index)

    def enchants(self):
        page=self.pages["Enchantments"]
        self.enchant_search=field(page,"Search")
        self.suggest=check(page,"Show compatible only",True)
        self.flags["unsafe"]=check(page,"Allow enchants on any item")
        self.flags["unsafe"].trace_add("write",lambda *_:self.suggest.set(not self.flags["unsafe"].get()))
        self.enchant_photo=None
        def show_book(job):
            try:
                book=job.result().get("minecraft:enchanted_book")
                if book is not None:
                    self.enchant_photo=ImageTk.PhotoImage(book.resize((18,18)),master=self.window)
                    self.render_enchantments()
            except (OSError,ValueError):
                return
        when_finished(self.window,self.io.submit(self.artwork.load,("minecraft:enchanted_book",)),show_book)
        self.enchant_choice=tk.StringVar(page)
        self.enchant_box=ttk.Combobox(page,textvariable=self.enchant_choice)
        self.enchant_box.pack(fill="x")
        self.enchant_level=tk.StringVar(page,"1")
        bar=ttk.Frame(page)
        bar.pack(fill="x",pady=6)
        ttk.Spinbox(bar,from_=1,to=32767,textvariable=self.enchant_level,width=6).pack(side="left")
        ttk.Button(bar,text="Max",command=self.max_level).pack(side="left")
        ttk.Button(bar,text="Add",command=self.add_enchantment).pack(side="left")
        self.enchant_info=tk.StringVar(page)
        ttk.Label(page,textvariable=self.enchant_info,wraplength=360).pack(anchor="w")
        self.enchant_table=ttk.Treeview(page,columns=("level",),height=5)
        self.enchant_table.heading("#0",text="Enchantment")
        self.enchant_table.heading("level",text="Level")
        self.enchant_table.column("#0",width=170)
        self.enchant_table.column("level",width=65)
        self.enchant_table.pack(fill="both",expand=True)
        ttk.Button(page,text="Remove",command=self.remove_enchantment).pack(side="left")
        ttk.Button(page,text="Remove All",command=self.clear_enchantments).pack(side="right")
        self.enchant_choice.trace_add("write",lambda *_:self.enchant_hint())
        for var in (self.suggest,self.enchant_search):
            var.trace_add("write",lambda *_:self.filter_enchants())
        self.filter_enchants()

    def render_enchantments(self):
        self.enchant_table.delete(*self.enchant_table.get_children())
        for key,level in self.enchantments.items():
            self.enchant_table.insert("","end",iid=key,text=display_item_name(key),image=self.enchant_photo or "",values=(level,))
        self.enchant_hint()

    def filter_enchants(self):
        term=self.enchant_search.get().lower().replace(" ","_")
        choices=[key for key,info in self.catalog_data.items() if term in key and
                 (not self.suggest.get() or info["compatible"])]
        if not self.catalog_data:
            choices=list(self._enchant_choices(term))
        self.enchant_box.configure(values=choices)
        if self.enchant_choice.get() not in choices:
            self.enchant_choice.set(choices[0] if choices else "")
        self.enchant_hint()

    def max_level(self):
        key=self._parse_enchant_id(self.enchant_choice.get())
        self.enchant_level.set(str(self.catalog_data.get(key,{}).get("max",1)))

    def enchant_hint(self):
        key=self._parse_enchant_id(self.enchant_choice.get())
        info=self.catalog_data.get(key)
        if not info:
            self.enchant_info.set("")
            return
        issues=[display_item_name(k) for k in info["conflicts"] if k in self.enchantments]
        hint="Compatible" if info["compatible"] else "Incompatible item"
        help_text = ENCHANT_HELP.get(key.split(":")[-1],"")
        if self.flags["unsafe"].get():
            name=key.removeprefix("minecraft:")
            if name in {"smite","sharpness","bane_of_arthropods","impaling","fire_aspect","knockback","sweeping_edge","breach"}:
                hint="Melee while held or worn"
            elif name in {"power","flame","punch","piercing","infinity","multishot"}:
                hint="Shoot arrows while held or worn"
            elif name in {"fortune","silk_touch","efficiency"}:
                hint="Mine while held or worn"
            elif name in {"luck_of_the_sea","lure"}:
                hint="Fish while held or worn"
            elif name=="looting":
                hint="Common mob drops on kills"
            elif name=="lunge":
                hint="Spear hit while held or worn"
            elif name=="quick_charge":
                hint="Charge a crossbow"
            elif name=="riptide":
                hint="Use a trident in water or rain"
            elif name in {"channeling","loyalty"}:
                hint="Throw a trident"
            elif name in {"wind_burst","density"}:
                hint="Falling melee hit"
            elif name in {"protection","fire_protection","blast_protection","projectile_protection","feather_falling",
                          "thorns","swift_sneak","aqua_affinity","depth_strider","respiration","frost_walker","soul_speed"}:
                hint="Active while held or worn"
            else:
                hint="Native behavior only • requires matching item action"
        self.enchant_info.set(help_text+" "+f"{hint} · Max {info['max']}" + (" · Conflicts with "+", ".join(issues) if issues else ""))

    def add_enchantment(self):
        key=self._parse_enchant_id(self.enchant_choice.get())
        info=self.catalog_data.get(key)
        if info and not self.flags["unsafe"].get() and (not info["compatible"] or
                set(info["conflicts"]).intersection(self.enchantments) or
                self.enchant_level.get().isdigit() and int(self.enchant_level.get())>info["max"]):
            self.status.set("Check compatibility and level or allow enchants on any item.")
            return
        super().add_enchantment()
        self.enchant_hint()

    def abilities(self):
        page=self.pages["Effects & Abilities"]
        self.trigger=field(page,"When","right_click",TRIGGERS)
        self.action=field(page,"Ability","effect",ACTIONS)
        self.target=field(page,"Apply to","self",("self","target"))
        self.chance=field(page,"Chance (%)","100")
        self.cooldown=field(page,"Cooldown (sec)","0")
        self.limit=field(page,"Uses (optional)")
        self.threshold=field(page,"Low HP threshold","6")
        self.particle_options=ttk.Frame(page)
        self.hide_particles=check(self.particle_options,"Hide particles")
        self.hide_icon=check(self.particle_options,"Hide effect icon")
        self.parameter=ttk.Frame(page)
        self.parameter.pack(fill="x")
        self.action.trace_add("write",lambda *_:self.parameter_changed())
        self.parameter_changed()
        self.rule_box=listbox(page,4)
        ttk.Button(page,text="Remove Selected",command=lambda:self.remove(self.rule_box,self.rules)).pack(anchor="w")

    def parameter_changed(self):
        for child in self.parameter.winfo_children():
            child.destroy()
        action=self.action.get()
        self.particle_options.pack_forget()
        if action=="effect":
            self.particle_options.pack(fill="x",before=self.parameter)
        self.argument=field(self.parameter,PARAMETERS[action]) if action in PARAMETERS else None
        if action=="Run Command":
            self.target.set("self")
            self.require_permission=check(self.parameter,"Require player permission",True)
            ttk.Label(self.parameter,text="Off: only server-approved commands (e.g. /fireball).",wraplength=440).pack(anchor="w")
        ttk.Button(self.parameter,text="Choose Effects…" if action=="effect" else "Add Ability",
                   command=self.add_rule).pack(anchor="w")

    def add_rule(self):
        try:
            rule={"action":self.action.get(),"trigger":self.trigger.get(),"target":self.target.get(),
                  "chance":integer(self.chance.get(),0,100,"Chance"),
                  "cooldown":integer(self.cooldown.get(),0,86400,"Cooldown"),
                  "threshold":integer(self.threshold.get(),1,2048,"Health"),
                  "hideParticles":self.hide_particles.get(),"hideIcon":self.hide_icon.get()}
            if rule["action"]=="Run Command":
                rule["action"]="command"
                rule["requirePermission"]=self.require_permission.get()
                line=self.argument.get()
                if len(line)>256 or not line.isprintable() or not re.fullmatch(r"/?[a-zA-Z0-9_.:-]+( .+)?",line.strip()):
                    raise ValueError("Enter one command, e.g. /fireball (max 256 characters).")
            if self.limit.get():
                rule["limit"]=integer(self.limit.get(),1,1000000,"Uses")
            if self.argument:
                rule["value"]=self.argument.get().strip()
                if not rule["value"] and rule["action"]!="home":
                    raise ValueError("Enter an ability value.")
            if rule["target"]=="target" and (rule["trigger"] not in ("hit","projectile") or
                    rule["action"] not in ("effect","heal","hunger","message","action_bar","title","particle")):
                raise ValueError("Target applies to hits and projectile impacts with a targetable action.")
        except ValueError as exc:
            self.status.set(str(exc))
            return
        if rule["action"]=="effect":
            def add(effects):
                for key,data in effects.items():
                    self.insert_rule({**rule,**data,"value":key})
                return True
            EffectsDialog(self.window,self.io,self.connection,self.artwork,{},add,"Add Effects")
        else:
            self.insert_rule(rule)

    def insert_rule(self,r):
        self.rules.append(r)
        when = r["trigger"].replace("_"," ").title()
        value = r.get("value","").removeprefix("minecraft:").replace("_"," ")
        if r["action"]=="command":
            mode="Player" if r.get("requirePermission",True) else "Server grant"
            detail=mode+" /"+r["value"].removeprefix("/")
        elif r["action"]=="effect":
            detail=f"{value.title()} {r.get('level',1)} · {r.get('seconds',1)}s"
        else:
            detail=f"{r['action'].replace('_',' ').title()} {value}"
        self.rule_box.insert("end",f"{when} · {detail} · {r.get('chance',100)}%")

    def modifiers(self):
        page=self.pages["Attributes"]
        self.attr=tk.StringVar(page,"movement_speed")
        self.attribute_box=ttk.Combobox(page,textvariable=self.attr,values=("max_health","movement_speed","luck","scale"))
        self.attribute_box.pack(fill="x")
        self.slot=field(page,"Equipment slot","feet",SLOTS)
        self.mod_value=field(page,"Amount","30")
        self.percent=check(page,"Percentage of base value",True)
        ttk.Button(page,text="Add Attribute",command=self.add_attribute).pack(anchor="w")
        self.attribute_rows=listbox(page)
        ttk.Button(page,text="Remove",command=lambda:self.remove(self.attribute_rows,self.attributes)).pack(anchor="w")

    def add_attribute(self):
        try:
            value=float(self.mod_value.get())
            if not -1000000<=value<=1000000:
                raise ValueError
        except ValueError:
            self.status.set("Enter an amount between -1,000,000 and 1,000,000.")
            return
        self.insert_attr({"attribute":self.attr.get(),"value":value,"percent":self.percent.get(),"slot":self.slot.get()})

    def insert_attr(self,a):
        self.attributes.append(a)
        label=a["attribute"].replace("_"," ").title()
        self.attribute_rows.insert("end",f"{a['value']:+g}{'%' if a['percent'] else ''} {label} · {a['slot']}")

    def access(self):
        page=self.pages["Lifetime & Access"]
        self.life=field(page,"Lifetime","unlimited",("unlimited","wall","held","equipped","inventory","date"))
        self.minutes=field(page,"Minutes","60")
        self.expiry=field(page,"Date YYYY-MM-DD")
        self.clock=field(page,"Local time HH:MM","23:59")
        self.solar=check(page,"Solar Hijri date")
        self.uses=field(page,"Total uses")
        ttk.Label(page,text="Counts ability activations, or hits, breaks and right clicks without abilities.",wraplength=385).pack(anchor="w")
        self.world=field(page,"World")
        self.dimension=field(page,"Dimension","",("","NORMAL","NETHER","THE_END","CUSTOM"))
        self.group=field(page,"LuckPerms group")
        for key,label in (("bound","Soulbound to recipient"),("noDrop","Prevent dropping"),("noChest","Prevent storage"),
                          ("noTransfer","Block drop and storage transfers"),("noEnchant","Block enchanting"),
                          ("noRename","Block anvil changes"),("noRepair","Block repair workstations"),
                          ("keep","Keep on death")):
            self.flags[key]=check(page,label)

    def special_fields(self,item):
        if getattr(self,"detail_item",None)==item:
            return
        self.detail_item=item
        for child in self.details.winfo_children():
            child.destroy()
        self.special={}
        self.contents=[]
        def add(key,label,value="",choices=None):
            self.special[key]=field(self.details,label,value,choices)
        if "potion" in item or "leather_" in item or item.endswith(("firework_rocket","tipped_arrow")):
            add("color","Color (#RRGGBB)")
            def color():
                hex_value=colorchooser.askcolor(parent=self.window)[1]
                if hex_value:
                    self.special["color"].set(hex_value)
            ttk.Button(self.details,text="Pick Color…",command=color).pack(anchor="w")
        if item.endswith("firework_rocket"):
            add("shape","Shape","BALL",("BALL","BALL_LARGE","STAR","BURST","CREEPER"))
            add("power","Flight power")
        if item.endswith("written_book"):
            add("title","Book title")
            add("author","Author")
            ttk.Label(self.details,text="Separate pages with ---").pack(anchor="w")
            self.pages_text=tk.Text(self.details,width=26,height=9)
            self.pages_text.pack(fill="both",expand=True)
        if item.endswith("player_head"):
            add("head","Known player")
        if item.endswith(("boots","leggings","helmet","chestplate")):
            add("trim","Trim pattern")
            add("trimMaterial","Trim material")
        if item.endswith(("banner","shield")):
            add("patterns","Banner layers")
            ttk.Label(self.details,text="Example: blue stripe_top, red cross").pack(anchor="w")
        if item.endswith("compass"):
            add("compass","World X Y Z")
        if item.endswith("shulker_box"):
            self.box_slot=field(self.details,"Slot (1–27)","1")
            self.box_item=field(self.details,"Item ID","diamond")
            self.box_count=field(self.details,"Count","1")
            ttk.Button(self.details,text="Set Slot",command=self.set_slot).pack(anchor="w")
            self.box_rows=listbox(self.details,4)
            ttk.Button(self.details,text="Remove",command=lambda:self.remove(self.box_rows,self.contents)).pack(anchor="w")
        if item.endswith("spawn_egg"):
            add("mobName","Mob name")
            add("mobHealth","Max health")
        add("nutrition","Food points")
        add("saturation","Saturation")
        if "potion" in item or item.endswith("tipped_arrow"):
            ttk.Button(self.details,text="Potion Contents…",command=lambda:EffectsDialog(
                self.window,self.io,self.connection,self.artwork,self.effect_names,self.set_effects,"Potion Contents")).pack(anchor="w")

    def set_effects(self,effects):
        self.effect_names=effects
        return True

    def set_slot(self):
        try:
            slot=integer(self.box_slot.get(),1,27,"Slot")
            amount=integer(self.box_count.get(),1,99,"Count")
        except ValueError as error:
            self.status.set(str(error))
            return
        self.contents=[r for r in self.contents if r["slot"]!=slot]
        self.contents.append({"slot":slot,"amount":amount,"item":self.box_item.get()})
        self.show_contents()

    def show_contents(self):
        self.box_rows.delete(0,"end")
        for r in self.contents:
            self.box_rows.insert("end",f"{r['slot']} · {r['item']} × {r['amount']}")

    def build_payload(self):
        item=self.custom_item.get().strip()
        if ":" not in item:
            item="minecraft:"+item
        payload=give_item_options(item,integer(self.amount.get(),1,2304,"Amount"),self.enchantments)
        s={k:v.get() for k,v in self.flags.items()}
        s.update(name=self.name.get(),lore=list(self.lore),rules=deepcopy(self.rules),attributes=deepcopy(self.attributes),
                 hide=[k for k,v in self.hidden.items() if v.get()],lifetime=self.life.get())
        if self.rarity.get()!="Default":
            s["rarity"]=self.rarity.get()
        for key,var,low,high in (("stack",self.stack,1,99),("damage",self.damage,0,1000000),("uses",self.uses,1,1000000)):
            if var.get():
                s[key]=integer(var.get(),low,high,key)
        if self.life.get() in ("wall","inventory","held","equipped"):
            s["minutes"]=integer(self.minutes.get(),1,525600,"Minutes")
        elif self.life.get()=="date":
            day=exception_date(self.expiry.get(),self.solar.get())
            s["expiry"]=int(datetime.strptime(day+" "+self.clock.get(),"%Y-%m-%d %H:%M").timestamp()*1000)
            if s["expiry"]<=datetime.now().timestamp()*1000:
                raise ValueError("Choose a future date.")
        for key,var in (("group",self.group),("dimension",self.dimension),("world",self.world)):
            if var.get().strip():
                s[key]=var.get().strip()
        if self.detail_item==self.custom_item.get():
            s.update({k:v.get().strip() for k,v in self.special.items() if v.get().strip()})
            if "title" in s:
                s["pages"]=self.pages_text.get("1.0","end-1c")
            if self.contents:
                s["contents"]=deepcopy(self.contents)
            if "potion" in item or item.endswith("tipped_arrow"):
                payload["effects"]=deepcopy(self.effect_names)
        if len(s["rules"])>32 or len(s["attributes"])>32 or len(s["lore"])>32:
            raise ValueError("Use at most 32 abilities, attributes or lore lines.")
        if s.get("nutrition") and "saturation" not in s or "trim" in s and "trimMaterial" not in s:
            raise ValueError("Complete both food or trim fields.")

        payload["studio"]=s
        return payload

    def update_preview(self):
        try:
            payload=self.build_payload()
            s=payload["studio"]
            lines=[s["name"] or display_item_name(payload["item"]), "§7× "+str(payload["amount"])]
            if "rarity" in s:
                lines.append("§d"+s["rarity"].title())
            lines+=s["lore"]
            if "HIDE_ENCHANTS" not in s["hide"]:
                lines += [f"§b{display_item_name(k)} {v}" for k,v in self.enchantments.items()]
            if "HIDE_ATTRIBUTES" not in s["hide"]:
                lines += ["§b"+line for line in self.attribute_rows.get(0,"end")]
            lines+=["§a"+line for line in self.rule_box.get(0,"end")]
            lines+=[f"§a{display_item_name(k)} {v['level']} · {v['seconds']}s" for k,v in payload.get("effects",{}).items()]
            if s["bound"]:
                recipient=self.recipient.get()
                lines.append("§bBound to "+(self.target_label if recipient=="Original selection" else recipient))
            if s["unbreakable"] and "HIDE_UNBREAKABLE" not in s["hide"]:
                lines.append("§9Unbreakable")
            if s["lifetime"]!="unlimited":
                lines.append("§e"+s["lifetime"]+" "+(str(s["minutes"])+" min" if "minutes" in s else self.expiry.get()))
            if "uses" in s:
                lines.append("§eUses: "+str(s["uses"]))
        except ValueError as error:
            lines=[str(error)]
        if getattr(self,"previous",None)!=lines:
            self.previous=lines
            self.preview.configure(state="normal")
            self.preview.delete("1.0","end")
            for line in lines:
                for text,style in reason_runs(line):
                    self.preview.tag_configure("fmt"+style,foreground=COLORS.get(style[:1],("",TEXT))[1],
                                               underline="n" in style,overstrike="m" in style)
                    self.preview.insert("end",text,("fmt"+style,))
                self.preview.insert("end","\n")
            self.preview.configure(state="disabled")
        self.delay("preview",self.update_preview,200)

    def restore(self,payload):
        spec=payload["studio"]
        self.custom_item.set(payload["item"])
        self.item_changed()
        self.amount.set(str(payload["amount"]))
        self.enchantments=dict(payload.get("enchantments",spec.get("enchants",{})))
        self.render_enchantments()
        self.effect_names=deepcopy(payload.get("effects",spec.get("potionEffects",{})))
        for key,var in self.flags.items():
            var.set(bool(spec.get(key,False)))
        for key,var in self.hidden.items():
            var.set(key in spec.get("hide",[]))
        for key,var in {"name":self.name,"damage":self.damage,"stack":self.stack,"uses":self.uses,
                        "group":self.group,"world":self.world,"dimension":self.dimension,**self.special}.items():
            var.set(str(spec.get(key,"BALL" if key=="shape" else "")))
        self.rarity.set(spec.get("rarity","Default"))
        self.life.set(spec.get("lifetime","unlimited"))
        self.minutes.set(str(spec.get("minutes",60)))
        if self.life.get()=="date":
            date=datetime.fromtimestamp(spec["expiry"]/1000)
            self.expiry.set(date.strftime("%Y-%m-%d"))
            self.clock.set(date.strftime("%H:%M"))
            self.solar.set(False)
        if "title" in self.special:
            self.pages_text.delete("1.0","end")
            self.pages_text.insert("end",spec.get("pages",""))
        if payload["item"].endswith("shulker_box"):
            self.contents=deepcopy(spec.get("contents",[]))
            self.show_contents()
        for box,entries,add,key in ((self.lore_box,self.lore,self.add_line,"lore"),
                                    (self.rule_box,self.rules,self.insert_rule,"rules"),
                                    (self.attribute_rows,self.attributes,self.insert_attr,"attributes")):
            box.delete(0,"end")
            entries.clear()
            for row in spec.get(key,[]):
                add(deepcopy(row))

    def library_page(self):
        page=self.pages["Library & Kits"]
        self.query=field(page,"Search library")
        self.library_rows=listbox(page,5)
        self.library_rows.bind("<Double-1>",lambda e:self.load_template())
        self.query.trace_add("write",lambda *_:self.library_refresh())
        for actions in ((("Load",self.load_template),("Duplicate",self.duplicate),("Delete",self.delete)),
                        (("Import…",self.import_file),("Export…",self.export_file),("Add to Kit",self.add_kit))):
            bar=ttk.Frame(page)
            bar.pack(fill="x")
            for label,command in actions:
                ttk.Button(bar,text=label,command=command).pack(side="left",padx=1)
        ttk.Label(page,text="Kit contents").pack(anchor="w")
        self.kit_rows=listbox(page,3)
        ttk.Button(page,text="Remove",command=lambda:self.remove(self.kit_rows,self.kit)).pack(side="left")
        ttk.Button(page,text="Save Kit…",command=self.save_kit).pack(side="left")
        if not self.initial:
            ttk.Button(page,text="Give Kit",command=self.give_kit).pack(side="right")
        self.library_refresh()

    def library_refresh(self):
        self.library_rows.delete(0,"end")
        self.filtered_library={}
        entries={**self.saved,**{f"Recent {i+1} · {v['item']}":v for i,v in enumerate(self.history)}}
        for name,value in entries.items():
            if self.query.get().casefold() in name.casefold():
                self.filtered_library[name]=value
                self.library_rows.insert("end",name)

    def chosen(self):
        if idx:=self.library_rows.curselection():
            return list(self.filtered_library)[idx[0]]
        return None

    def read_library(self):
        if self.library.exists():
            try:
                data=json.loads(self.library.read_text(encoding="utf-8"))
                self.saved=data["templates"]
                self.history=data["history"]
            except (ValueError,OSError,TypeError,KeyError):
                self.status.set("Cannot read the template library.")
                self.library=self.library.with_suffix(".recovered.json")

    def persist(self):
        try:
            self.library.parent.mkdir(parents=True,exist_ok=True)
            with atomic_text(self.library,"utf-8",None) as fp:
                json.dump({"templates":self.saved,"history":self.history},fp,ensure_ascii=False,indent=2)
        except OSError as exc:
            self.status.set(str(exc))
            return
        self.library_refresh()

    def save_as(self,data):
        name=simpledialog.askstring("Save to Library","Folder / name",parent=self.window)
        if not name or not name.strip():
            return
        name=name.strip()
        if name in self.saved and not messagebox.askyesno("Replace Template",f"Replace {name}?",parent=self.window):
            return
        self.saved[name]=deepcopy(data)
        self.persist()

    def save_template(self):
        try:
            self.save_as(self.build_payload())
        except ValueError as exc:
            self.status.set(str(exc))

    def load_template(self):
        if name:=self.chosen():
            data=self.filtered_library[name]
            if "kit" in data:
                self.kit=deepcopy(data["kit"])
                self.render_kit()
            elif self.initial and self.initial["item"]!=data["item"]:
                self.status.set("Use the same item type when editing a slot.")
            else:
                self.restore(data)
                self.section.set("General")
                self.switch()

    def duplicate(self):
        if name:=self.chosen():
            self.save_as(self.filtered_library[name])

    def delete(self):
        name=self.chosen()
        if name and messagebox.askyesno("Delete",f"Delete {name}?",default="no",parent=self.window):
            if name in self.saved:
                del self.saved[name]
            else:
                self.history.remove(self.filtered_library[name])
            self.persist()

    def add_kit(self):
        if name:=self.chosen():
            data=self.filtered_library[name]
            if "kit" not in data and len(self.kit)<27:
                self.kit.append(deepcopy(data))
                self.render_kit()

    def render_kit(self):
        self.kit_rows.delete(0,"end")
        for child in self.kit:
            self.kit_rows.insert("end",f"{child['item']} × {child['amount']}")

    def save_kit(self):
        if self.kit:
            self.save_as({"kit":self.kit})

    def give_kit(self):
        if self.kit and messagebox.askyesno("Give Kit",f"Give all {len(self.kit)} entries?",parent=self.window):
            self.send({"kit":self.kit})

    def export_file(self):
        if name:=self.chosen():
            path=filedialog.asksaveasfilename(parent=self.window,defaultextension=".json")
            if path:
                try:
                    with atomic_text(Path(path),"utf-8",None) as fp:
                        json.dump(self.filtered_library[name],fp,ensure_ascii=False,indent=2)
                except OSError as exc:
                    self.status.set(str(exc))

    def import_file(self):
        path=filedialog.askopenfilename(parent=self.window,filetypes=[("Item Studio","*.json")])
        if not path:
            return
        try:
            if Path(path).stat().st_size>60000:
                raise ValueError
            data=json.loads(Path(path).read_text(encoding="utf-8"))
            rows=data.get("kit",[data])
            if not isinstance(rows,list) or not 1<=len(rows)<=27 or "kit" in data and set(data)!={"kit"}:
                raise ValueError
            for item in rows:
                if set(item)-{"item","amount","studio","effects","enchantments"} or not isinstance(item["studio"],dict):
                    raise ValueError
                give_item_options(item["item"],item["amount"],item.get("enchantments"))
                s=item["studio"]
                if not all(isinstance(line,str) for line in s.get("lore",[])):
                    raise ValueError
                for rule in s.get("rules",[]):
                    if rule["trigger"] not in TRIGGERS or rule["action"] not in (set(ACTIONS)-{"Run Command"})|{"command"}:
                        raise ValueError
                    if rule["action"]=="command" and (not isinstance(rule.get("requirePermission",True),bool)
                            or rule.get("target")!="self" or not isinstance(rule.get("value"),str)
                            or not rule["value"].isprintable() or len(rule["value"])>256):
                        raise ValueError
                for a in s.get("attributes",[]):
                    if not isinstance(a["value"],(int,float)) or a["slot"] not in SLOTS or not a["attribute"] or "percent" not in a:
                        raise ValueError
            self.save_as(data)
        except (KeyError,OSError,TypeError,ValueError,AttributeError,RecursionError):
            self.status.set("Invalid Item Studio file.")

    def submit(self,copy=False):
        try:
            data=self.build_payload()
            if self.initial and not copy:
                data.update(editSlot=self.initial["editSlot"],revision=self.initial["revision"])
                if data["amount"]!=self.initial["amount"]:
                    raise ValueError("Keep the original amount when editing a slot.")
            self.send(data)
        except ValueError as exc:
            self.status.set(str(exc))

    def send(self,data):
        if len(json.dumps(data,ensure_ascii=False).encode())>60000:
            self.status.set("Reduce the kit or item size before sending.")
            return
        commands=[r for row in data.get("kit",[data]) for r in row["studio"].get("rules",[]) if r["action"]=="command"]
        if commands:
            summary="\n".join(f"{r['trigger']} /{r['value'].removeprefix('/')} ({'player permission' if r.get('requirePermission',True) else 'server grant'})" for r in commands)
            if not messagebox.askyesno("Confirm item commands","Run as the item user?\n"+summary,parent=self.window,default="no"):
                return
        if self.on_submit(data,self.recipient.get()):
            if "kit" not in data:
                self.history.insert(0,{k:v for k,v in data.items() if k not in ("editSlot","revision")})
                self.history=self.history[:12]
                self.persist()
            self.close()
        else:
            self.status.set("Check the player and your management access.")
