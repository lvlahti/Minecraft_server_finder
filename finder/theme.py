"""Pixel-art presentation for the Finder and server administration windows."""

from __future__ import annotations

import ctypes
from ctypes import wintypes
from functools import lru_cache
import os
from pathlib import Path
import random
import sys
import tkinter as tk
from tkinter import font, ttk

from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont, ImageOps, ImageTk

from .mc_assets import _procedural_dirt, read_mc_texture

# Classic Minecraft Menu & Multiplayer palette
FACE = "#181512"
PANEL_BG = "#231e1a"
LIGHT = "#77716a"
SHADOW = "#100d0b"
BORDER = "#5b5146"
BORDER_DARK = "#110f0d"

TEXT = "#f2eee6"
TEXT_MUTED = "#c2b8a9"
GOLD = "#ebd8bc"
HOVER_TEXT = "#ffffff"
SELECTED = "#524944"
DANGER = "#FF5555"

ROW_BG = "#1c1815"
ROW_ALT = "#2a241f"
INPUT_BG = "#171412"
INPUT_DISABLED = "#1b1816"
INPUT_READONLY = "#241e1a"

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
_WINDOWS_FONT_RESOURCES: list[tuple[ctypes.Array, int]] = []
_PIL_FONT_CACHE: dict[tuple[int, bool], ImageFont.FreeTypeFont | None] = {}

# Characters not present in Minecraft.otf -> clean ASCII equivalents
_GLYPH_FALLBACKS = str.maketrans({
    "…": "...",
    "▾": "v",
    "▸": ">",
    "•": "*",
    "—": "-",
    "–": "-",
    "−": "-",
})


def _fonts_directory() -> Path:
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
    return base / "assets" / "fonts"


def load_minecraft_font() -> str:
    """Register bundled Minecraft fonts privately on Windows and return the font family."""
    global _LOADED_FONT_FAMILY
    if _LOADED_FONT_FAMILY is not None:
        return _LOADED_FONT_FAMILY

    fonts_dir = _fonts_directory()
    font_files = sorted(
        [*fonts_dir.glob("*.otf"), *fonts_dir.glob("*.ttf"), *fonts_dir.glob("*.ttc")]
    ) if fonts_dir.is_dir() else []

    loaded = []
    if os.name == "nt" and font_files:
        register = ctypes.WinDLL("gdi32").AddFontMemResourceEx
        register.argtypes = (wintypes.LPVOID, wintypes.DWORD, wintypes.LPVOID, ctypes.POINTER(wintypes.DWORD))
        register.restype = wintypes.HANDLE
        for path in font_files:
            try:
                data = path.read_bytes()
            except OSError:
                continue
            buffer = ctypes.create_string_buffer(data)
            count = wintypes.DWORD()
            handle = register(buffer, len(data), None, ctypes.byref(count))
            if handle and count.value:
                _WINDOWS_FONT_RESOURCES.append((buffer, handle))
                loaded.append(path)

    if any("minecraft" in path.name.lower() for path in loaded):
        _LOADED_FONT_FAMILY = "Minecraft"
    elif any("monocraft" in path.name.lower() for path in loaded):
        _LOADED_FONT_FAMILY = "Monocraft"
    else:
        _LOADED_FONT_FAMILY = "Consolas"
    return _LOADED_FONT_FAMILY


def resolve_font_family(root: tk.Misc) -> str:
    """Return the active pixel font family verified against Tk on the given root."""
    candidate = load_minecraft_font()
    try:
        actual = font.Font(root=root, family=candidate, size=10).actual().get("family", "")
        if actual and actual.lower() == candidate.lower():
            return actual
    except tk.TclError:
        pass
    return "Consolas" if os.name == "nt" else "Courier"


def pil_minecraft_font(size: int = 14, *, bold: bool = False) -> ImageFont.FreeTypeFont | None:
    """Load the bundled Minecraft.otf / Minecraft-Bold.otf in Pillow for crisp pixel text rendering."""
    key = (size, bold)
    if key in _PIL_FONT_CACHE:
        return _PIL_FONT_CACHE[key]
    fonts_dir = _fonts_directory()
    candidates = (
        ("Minecraft-Bold.otf", "Minecraft.otf") if bold else ("Minecraft.otf", "Minecraft-Bold.otf")
    )
    loaded: ImageFont.FreeTypeFont | None = None
    for filename in candidates:
        path = fonts_dir / filename
        if path.is_file():
            try:
                loaded = ImageFont.truetype(str(path), size=size)
                break
            except OSError:
                pass
    _PIL_FONT_CACHE[key] = loaded
    return loaded


