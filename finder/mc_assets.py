"""Discover installed Minecraft JARs / resource packs and load authentic GUI sprites."""

from __future__ import annotations

from io import BytesIO
from pathlib import Path
import random
import re
from zipfile import BadZipFile, ZipFile

from PIL import Image, ImageEnhance

from .minecraft import default_game_directory

_VERSION_PARTS = re.compile(r"\d+")
_ARCHIVE_CACHE: dict[tuple[str, str], tuple[Path, ...]] = {}
_TEXTURE_CACHE: dict[str, Image.Image | None] = {}


def _version_sort_key(path: Path) -> tuple[tuple[int, ...], str]:
    nums = tuple(int(n) for n in _VERSION_PARTS.findall(path.stem))
    return nums, path.name.lower()


def discover_minecraft_archives(
    game_directory: Path | None = None,
    preferred_release: str = "",
    source: Path | None = None,
) -> tuple[Path, ...]:
    """Return resource packs and client JARs ordered by priority and newest version first."""
    cache_key = (str(game_directory or ""), f"{preferred_release}|{source or ''}")
    if source is None and cache_key in _ARCHIVE_CACHE:
        return _ARCHIVE_CACHE[cache_key]

    paths: list[Path] = []
    if source is not None and source.suffix.lower() in (".jar", ".zip") and source.is_file():
        paths.append(source)

    roots = tuple(dict.fromkeys(p for p in (game_directory, default_game_directory()) if p is not None))

    # 1. Resource packs (.zip) take visual priority if installed
    for root in roots:
        for pack_dir in (root / "resourcepacks", *sorted((root / "versions").glob("*/resourcepacks"))):
            try:
                if pack_dir.is_dir():
                    for pack in sorted(pack_dir.glob("*.zip"), key=lambda p: p.name.lower()):
                        if pack.is_file():
                            paths.append(pack)
            except OSError:
                pass

    # 2. Exact version matches in versions/
    if preferred_release:
        for root in roots:
            versions = root / "versions"
            exact = versions / preferred_release / f"{preferred_release}.jar"
            if exact.is_file():
                paths.append(exact)
            try:
                if versions.is_dir():
                    matching = (
                        folder for folder in versions.iterdir()
                        if folder.is_dir() and folder.name.endswith(("-" + preferred_release, " " + preferred_release))
                    )
                    for folder in sorted(matching, reverse=True):
                        jar = folder / f"{folder.name}.jar"
                        if jar.is_file():
                            paths.append(jar)
            except OSError:
                pass

    # 3. All installed client JARs ordered newest version first
    discovered_jars: list[Path] = []
    for root in roots:
        versions = root / "versions"
        try:
            if not versions.is_dir():
                continue
            for folder in versions.iterdir():
                if not folder.is_dir():
                    continue
                jar = folder / f"{folder.name}.jar"
                if jar.is_file():
                    discovered_jars.append(jar)
        except OSError:
            pass

    discovered_jars.sort(key=_version_sort_key, reverse=True)
    # Prefer full client JARs (>= 1 MB) before tiny loader stubs
    large_jars = [p for p in discovered_jars if p.stat().st_size >= 1_000_000]
    small_jars = [p for p in discovered_jars if p.stat().st_size < 1_000_000]
    paths.extend(large_jars)
    paths.extend(small_jars)

    result = tuple(path for path in dict.fromkeys(paths) if path.is_file())
    if source is None:
        _ARCHIVE_CACHE[cache_key] = result
    return result


def read_mc_texture(rel_path: str, *, game_directory: Path | None = None) -> Image.Image | None:
    """Read an RGBA texture under assets/minecraft/textures/<rel_path> from installed archives."""
    norm = rel_path.lstrip("/")
    if game_directory is None and norm in _TEXTURE_CACHE:
        cached = _TEXTURE_CACHE[norm]
        return cached.copy() if cached is not None else None

    full_name = f"assets/minecraft/textures/{norm}"
    found: Image.Image | None = None
    for archive in discover_minecraft_archives(game_directory):
        try:
            with ZipFile(archive) as zf:
                if full_name not in zf.namelist():
                    continue
                data = zf.read(full_name)
                with Image.open(BytesIO(data), formats=("PNG",)) as src:
                    found = src.convert("RGBA")
                break
        except (OSError, BadZipFile, KeyError, ValueError, RuntimeError):
            continue

    if game_directory is None:
        _TEXTURE_CACHE[norm] = found
    return found.copy() if found is not None else None


