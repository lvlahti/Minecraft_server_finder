"""Minecraft Java Edition desktop theme engine for Tkinter/ttk."""

from __future__ import annotations

import ctypes
import os
from pathlib import Path
import random
import sys
import tkinter as tk
from tkinter import font, ttk

from PIL import Image, ImageDraw, ImageTk

# Classic Minecraft Menu & Multiplayer palette
FACE = "#2B1E16"
PANEL_BG = "#1E1611"
LIGHT = "#5C4738"
SHADOW = "#0C0907"
BORDER = "#555555"
BORDER_DARK = "#000000"

TEXT = "#FFFFFF"
TEXT_MUTED = "#B8B8B8"
GOLD = "#FFFF55"
HOVER_TEXT = "#FFFFA0"
SELECTED = "#2B3E66"
XP_GREEN = "#80FF20"
DANGER = "#FF5555"

ROW_BG = "#0E0E0E"
ROW_ALT = "#191919"
INPUT_BG = "#000000"
INPUT_DISABLED = "#1A1A1A"
INPUT_READONLY = "#141414"

# Vanilla Minecraft Inventory GUI palette
INV_BG = "#C6C6C6"
INV_BORDER_LIGHT = "#FFFFFF"
INV_BORDER_DARK = "#555555"
INV_SLOT_BG = "#8B8B8B"
INV_SLOT_SHADOW = "#373737"
INV_SLOT_LIGHT = "#FFFFFF"
INV_TEXT = "#404040"
INV_SILHOUETTE = "#6A6A6A"
TOOLTIP_BG = "#100010"
TOOLTIP_BORDER = "#5000FF"
TOOLTIP_BORDER_DARK = "#28007F"

_LOADED_FONT_FAMILY: str | None = None
_FONT_FILES_REGISTERED = False


def _fonts_directory() -> Path:
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
    return base / "assets" / "fonts"


def load_minecraft_font() -> str:
    """Register bundled Monocraft fonts privately on Windows and return the font family."""
    global _LOADED_FONT_FAMILY, _FONT_FILES_REGISTERED
    if _LOADED_FONT_FAMILY is not None:
        return _LOADED_FONT_FAMILY

    fonts_dir = _fonts_directory()
    font_files = sorted(
        [*fonts_dir.glob("*.ttf"), *fonts_dir.glob("*.ttc"), *fonts_dir.glob("*.otf")]
    ) if fonts_dir.is_dir() else []

    loaded = 0
    if os.name == "nt" and font_files and not _FONT_FILES_REGISTERED:
        gdi32 = ctypes.windll.gdi32
        FR_PRIVATE = 0x10
        for path in font_files:
            try:
                loaded += gdi32.AddFontResourceExW(str(path), FR_PRIVATE, 0)
            except OSError:
                pass
        _FONT_FILES_REGISTERED = True

    if loaded > 0:
        _LOADED_FONT_FAMILY = "Monocraft"
    else:
        # Check if Monocraft is already installed on the system, otherwise use a crisp monospace fallback.
        _LOADED_FONT_FAMILY = "Monocraft" if any("monocraft" in p.name.lower() for p in font_files) and os.name == "nt" else "Consolas"
    return _LOADED_FONT_FAMILY


def resolve_font_family(root: tk.Misc) -> str:
    """Return the active pixel font family verified against Tk on the given root."""
    candidate = load_minecraft_font()
    try:
        actual = font.Font(root=root, family=candidate, size=9).actual().get("family", "")
        if actual and actual.lower() == candidate.lower():
            return actual
    except tk.TclError:
        pass
    return "Consolas" if os.name == "nt" else "Courier"


def _hex_to_rgb(value: str) -> tuple[int, int, int]:
    value = value.lstrip("#")
    return int(value[0:2], 16), int(value[2:4], 16), int(value[4:6], 16)


def _scale_rgb(rgb: tuple[int, int, int], factor: float) -> tuple[int, int, int, int]:
    return (
        max(0, min(255, int(rgb[0] * factor))),
        max(0, min(255, int(rgb[1] * factor))),
        max(0, min(255, int(rgb[2] * factor))),
        255,
    )