def sanitize_minecraft_text(text: str) -> str:
    """Normalize characters missing from Minecraft.otf so no tofu boxes ever render."""
    return text.translate(_GLYPH_FALLBACKS)


@lru_cache(maxsize=8)
def make_dirt_tile(scale: int = 4, brightness: float = 0.36) -> Image.Image:
    """Build a consistent launcher tile without requiring a game installation."""
    try:
        with Image.open(_fonts_directory().parent / "dirt-texture.png", formats=("PNG",)) as tile:
            if tile.size == (32, 32):
                # Keep the preview's 64px tile at its default setting.
                size = max(1, 16 * scale)
                tile = ImageEnhance.Brightness(tile.convert("RGB")).enhance(brightness / 0.36)
                return tile.resize((size, size), Image.Resampling.NEAREST)
    except OSError:
        pass
    return _procedural_dirt(scale=scale, brightness=brightness)


def load_launcher_background(directory: Path) -> Image.Image | None:
    """Read the optional local image next to the executable."""
    path = directory / "Overworld_background.webp"
    try:
        with Image.open(path, formats=("WEBP",)) as source:
            if source.width * source.height <= 16_000_000:
                return source.convert("RGB")
    except (OSError, ValueError, Image.DecompressionBombError):
        pass
    return None


@lru_cache(maxsize=8)
def load_launcher_tile(scale: int) -> Image.Image:
    """Read the player's installed texture and scale each texel by an integer."""
    texture = read_mc_texture("block/dirt.png")
    if texture is None or texture.size != (16, 16):
        return make_dirt_tile(scale=scale)
    shaded = ImageEnhance.Brightness(texture.convert("RGB")).enhance(0.52)
    edge = texture.width * scale
    return shaded.resize((edge, edge), Image.Resampling.NEAREST)


def launcher_background(image: Image.Image | None, size: tuple[int, int], *, tile: Image.Image) -> Image.Image:
    if image is not None:
        return ImageOps.fit(image, size, method=Image.Resampling.NEAREST)
    width, height = size
    tw, th = tile.size
    canvas = Image.new("RGB", size)
    strip = Image.new("RGB", (width, th))
    for x in range(0, width, tw):
        strip.paste(tile, (x, 0))
    for y in range(0, height, th):
        canvas.paste(strip, (0, y))
    return canvas


class DirtWorkspace(tk.Frame):
    """A tiled frame around an opaque workspace so text stays legible."""

    def __init__(self, parent: tk.Misc, *, inset: int = 18) -> None:
        super().__init__(parent, background=FACE)
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)
        self.canvas = tk.Canvas(self, highlightthickness=0, background=FACE, width=1, height=1, takefocus=False)
        self.canvas.grid(row=0, column=0, sticky="nsew")
        self.tile = load_launcher_tile(pixel_size(self, 3))
        self.image = self.canvas.create_image(0, 0, anchor="nw")
        self.photo = None
        self.pending = None
        self.content = ttk.Frame(self, padding=pixel_size(self, 10), relief="solid", borderwidth=1)
        self.content.grid(row=0, column=0, sticky="nsew", padx=pixel_size(self, inset), pady=pixel_size(self, inset))
        self.canvas.bind("<Configure>", self.schedule)
        self.bind("<Destroy>", self.finish)

    def schedule(self, _event=None) -> None:
        if self.pending is not None:
            self.after_cancel(self.pending)
        self.pending = self.after(30, self.redraw)

    def redraw(self) -> None:
        self.pending = None
        area = (self.canvas.winfo_width(), self.canvas.winfo_height())
        self.photo = ImageTk.PhotoImage(launcher_background(None, area, tile=self.tile), master=self.canvas)
        self.canvas.itemconfigure(self.image, image=self.photo)

    def finish(self, event: tk.Event) -> None:
        if event.widget is self and self.pending is not None:
            self.after_cancel(self.pending)
            self.pending = None