def average_hex(image: Image.Image) -> str:
    """Return the average RGB hex color of an RGBA/RGB image."""
    rgb = image.convert("RGB")
    pixels = list(rgb.get_flattened_data() if hasattr(rgb, "get_flattened_data") else rgb.getdata())
    if not pixels:
        return "#2A1D15"
    n = len(pixels)
    r = sum(p[0] for p in pixels) // n
    g = sum(p[1] for p in pixels) // n
    b = sum(p[2] for p in pixels) // n
    return f"#{r:02X}{g:02X}{b:02X}"


def _scale_brightness(image: Image.Image, factor: float) -> Image.Image:
    rgba = image.convert("RGBA")
    r, g, b, a = rgba.split()
    rgb = Image.merge("RGB", (r, g, b))
    dark = ImageEnhance.Brightness(rgb).enhance(factor)
    dr, dg, db = dark.split()
    return Image.merge("RGBA", (dr, dg, db, a))


def _procedural_dirt(scale: int = 4, brightness: float = 0.36) -> Image.Image:
    rng = random.Random(1031)
    palette = (
        (134, 96, 67), (121, 85, 58), (121, 85, 58),
        (105, 73, 49), (105, 73, 49), (89, 61, 41), (74, 50, 34),
    )
    pebbles = ((132, 130, 128), (112, 110, 108))
    base = Image.new("RGBA", (16, 16))
    px = base.load()
    for y in range(16):
        for x in range(16):
            c = rng.choice(pebbles) if rng.random() < 0.08 else rng.choice(palette)
            px[x, y] = (
                max(0, min(255, int(c[0] * brightness))),
                max(0, min(255, int(c[1] * brightness))),
                max(0, min(255, int(c[2] * brightness))),
                255,
            )
    return base.resize((16 * scale, 16 * scale), Image.Resampling.NEAREST) if scale > 1 else base


def load_dirt_tile(scale: int = 4, brightness: float = 0.36, *, game_directory: Path | None = None) -> Image.Image:
    """Load real Minecraft dirt.png darkened to menu brightness and upscaled NEAREST."""
    raw = (
        read_mc_texture("block/dirt.png", game_directory=game_directory)
        or read_mc_texture("gui/options_background.png", game_directory=game_directory)
    )
    if raw is None:
        return _procedural_dirt(scale=scale, brightness=brightness)
    tile = _scale_brightness(raw, brightness)
    target = (raw.width * scale, raw.height * scale)
    return tile.resize(target, Image.Resampling.NEAREST)


def load_button_sprite(state: str, *, game_directory: Path | None = None) -> Image.Image:
    """Load authentic Minecraft stone button sprite cropped tightly for desktop buttons."""
    sprite_map = {
        "normal": "gui/sprites/widget/button.png",
        "active": "gui/sprites/widget/button_highlighted.png",
        "disabled": "gui/sprites/widget/button_disabled.png",
    }
    target_state = "normal" if state == "pressed" else state
    img = read_mc_texture(sprite_map.get(target_state, "gui/sprites/widget/button.png"), game_directory=game_directory)
    if img is None:
        widgets = read_mc_texture("gui/widgets.png", game_directory=game_directory)
        if widgets is not None:
            crop_y = {"disabled": 46, "normal": 66, "active": 86}.get(target_state, 66)
            img = widgets.crop((0, crop_y, 200, crop_y + 20))

    if img is None:
        from .theme import make_stone_button_image
        return make_stone_button_image(state)

    if state == "pressed":
        img = _scale_brightness(img, 0.78)
    # Crop to a compact 36x20 -> 72x32 9-slice sprite so narrow buttons ("Prev", "Next", "Clear")
    # stay compact while wider buttons stretch cleanly across the center stone fill.
    w, h = img.size
    if w > 36:
        left = img.crop((0, 0, 18, h))
        right = img.crop((w - 18, 0, w, h))
        compact_btn = Image.new("RGBA", (36, h))
        compact_btn.paste(left, (0, 0))
        compact_btn.paste(right, (18, 0))
        img = compact_btn
        w = 36
    # Scale 2x horizontally for chunky border, and 32px tall (2x border + 1.6x center) for crisp desktop buttons
    scaled = img.resize((w * 2, h * 2), Image.Resampling.NEAREST)
    top_b = scaled.crop((0, 0, scaled.width, 6))
    mid_b = scaled.crop((0, 6, scaled.width, scaled.height - 6)).resize((scaled.width, 20), Image.Resampling.NEAREST)
    bot_b = scaled.crop((0, scaled.height - 6, scaled.width, scaled.height))
    out = Image.new("RGBA", (scaled.width, 32))
    out.paste(top_b, (0, 0))
    out.paste(mid_b, (0, 6))
    out.paste(bot_b, (0, 26))
    return out