def make_dirt_tile(scale: int = 3, brightness: float = 0.34) -> Image.Image:
    """Generate a deterministic 16x16 pixel-art Minecraft dirt tile upscaled with NEAREST."""
    rng = random.Random(1031)
    palette = (
        (134, 96, 67),
        (121, 85, 58),
        (121, 85, 58),
        (105, 73, 49),
        (105, 73, 49),
        (89, 61, 41),
        (74, 50, 34),
    )
    pebbles = ((132, 130, 128), (112, 110, 108))
    base = Image.new("RGBA", (16, 16))
    pixels = base.load()
    for y in range(16):
        for x in range(16):
            roll = rng.random()
            if roll < 0.08:
                color = rng.choice(pebbles)
            else:
                color = rng.choice(palette)
            pixels[x, y] = _scale_rgb(color, brightness)
    if scale <= 1:
        return base
    return base.resize((16 * scale, 16 * scale), Image.Resampling.NEAREST)


def make_label_tile(bg_hex: str, size: int = 16) -> Image.Image:
    """Create a solid image tile used as a clean background for labels/panels."""
    return Image.new("RGBA", (size, size), bg_hex)


def make_dark_dirt_tile(scale: int = 3) -> Image.Image:
    """Generate a darker dirt tile for recessed panels."""
    return make_dirt_tile(scale=scale, brightness=0.23)


def make_tiled_dirt(width: int, height: int, *, dark: bool = False, scale: int = 3) -> Image.Image:
    """Tile the dirt texture across an arbitrary (width, height) canvas."""
    width = max(1, width)
    height = max(1, height)
    tile = make_dark_dirt_tile(scale=scale) if dark else make_dirt_tile(scale=scale)
    tw, th = tile.size
    canvas = Image.new("RGBA", (width, height))
    for y in range(0, height, th):
        for x in range(0, width, tw):
            canvas.paste(tile, (x, y))
    return canvas


def make_panel_image(
    fill_hex: str = PANEL_BG,
    outer: str = "#000000",
    inner_tl: str = "#555555",
    inner_br: str = "#2A2A2A",
    size: int = 48,
) -> Image.Image:
    """Generate a crisp 9-slice panel background with pixel bevel borders."""
    img = Image.new("RGBA", (size, size), fill_hex)
    draw = ImageDraw.Draw(img)
    draw.rectangle((0, 0, size - 1, size - 1), outline=outer)
    draw.line((1, 1, size - 2, 1), fill=inner_tl)
    draw.line((1, 1, 1, size - 2), fill=inner_tl)
    draw.line((1, size - 2, size - 2, size - 2), fill=inner_br)
    draw.line((size - 2, 1, size - 2, size - 2), fill=inner_br)
    return img


def make_stone_button_image(state: str, width: int = 160, height: int = 34) -> Image.Image:
    """Generate a 9-slice Minecraft Java Edition stone button image."""
    rng = random.Random(4201 + hash(state) % 997)
    palettes = {
        "normal": {
            "outer": "#000000",
            "tl": "#AAAAAA",
            "br": "#545454",
            "fill": ((109, 109, 109), (116, 116, 116), (122, 122, 122), (126, 126, 126)),
        },
        "active": {
            "outer": "#000000",
            "tl": "#BDC6FF",
            "br": "#515C94",
            "fill": ((113, 125, 183), (121, 134, 194), (129, 141, 200), (133, 145, 204)),
        },
        "pressed": {
            "outer": "#000000",
            "tl": "#383838",
            "br": "#8A8A8A",
            "fill": ((84, 84, 84), (90, 90, 90), (95, 95, 95), (98, 98, 98)),
        },
        "disabled": {
            "outer": "#000000",
            "tl": "#3E3E3E",
            "br": "#202020",
            "fill": ((41, 41, 41), (45, 45, 45), (49, 49, 49), (52, 52, 52)),
        },
    }
    spec = palettes.get(state, palettes["normal"])
    img = Image.new("RGBA", (width, height), (0, 0, 0, 255))
    pixels = img.load()
    fill_choices = spec["fill"]

    # Fill noisy 2px-chunky stone texture inside the 2px black border
    for py in range(2, height - 2, 2):
        for px in range(2, width - 2, 2):
            c = rng.choice(fill_choices) + (255,)
            for dy in range(2):
                for dx in range(2):
                    if px + dx < width - 2 and py + dy < height - 2:
                        pixels[px + dx, py + dy] = c

    draw = ImageDraw.Draw(img)
    tl = spec["tl"]
    br = spec["br"]
    # Bottom and right 3px shadow bevel
    for i in range(2, 5):
        draw.line((2, height - 1 - i, width - 3, height - 1 - i), fill=br)
        draw.line((width - 1 - i, 2, width - 1 - i, height - 3), fill=br)
    # Top and left 2px highlight bevel
    for i in range(2, 4):
        draw.line((2, i, width - 3, i), fill=tl)
        draw.line((i, 2, i, height - 3), fill=tl)
    # 2px outer black frame
    draw.rectangle((0, 0, width - 1, height - 1), outline=spec["outer"])
    draw.rectangle((1, 1, width - 2, height - 2), outline=spec["outer"])
    return img