def glass_panel(background: Image.Image, blur: int) -> Image.Image:
    blurred = background.convert("RGB").filter(ImageFilter.GaussianBlur(blur))
    pane = Image.blend(blurred, Image.new("RGB", blurred.size, "#141316"), 0.63)
    width, height = pane.size
    ImageDraw.Draw(pane).rectangle((0, 0, width - 1, height - 1), outline="#80776e")
    return pane


def toggle_fullscreen(window: tk.Misc) -> str:
    window.attributes("-fullscreen", not bool(window.attributes("-fullscreen")))
    return "break"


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
    """Draw a charcoal button with fine grain and a shallow pixel bevel."""
    rng = random.Random(4201)
    palettes = {
        "normal": (78, "#101010", "#939393", "#363636"),
        "active": (92, "#101010", "#d4d4d4", "#444444"),
        "focus": (83, "#b0b0b0", "#888888", "#373737"),
        "pressed": (65, "#101010", "#373737", "#8a8a8a"),
        "disabled": (47, "#151515", "#656565", "#272727"),
    }
    face, outline, highlight, shadow = palettes.get(state, palettes["normal"])
    img = Image.new("RGB", (width, height), (face, face, face))
    draw = ImageDraw.Draw(img)
    for y in range(3, height - 4, 2):
        for x in range(3, width - 4, 2):
            value = face + rng.choice((-4, -1, 0, 0, 1, 3))
            draw.rectangle((x, y, x + 1, y + 1), fill=(value,) * 3)
    draw.rectangle((0, 0, width - 1, height - 1), outline=outline, width=2)
    draw.line((2, 2, width - 3, 2), fill=highlight)
    draw.line((2, 2, 2, height - 4), fill=highlight)
    draw.line((3, height - 3, width - 3, height - 3), fill=shadow, width=2)
    draw.line((width - 3, 3, width - 3, height - 3), fill=shadow)
    return img


def make_tab_image(state: str, width: int = 96, height: int = 28) -> Image.Image:
    """Procedural fallback for a Minecraft stone notebook tab image."""
    specs = {
        "selected": ("#5b5650", "#a9a097", "#302d29"),
        "active": ("#494541", "#8c857d", "#2c2926"),
        "normal": ("#34312e", "#6b645c", "#241f1c"),
    }
    fill, tl, br = specs.get(state, specs["normal"])
    img = Image.new("RGBA", (width, height), fill)
    draw = ImageDraw.Draw(img)
    draw.line((0, 0, width - 1, 0), fill="#000000")
    draw.line((0, 0, 0, height - 1), fill="#000000")
    draw.line((width - 1, 0, width - 1, height - 1), fill="#000000")
    if state != "selected":
        draw.line((0, height - 1, width - 1, height - 1), fill="#000000")
    draw.line((1, 1, width - 2, 1), fill=tl)
    draw.line((1, 1, 1, height - 2), fill=tl)
    draw.line((width - 2, 2, width - 2, height - 2), fill=br)
    if state != "selected":
        draw.line((1, height - 2, width - 2, height - 2), fill=br)
    return img


def make_xp_trough_image(width: int = 182, height: int = 14) -> Image.Image:
    """Procedural fallback for the dark Minecraft XP bar trough."""
    img = Image.new("RGBA", (width, height), "#1C2A18")
    draw = ImageDraw.Draw(img)
    for x in range(18, width - 2, 18):
        draw.line((x, 2, x, height - 3), fill="#101A0E")
    draw.rectangle((0, 0, width - 1, height - 1), outline="#000000")
    draw.rectangle((1, 1, width - 2, height - 2), outline="#000000")
    return img


def make_xp_bar_image(width: int = 182, height: int = 14) -> Image.Image:
    """Procedural fallback for the bright green Minecraft XP bar fill."""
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
    """Procedural fallback for a 16x16 pixel-art Minecraft checkbox."""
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
    """Generate a 16x16 pixel-art Minecraft radio indicator."""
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
    """Procedural fallback for a classic Minecraft Multiplayer scrollbar thumb."""
    w, h = (12, 32) if vertical else (32, 12)
    face = "#DCDCDC" if active else "#C0C0C0"
    shadow = "#9A9A9A" if active else "#808080"
    img = Image.new("RGBA", (w, h), face)
    draw = ImageDraw.Draw(img)
    draw.rectangle((0, 0, w - 1, h - 1), outline="#000000")
    draw.line((1, 1, w - 2, 1), fill="#FFFFFF")
    draw.line((1, 1, 1, h - 2), fill="#FFFFFF")
    draw.line((1, h - 2, w - 2, h - 2), fill=shadow)
    draw.line((w - 2, 1, w - 2, h - 2), fill=shadow)
    return img