def load_tab_sprite(state: str, *, game_directory: Path | None = None) -> Image.Image:
    """Load authentic Minecraft tab sprite (cropped compactly for desktop notebook tabs)."""
    sprite_map = {
        "normal": "gui/sprites/widget/tab.png",
        "active": "gui/sprites/widget/tab_highlighted.png",
        "selected": "gui/sprites/widget/tab_selected.png",
    }
    img = read_mc_texture(sprite_map.get(state, "gui/sprites/widget/tab.png"), game_directory=game_directory)
    if img is None:
        from .theme import make_tab_image
        return make_tab_image(state)
    # Compact width (36px -> 72px) and full 24px -> 30px height with bottom preserved cleanly
    w, h = img.size
    if w > 36:
        left = img.crop((0, 0, 18, h))
        right = img.crop((w - 18, 0, w, h))
        compact_tab = Image.new("RGBA", (36, h))
        compact_tab.paste(left, (0, 0))
        compact_tab.paste(right, (18, 0))
        img = compact_tab
    scaled = img.resize((img.width * 2, h * 2), Image.Resampling.NEAREST)
    top_t = scaled.crop((0, 0, scaled.width, 6))
    mid_t = scaled.crop((0, 6, scaled.width, max(8, scaled.height - 6))).resize((scaled.width, 18), Image.Resampling.NEAREST)
    bot_t = scaled.crop((0, max(6, scaled.height - 4), scaled.width, scaled.height))
    out = Image.new("RGBA", (scaled.width, 28))
    out.paste(top_t, (0, 0))
    out.paste(mid_t, (0, 6))
    out.paste(bot_t, (0, 24))
    return out


def load_checkbox_sprite(
    checked: bool,
    active: bool = False,
    disabled: bool = False,
    *,
    game_directory: Path | None = None,
) -> Image.Image:
    """Load authentic Minecraft checkbox sprite (18x18 NEAREST) with fallback."""
    if checked:
        name = "gui/sprites/widget/checkbox_selected_highlighted.png" if active else "gui/sprites/widget/checkbox_selected.png"
    else:
        name = "gui/sprites/widget/checkbox_highlighted.png" if active else "gui/sprites/widget/checkbox.png"
    img = read_mc_texture(name, game_directory=game_directory)
    if img is None:
        from .theme import make_checkbox_image
        return make_checkbox_image(checked, active=active, disabled=disabled)
    if disabled:
        img = _scale_brightness(img, 0.55)
    return img.resize((18, 18), Image.Resampling.NEAREST)


def load_xp_bar_sprites(*, game_directory: Path | None = None) -> tuple[Image.Image, Image.Image]:
    """Load authentic Minecraft HUD XP bar trough and green progress sprites."""
    bg = read_mc_texture("gui/sprites/hud/experience_bar_background.png", game_directory=game_directory)
    fg = read_mc_texture("gui/sprites/hud/experience_bar_progress.png", game_directory=game_directory)
    if bg is not None and fg is not None:
        return (
            bg.resize((bg.width, bg.height * 3), Image.Resampling.NEAREST),
            fg.resize((fg.width, fg.height * 3), Image.Resampling.NEAREST),
        )
    from .theme import make_xp_bar_image, make_xp_trough_image
    return make_xp_trough_image(), make_xp_bar_image()


def load_scrollbar_sprite(
    vertical: bool,
    active: bool = False,
    *,
    game_directory: Path | None = None,
) -> Image.Image:
    """Load authentic Minecraft Multiplayer scroller sprite."""
    img = read_mc_texture("gui/sprites/widget/scroller.png", game_directory=game_directory)
    if img is None:
        from .theme import make_scrollbar_thumb
        return make_scrollbar_thumb(vertical, active)
    if active:
        img = _scale_brightness(img, 1.18)
    scaled = img.resize((12, 64), Image.Resampling.NEAREST)
    return scaled if vertical else scaled.rotate(90, expand=True)


def load_slot_silhouette(kind: str, *, game_directory: Path | None = None) -> Image.Image | None:
    """Load authentic Minecraft empty armor/offhand slot silhouette sprite (32x32)."""
    img = read_mc_texture(f"gui/sprites/container/slot/{kind}.png", game_directory=game_directory)
    if img is None:
        return None
    return img.resize((32, 32), Image.Resampling.NEAREST)