def make_tab_image(state: str, width: int = 96, height: int = 28) -> Image.Image:
    """Generate a Minecraft stone notebook tab image."""
    specs = {
        "selected": ("#7C7C7C", "#B8B8B8", "#4A4A4A"),
        "active": ("#6F7BB2", "#BDC6FF", "#475284"),
        "normal": ("#4C4C4C", "#6A6A6A", "#2C2C2C"),
    }
    fill, tl, br = specs.get(state, specs["normal"])
    img = Image.new("RGBA", (width, height), fill)
    draw = ImageDraw.Draw(img)
    # 1px black outer border (open at bottom for selected)
    draw.line((0, 0, width - 1, 0), fill="#000000")
    draw.line((0, 0, 0, height - 1), fill="#000000")
    draw.line((width - 1, 0, width - 1, height - 1), fill="#000000")
    if state != "selected":
        draw.line((0, height - 1, width - 1, height - 1), fill="#000000")
    # Inner bevel
    draw.line((1, 1, width - 2, 1), fill=tl)
    draw.line((1, 1, 1, height - 2), fill=tl)
    draw.line((width - 2, 2, width - 2, height - 2), fill=br)
    if state != "selected":
        draw.line((1, height - 2, width - 2, height - 2), fill=br)
    return img


def make_header_image(state: str, width: int = 96, height: int = 26) -> Image.Image:
    """Generate a Minecraft stone Treeview column header image."""
    return make_stone_button_image(state, width=width, height=height)


def make_xp_trough_image(width: int = 182, height: int = 14) -> Image.Image:
    """Generate the dark Minecraft XP bar trough with subtle segment notches."""
    img = Image.new("RGBA", (width, height), "#1C2A18")
    draw = ImageDraw.Draw(img)
    # Subtle segment dividers every 18px
    for x in range(18, width - 2, 18):
        draw.line((x, 2, x, height - 3), fill="#101A0E")
    draw.rectangle((0, 0, width - 1, height - 1), outline="#000000")
    draw.rectangle((1, 1, width - 2, height - 2), outline="#000000")
    return img


def make_xp_bar_image(width: int = 182, height: int = 14) -> Image.Image:
    """Generate the bright green segmented Minecraft XP bar fill."""
    img = Image.new("RGBA", (width, height), "#5AD818")
    draw = ImageDraw.Draw(img)
    draw.line((2, 2, width - 3, 2), fill="#B4FF66")
    draw.line((2, 3, width - 3, 3), fill="#80FF20")
    draw.line((2, height - 4, width - 3, height - 4), fill="#3E9E0E")
    draw.line((2, height - 3, width - 3, height - 3), fill="#2E7508")
    for x in range(18, width - 2, 18):
        draw.line((x, 2, x, height - 3), fill="#266405")
    draw.rectangle((0, 0, width - 1, height - 1), outline="#000000")
    draw.rectangle((1, 1, width - 2, height - 2), outline="#000000")
    return img