def _is_latin_renderable(text: str) -> bool:
    return all(ord(ch) < 0x0590 for ch in sanitize_minecraft_text(text))


def pixel_size(widget: tk.Misc, at_96_dpi: int) -> int:
    return max(1, round(at_96_dpi * widget.winfo_fpixels("1i") / 96))


def _render_button_label_pil(
    text: str,
    icon_pil: Image.Image | None,
    font_size: int,
    fg: str,
    shadow: str,
) -> Image.Image:
    pil_font = pil_minecraft_font(font_size)
    display = sanitize_minecraft_text(text)
    probe = ImageDraw.Draw(Image.new("RGBA", (1, 1)))
    probe.fontmode = "1"
    if pil_font is not None and display:
        bbox = probe.textbbox((0, 0), display, font=pil_font)
        tw = max(1, bbox[2] - bbox[0])
        th = max(1, bbox[3] - bbox[1])
        ox, oy = -bbox[0], -bbox[1]
    else:
        tw, th, ox, oy = max(1, len(display) * 7), 12, 0, 0

    gap = 6 if (icon_pil is not None and display) else 0
    iw, ih = icon_pil.size if icon_pil is not None else (0, 0)
    w = max(8, iw + gap + tw + 4)
    h = max(16, ih, th + 4)
    canvas = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    if icon_pil is not None:
        iy = (h - ih) // 2
        canvas.paste(icon_pil, (0, iy), icon_pil)

    if display and pil_font is not None:
        draw = ImageDraw.Draw(canvas)
        draw.fontmode = "1"
        tx = iw + gap + ox
        ty = (h - th) // 2 + oy - 1
        draw.text((tx + 2, ty + 2), display, font=pil_font, fill=shadow)
        draw.text((tx, ty), display, font=pil_font, fill=fg)
    return canvas


@lru_cache(maxsize=256)
def _plain_button_labels(text: str, size: int) -> tuple[Image.Image, ...]:
    return tuple(_render_button_label_pil(text, None, size, fg, shadow)
                 for fg, shadow in ((TEXT, "#242221"), (HOVER_TEXT, "#2b2927"), (TEXT_MUTED, "#242221")))


def render_shadowed_button_states(
    root: tk.Misc,
    text: str,
    *,
    icon_pil: Image.Image | None = None,
    font_size: int = 14,
) -> tuple[ImageTk.PhotoImage, ImageTk.PhotoImage, ImageTk.PhotoImage]:
    """Build (normal, active, disabled) crisp drop-shadowed Minecraft button label images."""
    if icon_pil is None:
        norm_pil, act_pil, dis_pil = _plain_button_labels(text, font_size)
    else:
        norm_pil = _render_button_label_pil(text, icon_pil, font_size, TEXT, "#242221")
        act_pil = _render_button_label_pil(text, icon_pil, font_size, HOVER_TEXT, "#2b2927")
        dimmed_icon = ImageEnhance.Brightness(icon_pil).enhance(0.68)
        dis_pil = _render_button_label_pil(text, dimmed_icon, font_size, TEXT_MUTED, "#242221")
    return (
        ImageTk.PhotoImage(norm_pil, master=root),
        ImageTk.PhotoImage(act_pil, master=root),
        ImageTk.PhotoImage(dis_pil, master=root),
    )


