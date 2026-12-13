"""Online players table with an 'All'/Selected bulk row and 8 Minecraft-icon action buttons."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
import tkinter as tk
from tkinter import ttk

from PIL import Image, ImageDraw, ImageTk

from .item_icons import ItemIcons
from .mc_assets import load_checkbox_sprite
from .operator_bridge import OperatorPlayer
from .operator_tools import player_details, remaining_time
from .theme import (
    BORDER,
    GOLD,
    PANEL_BG,
    ROW_ALT,
    ROW_BG,
    SELECTED,
    TEXT,
    TOOLTIP_BG,
    TOOLTIP_BORDER,
    pixel_size,
    resolve_font_family,
)

# Action buttons shown alongside each online player:
# (action_key, primary_item, fallback_item, single_tooltip, group_tooltip)
PLAYER_ACTIONS: tuple[tuple[str, str, str, str, str], ...] = (
    ("op", "minecraft:nether_star", "minecraft:gold_ingot", "Make Player Operator", "Make All / Selected Operators"),
    ("ban", "minecraft:barrier", "minecraft:redstone", "Ban Player", "Ban All / Selected"),
    ("kick", "minecraft:iron_boots", "minecraft:leather_boots", "Kick Player", "Kick All / Selected"),
    ("jail", "minecraft:iron_bars", "minecraft:iron_chain", "Jail Player", "Jail All / Selected"),
    ("inventory", "minecraft:chest", "minecraft:barrel", "Open Inventory", "Browse Inventories"),
    ("teleport", "minecraft:ender_pearl", "minecraft:compass", "Teleport Player", "Teleport All / Selected"),
    ("give_item", "minecraft:bundle", "minecraft:chest", "GiveItem", "GiveItem to All / Selected"),
    ("attribute", "minecraft:command_block", "minecraft:comparator", "Attributes", "Attributes (All / Selected)"),
    ("effects", "minecraft:potion", "minecraft:glass_bottle", "Potion Effects", "Potion Effects (All / Selected)"),
)

_COL_WIDTHS = {
    "check": 28,
    "avatar": 66,
    "player": 134,
    "actions": 286,
    "ping": 58,
    "mode": 98,
    "remaining": 88,
    "last_login": 116,
    "role": 86,
    "playtime": 82,
}

_BTN_BG = "#3D3D3D"
_BTN_BORDER = "#6A6A6A"
_OP_BTN_BG = "#5C4A14"
_OP_BTN_BORDER = "#E0B422"
_JAIL_BTN_BG = _OP_BTN_BG
_JAIL_BTN_BORDER = _OP_BTN_BORDER


class MinecraftTooltip:
    """Floating dark-purple Minecraft item tooltip shown on icon button hover."""

    def __init__(self, root: tk.Misc, font_family: str) -> None:
        self.root = root
        self.font_family = font_family
        self.popup: tk.Toplevel | None = None

    def show(self, widget: tk.Misc, text: str, *, row=None) -> None:
        self.hide()
        if not text or not widget.winfo_exists():
            return
        popup = tk.Toplevel(self.root)
        popup.withdraw()
        popup.overrideredirect(True)
        popup.attributes("-topmost", True)
        popup.configure(background=TOOLTIP_BG)
        outer = tk.Frame(popup, background=TOOLTIP_BG, padx=1, pady=1)
        outer.pack()
        border = tk.Frame(outer, background=TOOLTIP_BORDER, padx=1, pady=1)
        border.pack()
        inner = tk.Frame(border, background=TOOLTIP_BG, padx=6, pady=2)
        inner.pack()
        tk.Label(
            inner, text=text, background=TOOLTIP_BG, foreground=TEXT,
            font=(self.font_family, 9), wraplength=420 if row else 0, justify="left",
        ).pack()
        popup.update_idletasks()
        x = widget.winfo_rootx() + widget.winfo_width() // 2 - popup.winfo_reqwidth() // 2
        y = widget.winfo_rooty() - popup.winfo_reqheight() - 4
        if y < 0:
            y = widget.winfo_rooty() + widget.winfo_height() + 4
        if row:
            _, row_y, _, row_height = row
            x = min(widget.winfo_pointerx(), widget.winfo_screenwidth() - popup.winfo_reqwidth())
            y = widget.winfo_rooty() + row_y + row_height + 4
            if y + popup.winfo_reqheight() > widget.winfo_screenheight():
                y = widget.winfo_rooty() + row_y - popup.winfo_reqheight() - 4
        popup.geometry(f"+{max(0, x)}+{y}")
        popup.deiconify()
        self.popup = popup

    def hide(self, _event=None) -> None:
        if self.popup is not None and self.popup.winfo_exists():
            self.popup.destroy()
        self.popup = None


class OnlinePlayersTable(ttk.Frame):
    """Scrollable Minecraft-styled Online Players table with 'All'/Subset row and 8 icon actions."""

    def __init__(
        self,
        parent: tk.Misc,
        game_directory: Path,
        fallback_avatar: ImageTk.PhotoImage,
        *,
        on_action: Callable[[str, OperatorPlayer | tuple[OperatorPlayer, ...] | None], None],
        on_select: Callable[[OperatorPlayer | None], None],
        on_role: Callable[[OperatorPlayer], None],
        on_menu: Callable[[tk.Event, OperatorPlayer | None], None],
    ) -> None:
        super().__init__(parent)
        self.game_directory = game_directory
        self.fallback_avatar = fallback_avatar
        self.on_action = on_action
        self.on_select = on_select
        self.on_role = on_role
        self.on_menu = on_menu
        self.font_family = resolve_font_family(self)
        self.tooltip = MinecraftTooltip(self.winfo_toplevel(), self.font_family)

        self.players: tuple[OperatorPlayer, ...] = ()
        self.players_by_uuid: dict[str, OperatorPlayer] = {}
        self.avatars: dict[str, ImageTk.PhotoImage] = {}
        self.checked_uuids: set[str] = set()
        self.selected_uuid: str | None = None
        self.action_states: dict[str, bool] = {key: False for key, *_ in PLAYER_ACTIONS}
        self._last_signature: tuple | None = None
        self._row_frames: dict[str, tk.Frame] = {}
        self._avatar_labels: dict[str, tk.Label] = {}
        self._check_labels: dict[str, tk.Label] = {}
        self._all_name_label: tk.Label | None = None
        self._all_check_label: tk.Label | None = None
        self._all_action_buttons: dict[str, tk.Label] = {}
        self._row_action_buttons: dict[str, dict[str, tk.Label]] = {}

        self._load_static_icons()
        self._build_ui()

    def _load_static_icons(self) -> None:
        self.chk_off = ImageTk.PhotoImage(load_checkbox_sprite(False, game_directory=self.game_directory), master=self)
        self.chk_on = ImageTk.PhotoImage(load_checkbox_sprite(True, game_directory=self.game_directory), master=self)

        # Load real 18x18 Minecraft item icons for all 8 actions + beacon for "All"
        loader = ItemIcons(self.game_directory, "26.3")
        to_load: list[str] = ["minecraft:beacon"]
        for _, primary, fallback, _, _ in PLAYER_ACTIONS:
            to_load.extend((primary, fallback))
        loaded = loader.load(tuple(dict.fromkeys(to_load)))

        beacon_pil = loaded.get("minecraft:beacon")
        self.all_icon = ImageTk.PhotoImage(
            beacon_pil.resize((20, 20), Image.Resampling.NEAREST) if beacon_pil else self._fallback_square("#55FFFF"),
            master=self,
        )

        self.action_icons_normal: dict[str, ImageTk.PhotoImage] = {}
        self.action_icons_dim: dict[str, ImageTk.PhotoImage] = {}
        palette_fallbacks = {
            "op": "#FFFF55", "ban": "#AA0000", "kick": "#FF5555", "jail": "#888888",
            "inventory": "#C6924E", "teleport": "#34D8B8", "give_item": "#C56BFF", "attribute": "#FFAA00",
        }
        for key, primary, fallback, _, _ in PLAYER_ACTIONS:
            pil_img = loaded.get(primary) or loaded.get(fallback)
            if pil_img is None:
                pil_img = self._fallback_square(palette_fallbacks.get(key, "#CCCCCC"))
            small = pil_img.resize((18, 18), Image.Resampling.NEAREST).convert("RGBA")
            self.action_icons_normal[key] = ImageTk.PhotoImage(small, master=self)
            r, g, b, a = small.split()
            dim_rgb = Image.merge("RGB", (r, g, b)).point(lambda v: int(v * 0.42))
            dr, dg, db = dim_rgb.split()
            dim_img = Image.merge("RGBA", (dr, dg, db, a.point(lambda v: int(v * 0.65))))
            self.action_icons_dim[key] = ImageTk.PhotoImage(dim_img, master=self)

    @staticmethod
    def _fallback_square(color: str) -> Image.Image:
        img = Image.new("RGBA", (18, 18), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        d.rectangle((2, 2, 15, 15), fill=color, outline="#000000")
        return img

    def _build_ui(self) -> None:
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)

        outer = tk.Frame(self, background="#000000", relief="solid", borderwidth=1)
        outer.grid(row=0, column=0, sticky="nsew")
        outer.columnconfigure(0, weight=1)
        outer.rowconfigure(1, weight=1)

        # Horizontal + Vertical scrollable canvas containing Header + Rows together
        self.canvas = tk.Canvas(outer, background=ROW_BG, highlightthickness=0, borderwidth=0)
        self.canvas.grid(row=0, column=0, rowspan=2, sticky="nsew")
        vbar = ttk.Scrollbar(outer, orient="vertical", command=self.canvas.yview)
        vbar.grid(row=0, column=1, rowspan=2, sticky="ns")
        hbar = ttk.Scrollbar(outer, orient="horizontal", command=self.canvas.xview)
        hbar.grid(row=2, column=0, sticky="ew")
        self.canvas.configure(yscrollcommand=vbar.set, xscrollcommand=hbar.set)

        self.inner = tk.Frame(self.canvas, background=ROW_BG)
        self._canvas_win = self.canvas.create_window((0, 0), window=self.inner, anchor="nw")
        self.inner.bind("<Configure>", self._sync_scrollregion)
        self.canvas.bind("<Configure>", self._on_canvas_resize)
        self.canvas.bind("<MouseWheel>", self._on_mousewheel)
        self.inner.bind("<MouseWheel>", self._on_mousewheel)

        self._build_header()

    def _sync_scrollregion(self, _event=None) -> None:
        self.canvas.configure(scrollregion=self.canvas.bbox("all"))

    def _on_canvas_resize(self, event: tk.Event) -> None:
        req = self.inner.winfo_reqwidth()
        self.canvas.itemconfigure(self._canvas_win, width=max(event.width, req))

    def _on_mousewheel(self, event: tk.Event) -> None:
        if self.inner.winfo_reqheight() > self.canvas.winfo_height():
            self.canvas.yview_scroll(int(-1 * (event.delta / 120)), "units")

    def _build_header(self) -> None:
        header = tk.Frame(self.inner, background=BORDER, relief="flat", borderwidth=1)
        header.pack(fill="x")
        cols = (
            ("check", ""),
            ("avatar", "Avatar"),
            ("player", "Player"),
            ("actions", "Actions"),
            ("ping", "Ping"),
            ("mode", "Game Mode"),
            ("remaining", "Time Left"),
            ("last_login", "Last Login"),
            ("role", "Role"),
            ("playtime", "Playtime"),
        )
        for col, title in cols:
            w = pixel_size(self, _COL_WIDTHS[col])
            expand_col = col == "playtime"
            cell = tk.Frame(header, width=w, height=pixel_size(self, 26), background=PANEL_BG,
                            highlightbackground=BORDER, highlightthickness=1)
            cell.pack_propagate(False)
            cell.pack(side="left", fill="both" if expand_col else "y", expand=expand_col)
            if title:
                lbl = tk.Label(
                    cell, text=title, background=PANEL_BG, foreground=TEXT,
                    font=(self.font_family, 9, "bold"), anchor="w" if col != "ping" else "e", padx=4,
                )
                lbl.pack(fill="both", expand=True)

        self.rows_host = tk.Frame(self.inner, background=ROW_BG)
        self.rows_host.pack(fill="both", expand=True)

    def _bind_scroll(self, widget: tk.Misc) -> None:
        widget.bind("<MouseWheel>", self._on_mousewheel, add="+")

    def set_action_states(self, states: dict[str, bool]) -> None:
        if states == self.action_states:
            return
        self.action_states = dict(states)
        self._update_all_action_buttons()
        for uid, btns in self._row_action_buttons.items():
            player = self.players_by_uuid.get(uid)
            for key, btn in btns.items():
                enabled = self.action_states.get(key, False)
                btn.configure(image=self.action_icons_normal[key] if enabled else self.action_icons_dim[key])
                if key == "op" and player is not None:
                    btn.configure(
                        background=_OP_BTN_BG if player.op else _BTN_BG,
                        highlightbackground=_OP_BTN_BORDER if player.op else _BTN_BORDER,
                    )
                elif key == "jail" and player is not None:
                    btn.configure(
                        background=_JAIL_BTN_BG if player.jailed else _BTN_BG,
                        highlightbackground=_JAIL_BTN_BORDER if player.jailed else _BTN_BORDER,
                    )

    def set_players(
        self,
        players: tuple[OperatorPlayer, ...],
        avatars: dict[str, ImageTk.PhotoImage],
        action_states: dict[str, bool],
    ) -> None:
        self.avatars = dict(avatars)
        self.action_states = dict(action_states)
        self.players = players
        self.players_by_uuid = {p.uuid: p for p in players}
        self.checked_uuids.intersection_update(self.players_by_uuid)
        if self.selected_uuid not in self.players_by_uuid:
            self.selected_uuid = None

        signature = (
            tuple(
                (p.uuid, p.name, p.op, p.jailed, p.frozen)
                for p in players
            ),
            tuple(sorted(self.action_states.items())),
        )
        if signature == self._last_signature:
            self.update_avatars(avatars)
            for player in players:
                for column, value in self._player_values(player):
                    label = self._value_labels[player.uuid, column]
                    if label.cget("text") != value:
                        label.configure(text=value)
            return
        self._last_signature = signature
        self._rebuild_rows()

    def update_avatars(self, avatars: dict[str, ImageTk.PhotoImage]) -> None:
        self.avatars = dict(avatars)
        for uid, lbl in self._avatar_labels.items():
            if lbl.winfo_exists():
                lbl.configure(image=self.avatars.get(uid) or self.fallback_avatar)

    def _rebuild_rows(self) -> None:
        self.tooltip.hide()
        for child in self.rows_host.winfo_children():
            child.destroy()
        self._value_labels: dict[tuple[str, str], tk.Label] = {}
        self._row_frames.clear()
        self._avatar_labels.clear()
        self._check_labels.clear()
        self._row_action_buttons.clear()
        self._all_action_buttons.clear()

        # Row 0: Always present right after column headers — "All" / "Selected (N)" bulk row
        self._build_all_row()

        # Divider
        tk.Frame(self.rows_host, height=1, background="#554B24").pack(fill="x")

        # Player rows
        for idx, player in enumerate(self.players):
            self._build_player_row(idx, player)

        self._refresh_check_visuals()
        self._sync_scrollregion()

    def _make_cell(self, row: tk.Frame, width: int, bg: str, *, expand: bool = False) -> tk.Frame:
        cell = tk.Frame(row, width=pixel_size(self, width), height=pixel_size(self, 32), background=bg)
        cell.pack_propagate(False)
        cell.pack(side="left", fill="both" if expand else "y", expand=expand)
        self._bind_scroll(cell)
        return cell

    def _build_icon_buttons(
        self,
        parent: tk.Frame,
        bg: str,
        player: OperatorPlayer | None,
        store: dict[str, tk.Label],
    ) -> None:
        strip = tk.Frame(parent, background=bg)
        strip.pack(fill="both", expand=True, padx=2, pady=3)
        self._bind_scroll(strip)
        for key, _, _, single_tip, group_tip in PLAYER_ACTIONS:
            enabled = self.action_states.get(key, False)
            is_op = bool(player is not None and player.op and key == "op")
            is_jailed = bool(player is not None and player.jailed and key == "jail")
            btn_bg = _OP_BTN_BG if is_op else (_JAIL_BTN_BG if is_jailed else _BTN_BG)
            border_color = _OP_BTN_BORDER if is_op else (_JAIL_BTN_BORDER if is_jailed else _BTN_BORDER)
            btn = tk.Label(
                strip,
                image=self.action_icons_normal[key] if enabled else self.action_icons_dim[key],
                background=btn_bg,
                highlightthickness=1,
                highlightbackground=border_color,
                borderwidth=0,
                padx=0,
                pady=0,
                width=25,
                height=22,
                cursor="hand2" if enabled else "arrow",
            )
            btn.pack(side="left", padx=1)
            self._bind_scroll(btn)
            store[key] = btn

            def on_enter(_e, w=btn, k=key, p=player):
                if self.action_states.get(k, False):
                    w.configure(background=SELECTED, highlightbackground="#FFFFFF")
                tip = self._tooltip_for(k, p)
                self.tooltip.show(w, tip)

            def on_leave(_e, w=btn, k=key, p=player):
                op_active = bool(p is not None and p.op and k == "op")
                jail_active = bool(p is not None and p.jailed and k == "jail")
                w.configure(
                    background=_OP_BTN_BG if op_active else (_JAIL_BTN_BG if jail_active else _BTN_BG),
                    highlightbackground=_OP_BTN_BORDER if op_active else (_JAIL_BTN_BORDER if jail_active else _BTN_BORDER),
                )
                self.tooltip.hide()

            def on_click(_e, k=key, p=player):
                self.tooltip.hide()
                if not self.action_states.get(k, False):
                    return
                if p is not None:
                    self._select_uuid(p.uuid)
                    self.on_action(k, self.players_by_uuid[p.uuid])
                else:
                    self.on_action(k, self.bulk_target())

            btn.bind("<Enter>", on_enter)
            btn.bind("<Leave>", on_leave)
            btn.bind("<Button-1>", on_click)

    def _tooltip_for(self, key: str, player: OperatorPlayer | None) -> str:
        for k, _, _, single_tip, group_tip in PLAYER_ACTIONS:
            if k == key:
                if player is None:
                    count = len(self.checked_uuids)
                    if count:
                        return f"{group_tip.split(' / ')[0]} ({count} selected)"
                    return group_tip.replace(" / Selected", "")
                if key == "op" and player.op:
                    return f"Remove Operator ({player.name})"
                if key == "op":
                    return f"Make {player.name} Operator"
                if key == "jail" and player.jailed:
                    return f"Jail / Unjail ({player.name} — Jailed)"
                return f"{single_tip} ({player.name})"
        return ""

    def _build_all_row(self) -> None:
        bg = "#1D1A12"
        row = tk.Frame(self.rows_host, background=bg, height=32)
        row.pack(fill="x")
        self._bind_scroll(row)

        chk_cell = self._make_cell(row, _COL_WIDTHS["check"], bg)
        self._all_check_label = tk.Label(chk_cell, image=self.chk_off, background=bg, cursor="hand2")
        self._all_check_label.pack(expand=True)
        self._all_check_label.bind("<Button-1>", lambda _e: self._toggle_all_checked())

        av_cell = self._make_cell(row, _COL_WIDTHS["avatar"], bg)
        av_lbl = tk.Label(av_cell, image=self.all_icon, background=bg)
        av_lbl.pack(expand=True)

        name_cell = self._make_cell(row, _COL_WIDTHS["player"], bg)
        self._all_name_label = tk.Label(
            name_cell, text="All", background=bg, foreground=GOLD,
            font=(self.font_family, 9, "bold"), anchor="w", padx=6,
        )
        self._all_name_label.pack(fill="both", expand=True)

        act_cell = self._make_cell(row, _COL_WIDTHS["actions"], bg)
        self._build_icon_buttons(act_cell, bg, None, self._all_action_buttons)

        count_text = f"{len(self.players)} online" if self.players else "0 online"
        for col, txt in (
            ("ping", "—"),
            ("mode", "Bulk"),
            ("remaining", count_text),
            ("last_login", "—"),
            ("role", "—"),
            ("playtime", "—"),
        ):
            c = self._make_cell(row, _COL_WIDTHS[col], bg, expand=(col == "playtime"))
            lbl = tk.Label(
                c, text=txt, background=bg, foreground="#B8B8B8",
                font=(self.font_family, 9), anchor="e" if col == "ping" else "w", padx=5,
            )
            lbl.pack(fill="both", expand=True)
            lbl.bind("<Button-3>", lambda e: self.on_menu(e, None))
        for w in (row, av_lbl, self._all_name_label):
            w.bind("<Button-3>", lambda e: self.on_menu(e, None))

    def _build_player_row(self, idx: int, player: OperatorPlayer) -> None:
        is_sel = player.uuid == self.selected_uuid
        bg = SELECTED if is_sel else (ROW_ALT if idx % 2 else ROW_BG)
        row = tk.Frame(self.rows_host, background=bg, height=32)
        row.pack(fill="x")
        self._row_frames[player.uuid] = row
        self._bind_scroll(row)

        chk_cell = self._make_cell(row, _COL_WIDTHS["check"], bg)
        chk_lbl = tk.Label(chk_cell, image=self.chk_off, background=bg, cursor="hand2")
        chk_lbl.pack(expand=True)
        chk_lbl.bind("<Button-1>", lambda _e, uid=player.uuid: self._toggle_player_checked(uid))
        self._check_labels[player.uuid] = chk_lbl

        av_cell = self._make_cell(row, _COL_WIDTHS["avatar"], bg)
        av_lbl = tk.Label(av_cell, image=self.avatars.get(player.uuid) or self.fallback_avatar, background=bg)
        av_lbl.pack(expand=True)
        self._avatar_labels[player.uuid] = av_lbl

        name_cell = self._make_cell(row, _COL_WIDTHS["player"], bg)
        display_name = f"{player.name} [OP]" if player.op else player.name
        name_lbl = tk.Label(
            name_cell, text=display_name, background=bg,
            foreground=GOLD if player.op else TEXT,
            font=(self.font_family, 9, "bold" if player.op else "normal"),
            anchor="w", padx=6,
        )
        name_lbl.pack(fill="both", expand=True)

        act_cell = self._make_cell(row, _COL_WIDTHS["actions"], bg)
        row_btns: dict[str, tk.Label] = {}
        self._build_icon_buttons(act_cell, bg, player, row_btns)
        self._row_action_buttons[player.uuid] = row_btns

        clickable_widgets: list[tk.Widget] = [row, av_cell, av_lbl, name_cell, name_lbl]
        for col, txt in self._player_values(player):
            c = self._make_cell(row, _COL_WIDTHS[col], bg, expand=(col == "playtime"))
            lbl = tk.Label(
                c, text=txt, background=bg, foreground=TEXT,
                font=(self.font_family, 9), anchor="e" if col == "ping" else "w", padx=5,
                cursor="hand2" if col == "role" else "arrow",
            )
            self._value_labels[player.uuid, col] = lbl
            lbl.pack(fill="both", expand=True)
            if col == "role":
                lbl.bind("<Button-1>", lambda _e, uid=player.uuid: (self._select_uuid(uid), self.on_role(self.players_by_uuid[uid])))
            else:
                clickable_widgets.append(lbl)

        for w in clickable_widgets:
            w.bind("<Button-1>", lambda _e, uid=player.uuid: self._select_uuid(uid))
        for w in (*clickable_widgets, self._value_labels[player.uuid, "role"]):
            w.bind("<Button-3>", lambda e, uid=player.uuid: (self._select_uuid(uid), self.on_menu(e, self.players_by_uuid[uid])))

    @staticmethod
    def _player_values(player: OperatorPlayer) -> tuple[tuple[str, str], ...]:
        rem = remaining_time(player)
        last_login, role, playtime = player_details(player)
        return (
            ("ping", str(player.ping)),
            ("mode", player.mode.title() if player.mode else "—"),
            ("remaining", rem),
            ("last_login", last_login),
            ("role", role),
            ("playtime", playtime),
        )

    def _select_uuid(self, uuid: str | None) -> None:
        if uuid == self.selected_uuid:
            if uuid is not None:
                self.on_select(self.selected_player())
            return
        self.selected_uuid = uuid
        for idx, p in enumerate(self.players):
            row = self._row_frames.get(p.uuid)
            if row is None or not row.winfo_exists():
                continue
            bg = SELECTED if p.uuid == uuid else (ROW_ALT if idx % 2 else ROW_BG)
            self._recolor_row(row, bg)
        self.on_select(self.selected_player())

    def _recolor_row(self, row: tk.Frame, bg: str) -> None:
        row.configure(background=bg)
        for child in row.winfo_children():
            if isinstance(child, tk.Frame):
                child.configure(background=bg)
                for sub in child.winfo_children():
                    if isinstance(sub, tk.Label):
                        sub.configure(background=bg)

    def _toggle_player_checked(self, uuid: str) -> None:
        if uuid in self.checked_uuids:
            self.checked_uuids.remove(uuid)
        else:
            self.checked_uuids.add(uuid)
        self._refresh_check_visuals()

    def _toggle_all_checked(self) -> None:
        if self.players and len(self.checked_uuids) == len(self.players):
            self.checked_uuids.clear()
        else:
            self.checked_uuids = {p.uuid for p in self.players}
        self._refresh_check_visuals()

    def _refresh_check_visuals(self) -> None:
        all_checked = bool(self.players) and len(self.checked_uuids) == len(self.players)
        if self._all_check_label is not None and self._all_check_label.winfo_exists():
            self._all_check_label.configure(image=self.chk_on if all_checked else self.chk_off)
        if self._all_name_label is not None and self._all_name_label.winfo_exists():
            n = len(self.checked_uuids)
            if n > 0:
                self._all_name_label.configure(text=f"Selected ({n})", foreground="#55FFFF")
            else:
                self._all_name_label.configure(text="All", foreground=GOLD)
        for uid, lbl in self._check_labels.items():
            if lbl.winfo_exists():
                lbl.configure(image=self.chk_on if uid in self.checked_uuids else self.chk_off)

    def _update_all_action_buttons(self) -> None:
        for key, btn in self._all_action_buttons.items():
            if btn.winfo_exists():
                enabled = self.action_states.get(key, False)
                btn.configure(image=self.action_icons_normal[key] if enabled else self.action_icons_dim[key])

    def bulk_target(self) -> tuple[OperatorPlayer, ...] | None:
        """Return selected player subset if checkboxes are ticked, or None for ALL online players."""
        if not self.checked_uuids:
            return None
        chosen = tuple(p for p in self.players if p.uuid in self.checked_uuids)
        return chosen if chosen else None

    def selected_player(self) -> OperatorPlayer | None:
        if self.selected_uuid is None:
            return None
        return self.players_by_uuid.get(self.selected_uuid)