def make_checkbox_image(checked: bool, active: bool = False, disabled: bool = False) -> Image.Image:
    """Generate a 16x16 pixel-art Minecraft checkbox."""
    img = Image.new("RGBA", (16, 16), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    outer = "#6A6A6A" if disabled else ("#FFFFFF" if active else "#A0A0A0")
    fill = "#181818" if disabled else ("#242424" if active else "#121212")
    draw.rectangle((1, 1, 14, 14), fill=fill, outline="#000000")
    draw.rectangle((2, 2, 13, 13), outline=outer)
    if checked:
        check_fg = "#4B8B4B" if disabled else "#55FF55"
        check_shadow = "#1E3A1E" if disabled else "#008800"
        pts = ((4, 8), (5, 9), (6, 10), (7, 9), (8, 8), (9, 7), (10, 6), (11, 5))
        for x, y in pts:
            draw.rectangle((x, y + 1, x + 1, y + 2), fill=check_shadow)
        for x, y in pts:
            draw.rectangle((x, y, x + 1, y + 1), fill=check_fg)
    return img


def make_radio_image(checked: bool, active: bool = False, disabled: bool = False) -> Image.Image:
    """Generate a 16x16 pixel-art Minecraft diamond-like radio indicator."""
    img = Image.new("RGBA", (16, 16), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    outer = "#6A6A6A" if disabled else ("#FFFFFF" if active else "#A0A0A0")
    fill = "#181818" if disabled else "#121212"
    draw.rectangle((2, 2, 13, 13), fill=fill, outline="#000000")
    draw.rectangle((3, 3, 12, 12), outline=outer)
    if checked:
        fg = "#4B8B4B" if disabled else "#55FF55"
        draw.rectangle((5, 5, 10, 10), fill=fg)
    return img


def make_scrollbar_thumb(vertical: bool, active: bool = False) -> Image.Image:
    """Generate a classic Minecraft Multiplayer list scrollbar thumb."""
    w, h = (14, 32) if vertical else (32, 14)
    face = "#DCDCDC" if active else "#C0C0C0"
    shadow = "#9A9A9A" if active else "#808080"
    highlight = "#FFFFFF"
    img = Image.new("RGBA", (w, h), face)
    draw = ImageDraw.Draw(img)
    draw.rectangle((0, 0, w - 1, h - 1), outline="#000000")
    draw.line((1, 1, w - 2, 1), fill=highlight)
    draw.line((1, 1, 1, h - 2), fill=highlight)
    draw.line((1, h - 2, w - 2, h - 2), fill=shadow)
    draw.line((w - 2, 1, w - 2, h - 2), fill=shadow)
    return img


def apply_minecraft_theme(root: tk.Misc, compact: bool = False) -> str:
    """Apply the Minecraft Java Edition theme across all Tkinter/ttk widgets on root."""
    font_family = resolve_font_family(root)
    base_size = 8
    for name in ("TkDefaultFont", "TkTextFont", "TkMenuFont", "TkHeadingFont", "TkFixedFont"):
        try:
            font.nametofont(name, root=root).configure(family=font_family, size=base_size)
        except tk.TclError:
            pass

    style = ttk.Style(root)
    if "minecraft" not in style.theme_names():
        style.theme_create("minecraft", parent="clam")
        style.theme_use("minecraft")

        assets: dict[str, ImageTk.PhotoImage] = {}
        assets["dirt"] = ImageTk.PhotoImage(make_dirt_tile(scale=3), master=root)
        assets["panel_dark"] = ImageTk.PhotoImage(
            make_panel_image(PANEL_BG, outer="#000000", inner_tl="#555555", inner_br="#202020"),
            master=root,
        )
        assets["label_bg"] = ImageTk.PhotoImage(make_label_tile("#241913", size=16), master=root)
        for state in ("normal", "active", "pressed", "disabled"):
            assets[f"btn_{state}"] = ImageTk.PhotoImage(make_stone_button_image(state), master=root)
        for state in ("normal", "active", "selected"):
            assets[f"tab_{state}"] = ImageTk.PhotoImage(make_tab_image(state), master=root)
        for state in ("normal", "active", "pressed"):
            assets[f"hdr_{state}"] = ImageTk.PhotoImage(make_header_image(state), master=root)
        assets["xp_trough"] = ImageTk.PhotoImage(make_xp_trough_image(), master=root)
        assets["xp_bar"] = ImageTk.PhotoImage(make_xp_bar_image(), master=root)
        for checked in (False, True):
            for active in (False, True):
                for disabled in (False, True):
                    if active and disabled:
                        continue
                    key = f"chk_{int(checked)}_{int(active)}_{int(disabled)}"
                    assets[key] = ImageTk.PhotoImage(
                        make_checkbox_image(checked, active=active, disabled=disabled), master=root
                    )
                    rkey = f"rad_{int(checked)}_{int(active)}_{int(disabled)}"
                    assets[rkey] = ImageTk.PhotoImage(
                        make_radio_image(checked, active=active, disabled=disabled), master=root
                    )
        assets["vscroll_norm"] = ImageTk.PhotoImage(make_scrollbar_thumb(True, False), master=root)
        assets["vscroll_act"] = ImageTk.PhotoImage(make_scrollbar_thumb(True, True), master=root)
        assets["hscroll_norm"] = ImageTk.PhotoImage(make_scrollbar_thumb(False, False), master=root)
        assets["hscroll_act"] = ImageTk.PhotoImage(make_scrollbar_thumb(False, True), master=root)

        # Keep strong references on the root object so Tk never garbage-collects theme images.
        setattr(root, "_mc_theme_assets", assets)

        style.element_create("McDirt.border", "image", assets["dirt"], sticky="nsew")
        style.element_create("McPanel.border", "image", assets["panel_dark"], border=(4, 4, 4, 4), sticky="nsew")
        style.element_create("McLabel.bg", "image", assets["label_bg"], sticky="nsew")
        style.element_create(
            "McButton.border",
            "image",
            assets["btn_normal"],
            ("disabled", assets["btn_disabled"]),
            ("pressed", assets["btn_pressed"]),
            ("active", assets["btn_active"]),
            border=(6, 6, 6, 6),
            sticky="nsew",
        )
        style.element_create(
            "McTab.tab",
            "image",
            assets["tab_normal"],
            ("selected", assets["tab_selected"]),
            ("active", assets["tab_active"]),
            border=(5, 5, 5, 4),
            sticky="nsew",
        )
        style.element_create(
            "McHeader.border",
            "image",
            assets["hdr_normal"],
            ("pressed", assets["hdr_pressed"]),
            ("active", assets["hdr_active"]),
            border=(5, 5, 5, 5),
            sticky="nsew",
        )
        style.element_create("McXp.trough", "image", assets["xp_trough"], border=(3, 3, 3, 3), sticky="nsew")
        style.element_create("McXp.pbar", "image", assets["xp_bar"], border=(3, 3, 3, 3), sticky="nsew")
        style.element_create(
            "McCheck.indicator",
            "image",
            assets["chk_0_0_0"],
            ("disabled", "selected", assets["chk_1_0_1"]),
            ("disabled", assets["chk_0_0_1"]),
            ("active", "selected", assets["chk_1_1_0"]),
            ("selected", assets["chk_1_0_0"]),
            ("active", assets["chk_0_1_0"]),
            sticky="w",
        )
        style.element_create(
            "McRadio.indicator",
            "image",
            assets["rad_0_0_0"],
            ("disabled", "selected", assets["rad_1_0_1"]),
            ("disabled", assets["rad_0_0_1"]),
            ("active", "selected", assets["rad_1_1_0"]),
            ("selected", assets["rad_1_0_0"]),
            ("active", assets["rad_0_1_0"]),
            sticky="w",
        )
        style.element_create(
            "McVScroll.thumb",
            "image",
            assets["vscroll_norm"],
            ("active", assets["vscroll_act"]),
            border=(3, 3, 3, 3),
            sticky="nsew",
        )
        style.element_create(
            "McHScroll.thumb",
            "image",
            assets["hscroll_norm"],
            ("active", assets["hscroll_act"]),
            border=(3, 3, 3, 3),
            sticky="nsew",
        )

        style.layout("TFrame", [("McDirt.border", {"sticky": "nswe"})])
        style.layout(
            "TButton",
            [
                (
                    "McButton.border",
                    {
                        "sticky": "nswe",
                        "children": [
                            (
                                "Button.padding",
                                {
                                    "sticky": "nswe",
                                    "children": [("Button.label", {"sticky": "nswe"})],
                                },
                            )
                        ],
                    },
                )
            ],
        )
        style.layout(
            "TNotebook.Tab",
            [
                (
                    "McTab.tab",
                    {
                        "sticky": "nswe",
                        "children": [
                            (
                                "Notebook.padding",
                                {
                                    "side": "top",
                                    "sticky": "nswe",
                                    "children": [("Notebook.label", {"side": "top", "sticky": ""})],
                                },
                            )
                        ],
                    },
                )
            ],
        )
        style.layout(
            "Treeview.Heading",
            [
                (
                    "McHeader.border",
                    {
                        "sticky": "nswe",
                        "children": [
                            (
                                "Treeheading.padding",
                                {
                                    "sticky": "nswe",
                                    "children": [
                                        ("Treeheading.image", {"side": "right", "sticky": ""}),
                                        ("Treeheading.text", {"sticky": "we"}),
                                    ],
                                },
                            )
                        ],
                    },
                )
            ],
        )
        style.layout(
            "Horizontal.TProgressbar",
            [
                (
                    "McXp.trough",
                    {
                        "sticky": "nswe",
                        "children": [("McXp.pbar", {"side": "left", "sticky": "ns"})],
                    },
                )
            ],
        )
        style.layout(
            "TCheckbutton",
            [
                (
                    "Checkbutton.padding",
                    {
                        "sticky": "nswe",
                        "children": [
                            ("McCheck.indicator", {"side": "left", "sticky": ""}),
                            (
                                "Checkbutton.focus",
                                {
                                    "side": "left",
                                    "sticky": "w",
                                    "children": [("Checkbutton.label", {"sticky": "nswe"})],
                                },
                            ),
                        ],
                    },
                )
            ],
        )
        style.layout(
            "TRadiobutton",
            [
                (
                    "Radiobutton.padding",
                    {
                        "sticky": "nswe",
                        "children": [
                            ("McRadio.indicator", {"side": "left", "sticky": ""}),
                            (
                                "Radiobutton.focus",
                                {
                                    "side": "left",
                                    "sticky": "",
                                    "children": [("Radiobutton.label", {"sticky": "nswe"})],
                                },
                            ),
                        ],
                    },
                )
            ],
        )
        style.layout(
            "Vertical.TScrollbar",
            [
                (
                    "Vertical.Scrollbar.trough",
                    {
                        "sticky": "ns",
                        "children": [("McVScroll.thumb", {"expand": "1", "sticky": "nswe"})],
                    },
                )
            ],
        )
        style.layout(
            "Horizontal.TScrollbar",
            [
                (
                    "Horizontal.Scrollbar.trough",
                    {
                        "sticky": "ew",
                        "children": [("McHScroll.thumb", {"expand": "1", "sticky": "nswe"})],
                    },
                )
            ],
        )
    else:
        style.theme_use("minecraft")

    style.configure(
        ".",
        background=FACE,
        foreground=TEXT,
        bordercolor=BORDER,
        lightcolor=LIGHT,
        darkcolor=BORDER_DARK,
        troughcolor=INPUT_BG,
        focuscolor=GOLD,
    )
    style.configure("TFrame", background=FACE)
    style.configure("TButton", padding=(7, 4 if compact else 5), foreground=TEXT, anchor="center", font=(font_family, base_size))
    style.map(
        "TButton",
        foreground=[("disabled", "#808080"), ("pressed", HOVER_TEXT), ("active", HOVER_TEXT)],
    )
    style.configure("TLabel", background="#241913", foreground=TEXT, font=(font_family, base_size))
    style.configure("Section.TLabel", background="#241913", foreground=GOLD, font=(font_family, base_size, "bold"))
    style.configure(
        "Status.TLabel",
        background="#111111",
        foreground="#E0E0E0",
        bordercolor=BORDER,
        lightcolor=BORDER,
        darkcolor=BORDER_DARK,
        relief="sunken",
    )
    style.configure(
        "TLabelframe",
        background="#241913",
        bordercolor=BORDER,
        lightcolor=BORDER,
        darkcolor=BORDER_DARK,
        relief="solid",
        borderwidth=2,
    )
    style.configure(
        "TLabelframe.Label",
        background="#241913",
        foreground=GOLD,
        font=(font_family, base_size, "bold"),
    )
    style.configure(
        "TEntry",
        fieldbackground=INPUT_BG,
        foreground=TEXT,
        insertcolor=TEXT,
        bordercolor="#A0A0A0",
        lightcolor="#A0A0A0",
        darkcolor="#A0A0A0",
        selectbackground=SELECTED,
        selectforeground=TEXT,
        padding=2 if compact else 4,
    )
    style.map(
        "TEntry",
        fieldbackground=[("disabled", INPUT_DISABLED), ("readonly", INPUT_READONLY)],
        foreground=[("disabled", "#787878")],
        bordercolor=[("focus", "#FFFFFF"), ("active", "#D0D0D0")],
    )
    style.configure(
        "TCombobox",
        fieldbackground=INPUT_BG,
        background="#5C5C5C",
        foreground=TEXT,
        insertcolor=TEXT,
        bordercolor="#A0A0A0",
        lightcolor="#A0A0A0",
        darkcolor="#A0A0A0",
        selectbackground=SELECTED,
        selectforeground=TEXT,
        arrowcolor=TEXT,
        arrowsize=14,
        padding=2 if compact else 4,
    )
    style.map(
        "TCombobox",
        fieldbackground=[("readonly", INPUT_BG), ("disabled", INPUT_DISABLED)],
        foreground=[("disabled", "#787878")],
        bordercolor=[("focus", "#FFFFFF"), ("active", "#D0D0D0")],
    )
    style.configure(
        "TSpinbox",
        fieldbackground=INPUT_BG,
        background="#5C5C5C",
        foreground=TEXT,
        insertcolor=TEXT,
        bordercolor="#A0A0A0",
        lightcolor="#A0A0A0",
        darkcolor="#A0A0A0",
        selectbackground=SELECTED,
        selectforeground=TEXT,
        arrowcolor=TEXT,
        arrowsize=13,
        padding=2 if compact else 3,
    )
    style.map(
        "TSpinbox",
        fieldbackground=[("disabled", INPUT_DISABLED), ("readonly", INPUT_READONLY)],
        foreground=[("disabled", "#787878")],
    )
    style.configure("TNotebook", background=FACE, bordercolor=BORDER_DARK, tabmargins=(4, 2, 4, 0), padding=2)
    style.configure("TNotebook.Tab", padding=(11, 4), foreground="#D0D0D0", font=(font_family, base_size))
    style.map("TNotebook.Tab", foreground=[("selected", TEXT), ("active", HOVER_TEXT)])

    style.configure(
        "Treeview",
        rowheight=24,
        background=ROW_BG,
        fieldbackground=ROW_BG,
        foreground=TEXT,
        bordercolor=BORDER,
        relief="solid",
        borderwidth=1,
        font=(font_family, base_size),
    )
    style.configure("Server.Treeview", rowheight=36)
    style.layout(
        "Server.Treeview.Item",
        [("Treeitem.padding", {"sticky": "nswe", "children": [("Treeitem.image", {"side": "left", "sticky": ""})]})],
    )
    style.configure("Treeview.Heading", foreground=TEXT, padding=(4, 5), font=(font_family, base_size))
    style.map("Treeview.Heading", foreground=[("active", HOVER_TEXT)])
    style.map("Treeview", background=[("selected", SELECTED)], foreground=[("selected", HOVER_TEXT)])

    style.configure("TCheckbutton", background="#241913", foreground=TEXT, padding=(2, 2))
    style.map("TCheckbutton", background=[("active", "#241913")], foreground=[("disabled", "#787878"), ("active", HOVER_TEXT)])
    style.configure("TRadiobutton", background="#241913", foreground=TEXT, padding=(2, 2))
    style.map("TRadiobutton", background=[("active", "#241913")], foreground=[("disabled", "#787878"), ("active", HOVER_TEXT)])
    style.configure("TSeparator", background="#555555")
    style.configure("Horizontal.TProgressbar", thickness=14)
    style.configure("Vertical.TScrollbar", troughcolor=INPUT_BG, bordercolor="#000000", width=14)
    style.configure("Horizontal.TScrollbar", troughcolor=INPUT_BG, bordercolor="#000000", width=14)

    # Raw Tk defaults for Toplevel windows, Listboxes, Text widgets, Menus, and Combobox popdowns
    root.option_add("*Toplevel.background", FACE)
    root.option_add("*Listbox.background", ROW_BG)
    root.option_add("*Listbox.foreground", TEXT)
    root.option_add("*Listbox.selectBackground", SELECTED)
    root.option_add("*Listbox.selectForeground", HOVER_TEXT)
    root.option_add("*Listbox.highlightColor", "#FFFFFF")
    root.option_add("*Listbox.highlightBackground", BORDER)
    root.option_add("*Text.background", INPUT_BG)
    root.option_add("*Text.foreground", TEXT)
    root.option_add("*Text.insertBackground", TEXT)
    root.option_add("*Text.selectBackground", SELECTED)
    root.option_add("*Text.selectForeground", TEXT)
    root.option_add("*Menu.background", "#1E1E1E")
    root.option_add("*Menu.foreground", TEXT)
    root.option_add("*Menu.activeBackground", SELECTED)
    root.option_add("*Menu.activeForeground", HOVER_TEXT)
    root.option_add("*Menu.disabledForeground", "#787878")
    root.option_add("*TCombobox*Listbox.background", INPUT_BG)
    root.option_add("*TCombobox*Listbox.foreground", TEXT)
    root.option_add("*TCombobox*Listbox.selectBackground", SELECTED)
    root.option_add("*TCombobox*Listbox.selectForeground", HOVER_TEXT)
    return font_family