def refresh_mc_button(button: ttk.Button, *, icon_pil: Image.Image | None = None) -> None:
    """Render a ttk.Button's text (and optional icon) with authentic 2px Minecraft drop-shadow."""
    if not isinstance(button, ttk.Button):
        return
    try:
        if not button.winfo_exists():
            return
        text = str(button.cget("text") or "")
    except tk.TclError:
        return

    if not text or not _is_latin_renderable(text):
        if hasattr(button, "_mc_current_tk_icon"):
            button.configure(image=getattr(button, "_mc_original_image", ""), compound="left")
            del button._mc_current_tk_icon
        return

    if icon_pil is not None:
        setattr(button, "_mc_icon_pil", icon_pil)
    else:
        current_img = getattr(button, "_mc_current_tk_icon", None)
        img_spec = button.cget("image")
        if isinstance(img_spec, (tuple, list)) and img_spec:
            img_name = str(img_spec[0])
        else:
            img_name = str(img_spec or "")
        # Detect if caller passed a fresh Tk PhotoImage icon carrying _mc_icon_pil
        if img_name and img_name != str(current_img or ""):
            icon_map = getattr(button.winfo_toplevel(), "_mc_icon_registry", {})
            if img_name in icon_map:
                setattr(button, "_mc_icon_pil", icon_map[img_name])

    resolved_icon = getattr(button, "_mc_icon_pil", None)
    if pil_minecraft_font(14) is None:
        return

    if button.cget("style") == "Launcher.TButton":
        label_size = 20
    else:
        label_size = 13 if button.winfo_screenheight() < 780 else 15
    font_size = pixel_size(button, label_size)
    signature = (text, resolved_icon, font_size)
    current_image = button.cget("image")
    current_name = str(current_image[0]) if isinstance(current_image, (tuple, list)) and current_image else str(current_image)
    if (getattr(button, "_mc_signature", None) == signature
            and current_name == str(getattr(button, "_mc_current_tk_icon", ""))):
        return
    if not hasattr(button, "_mc_original_image"):
        button._mc_original_image = button.cget("image")
    norm, act, dis = render_shadowed_button_states(
        button, text, icon_pil=resolved_icon, font_size=font_size
    )
    setattr(button, "_mc_btn_images", (norm, act, dis))
    setattr(button, "_mc_current_tk_icon", norm)
    button._mc_signature = signature
    button.configure(image=(norm, "disabled", dis, "active", act, "pressed", act), compound="image")


def register_icon_pil(root: tk.Misc, photo: ImageTk.PhotoImage | tk.PhotoImage, pil_img: Image.Image) -> None:
    """Register a Tk PhotoImage -> PIL Image mapping on root's toplevel for shadowed buttons."""
    top = root.winfo_toplevel()
    reg = getattr(top, "_mc_icon_registry", None)
    if reg is None:
        reg = {}
        setattr(top, "_mc_icon_registry", reg)
    reg[str(photo)] = pil_img


def apply_minecraft_theme(root: tk.Misc, compact: bool = False) -> str:
    """Apply the Minecraft Java Edition theme using real client assets across all widgets."""
    font_family = resolve_font_family(root)
    base_size = 9 if compact else 10
    for name in ("TkDefaultFont", "TkTextFont", "TkMenuFont", "TkHeadingFont", "TkFixedFont"):
        try:
            font.nametofont(name, root=root).configure(family=font_family, size=base_size)
        except tk.TclError:
            pass

    dirt_bg = PANEL_BG

    style = ttk.Style(root)
    if "minecraft" not in style.theme_names():
        style.theme_create("minecraft", parent="clam")
        style.theme_use("minecraft")

        assets: dict[str, ImageTk.PhotoImage] = {}
        assets["dirt"] = ImageTk.PhotoImage(Image.new("RGB", (64, 64), PANEL_BG), master=root)
        assets["dark_dirt"] = ImageTk.PhotoImage(Image.new("RGB", (64, 64), ROW_BG), master=root)
        assets["panel_dark"] = ImageTk.PhotoImage(
            make_panel_image(dirt_bg, outer="#000000", inner_tl="#555555", inner_br="#1C140E"),
            master=root,
        )
        for state in ("normal", "active", "focus", "pressed", "disabled"):
            assets[f"btn_{state}"] = ImageTk.PhotoImage(make_stone_button_image(state, 84, 32), master=root)
        for state in ("normal", "active", "selected"):
            assets[f"tab_{state}"] = ImageTk.PhotoImage(make_tab_image(state, 32, 24), master=root)
        xp_trough_pil, xp_bar_pil = make_xp_trough_image(), make_xp_bar_image()
        assets["xp_trough"] = ImageTk.PhotoImage(xp_trough_pil, master=root)
        assets["xp_bar"] = ImageTk.PhotoImage(xp_bar_pil, master=root)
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

        setattr(root, "_mc_theme_assets", assets)

        style.element_create("McDirt.border", "image", assets["dirt"], sticky="nsew", width=1, height=1)
        style.element_create("McDarkDirt.border", "image", assets["dark_dirt"], sticky="nsew", width=1, height=1)
        style.element_create(
            "McButton.border",
            "image",
            assets["btn_normal"],
            ("disabled", assets["btn_disabled"]),
            ("pressed", assets["btn_pressed"]),
            ("active", assets["btn_active"]),
            ("focus", assets["btn_focus"]),
            border=(4, 4, 4, 4),
            sticky="nsew",
        )
        style.element_create(
            "McTab.tab",
            "image",
            assets["tab_normal"],
            ("selected", assets["tab_selected"]),
            ("active", assets["tab_active"]),
            border=(6, 6, 6, 4),
            sticky="nsew",
        )
        style.element_create(
            "McHeader.border",
            "image",
            assets["btn_normal"],
            ("pressed", assets["btn_pressed"]),
            ("active", assets["btn_active"]),
            border=(6, 6, 6, 6),
            sticky="nsew",
        )
        style.element_create("McXp.trough", "image", assets["xp_trough"], border=(4, 4, 4, 4), sticky="nsew")
        style.element_create("McXp.pbar", "image", assets["xp_bar"], border=(4, 4, 4, 4), sticky="nsew")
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
            border=(2, 2, 2, 2),
            sticky="nsew",
        )
        style.element_create(
            "McHScroll.thumb",
            "image",
            assets["hscroll_norm"],
            ("active", assets["hscroll_act"]),
            border=(2, 2, 2, 2),
            sticky="nsew",
        )

        style.layout("TFrame", [("McDirt.border", {"sticky": "nswe"})])
        style.layout(
            "TNotebook",
            [("McDirt.border", {"sticky": "nswe", "children": [("Notebook.client", {"sticky": "nswe"})]})],
        )
        style.layout(
            "TLabelframe",
            [("McDirt.border", {"sticky": "nswe", "children": [("Labelframe.border", {"sticky": "nswe"})]})],
        )
        style.layout(
            "TLabel",
            [
                (
                    "McDirt.border",
                    {
                        "sticky": "nswe",
                        "children": [
                            (
                                "Label.padding",
                                {"sticky": "nswe", "children": [("Label.label", {"sticky": "nswe"})]},
                            )
                        ],
                    },
                )
            ],
        )
        style.layout(
            "Section.TLabel",
            [
                (
                    "McDirt.border",
                    {
                        "sticky": "nswe",
                        "children": [
                            (
                                "Label.padding",
                                {"sticky": "nswe", "children": [("Label.label", {"sticky": "nswe"})]},
                            )
                        ],
                    },
                )
            ],
        )
        style.layout(
            "Status.TLabel",
            [
                (
                    "Label.border",
                    {
                        "sticky": "nswe",
                        "border": "1",
                        "children": [
                            (
                                "Label.padding",
                                {
                                    "sticky": "nswe",
                                    "border": "1",
                                    "children": [("Label.label", {"sticky": "nswe"})],
                                },
                            )
                        ],
                    },
                )
            ],
        )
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
        style.layout("TMenubutton", [("McButton.border", {"sticky": "nswe", "children": [
            ("Menubutton.indicator", {"side": "right", "sticky": ""}),
            ("Menubutton.padding", {"sticky": "we", "children": [
                ("Menubutton.label", {"sticky": "nsew"}),
            ]}),
        ]})])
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
                    "McDirt.border",
                    {
                        "sticky": "nswe",
                        "children": [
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
                    },
                )
            ],
        )
        style.layout(
            "TRadiobutton",
            [
                (
                    "McDirt.border",
                    {
                        "sticky": "nswe",
                        "children": [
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
        background=dirt_bg,
        foreground=TEXT,
        bordercolor=BORDER,
        lightcolor=LIGHT,
        darkcolor=BORDER_DARK,
        troughcolor=INPUT_BG,
        focuscolor=GOLD,
    )
    style.configure("TFrame", background=dirt_bg)
    style.configure("TButton", padding=(9, 5 if compact else 6), foreground=TEXT, anchor="center", font=(font_family, base_size))
    style.configure("Launcher.TButton", padding=(12, 9), font=(font_family, 15))
    style.map(
        "TButton",
        foreground=[("disabled", "#A0A0A0"), ("pressed", HOVER_TEXT), ("active", HOVER_TEXT)],
    )
    style.configure("TLabel", background=dirt_bg, foreground=TEXT, font=(font_family, base_size), padding=(0, 0))
    style.configure("TMenubutton", foreground=TEXT, font=(font_family, base_size), padding=(8, 4),
                    arrowcolor=TEXT_MUTED)
    style.configure("Section.TLabel", background=dirt_bg, foreground=GOLD, font=(font_family, base_size, "bold"), padding=(0, 0))
    style.configure("Title.TLabel", foreground=TEXT, font=(font_family, 16, "bold"))
    style.configure("Muted.TLabel", foreground=TEXT_MUTED)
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
        background=dirt_bg,
        bordercolor=BORDER,
        lightcolor=BORDER,
        darkcolor=BORDER_DARK,
        relief="solid",
        borderwidth=2,
    )
    style.configure(
        "TLabelframe.Label",
        background=dirt_bg,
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
    style.configure("TNotebook", background=dirt_bg, bordercolor=BORDER_DARK, tabmargins=(4, 2, 4, 0), padding=2)
    style.configure("TNotebook.Tab", padding=(12, 5), foreground="#D0D0D0", font=(font_family, base_size))
    style.map("TNotebook.Tab", foreground=[("selected", TEXT), ("active", HOVER_TEXT)])
    style.configure("Workspace.TNotebook", tabposition="wn", tabmargins=(0, 1, 6, 0))
    style.configure("Workspace.TNotebook.Tab", padding=(14, 9), width=12)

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
    style.configure("Server.Treeview", rowheight=pixel_size(root, 64))
    style.configure("ServerDetails.Treeview", rowheight=pixel_size(root, 38))
    style.layout(
        "ServerDetails.Treeview.Item",
        [("Treeitem.padding", {"sticky": "nswe", "children": [("Treeitem.image", {"side": "left", "sticky": ""})]})],
    )
    style.layout(
        "Server.Treeview.Item",
        [("Treeitem.padding", {"sticky": "nswe", "children": [
            ("Treeitem.image", {"side": "left", "sticky": "w"}),
            ("Treeitem.text", {"side": "left", "sticky": "w"}),
        ]})],
    )
    style.configure("Treeview.Heading", foreground=TEXT, padding=(5, 5), font=(font_family, base_size))
    style.map("Treeview.Heading", foreground=[("active", HOVER_TEXT)])
    style.map("Treeview", background=[("selected", SELECTED)], foreground=[("selected", HOVER_TEXT)])

    style.configure("TCheckbutton", background=dirt_bg, foreground=TEXT, padding=(3, 1))
    style.map("TCheckbutton", background=[("active", dirt_bg)], foreground=[("disabled", "#787878"), ("active", HOVER_TEXT)])
    style.configure("TRadiobutton", background=dirt_bg, foreground=TEXT, padding=(3, 1))
    style.map("TRadiobutton", background=[("active", dirt_bg)], foreground=[("disabled", "#787878"), ("active", HOVER_TEXT)])
    style.configure("TSeparator", background="#555555")
    style.configure("Horizontal.TProgressbar", thickness=15)
    style.configure("Vertical.TScrollbar", troughcolor=INPUT_BG, bordercolor="#000000", width=14)
    style.configure("Horizontal.TScrollbar", troughcolor=INPUT_BG, bordercolor="#000000", width=14)

    # Automatically render every ttk.Button with authentic 2px Minecraft drop-shadowed text
    application = root.nametowidget(".")
    if not getattr(application, "_mc_button_binding", False):
        application.bind_class("TButton", "<Map>", lambda event: refresh_mc_button(event.widget), add="+")
        application._mc_button_binding = True

    # Raw Tk defaults for Toplevel windows, Listboxes, Text widgets, Menus, and Combobox popdowns
    root.option_add("*Toplevel.background", dirt_bg)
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
