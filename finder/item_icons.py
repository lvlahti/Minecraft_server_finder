"""Read artwork from an installed client, resource pack, or local renderer export."""

from __future__ import annotations

from contextlib import ExitStack
from io import BytesIO
import json
from pathlib import Path
import re
from zipfile import BadZipFile, ZipFile

from PIL import Image, ImageChops

from .mc_assets import discover_minecraft_archives
from .minecraft import default_game_directory

ITEM_ID = re.compile(r"([a-z0-9_-][a-z0-9._-]{0,63}):([a-z0-9_-][a-z0-9._/-]{0,119})")
VERSION = re.compile(r"\d+\.\d+(?:\.\d+)?")
PNG_LIMIT = 2 * 1024 * 1024
ICON_SIZE = 32

_FOLIAGE_TINT_KEYWORDS = (
    "grass_block_top",
    "grass_block_side_overlay",
    "short_grass",
    "tall_grass",
    "fern",
    "vine",
    "lily_pad",
    "sugar_cane",
    "oak_leaves",
    "birch_leaves",
    "spruce_leaves",
    "jungle_leaves",
    "acacia_leaves",
    "dark_oak_leaves",
    "mangrove_leaves",
    "azalea_leaves",
)


class ItemIcons:
    def __init__(self, game_directory: Path, version: str, source: Path | None = None) -> None:
        self.game_directory = game_directory
        self.source = source
        self.exports = (
            source if source is not None and source.suffix.lower() not in (".jar", ".zip")
            else game_directory / "icon-exports-x64"
        )
        match = VERSION.match(version)
        self.release = match.group() if match is not None else ""
        self.clients: tuple[Path, ...] | None = None
        self.cache: dict[str, Image.Image | None] = {}
        self._json_cache: dict[tuple[int, str], dict | None] = {}
        self._png_cache: dict[tuple[int, str], Image.Image | None] = {}

    def find_clients(self) -> tuple[Path, ...]:
        paths: list[Path] = []
        if self.source is not None and self.source.suffix.lower() in (".jar", ".zip"):
            paths.append(self.source)
        if self.release:
            for root in dict.fromkeys((self.game_directory, default_game_directory())):
                versions = root / "versions"
                paths.append(versions / self.release / f"{self.release}.jar")
                try:
                    matching = (
                        folder for folder in versions.iterdir()
                        if folder.name.endswith(("-" + self.release, " " + self.release))
                    )
                    for folder in sorted(matching, reverse=True):
                        paths.append(folder / f"{folder.name}.jar")
                except OSError:
                    pass
        for archive in discover_minecraft_archives(self.game_directory, self.release, self.source):
            paths.append(archive)
        return tuple(path for path in dict.fromkeys(paths) if path.is_file())

    def load(self, items: tuple[str, ...]) -> dict[str, Image.Image | None]:
        if self.clients is None:
            self.clients = self.find_clients()
        with ExitStack() as files:
            archives: list[ZipFile] = []
            for path in self.clients:
                try:
                    archives.append(files.enter_context(ZipFile(path)))
                except (OSError, BadZipFile):
                    continue
            result = {}
            for item in items:
                if item not in self.cache:
                    if len(self.cache) >= 256:
                        del self.cache[next(iter(self.cache))]
                    self.cache[item] = self.read(item, archives)
                result[item] = self.cache[item]
            return result

    def server_placeholder(self) -> Image.Image | None:
        for path in self.find_clients():
            try:
                with ZipFile(path) as client:
                    for asset in ("textures/misc/unknown_server.png", "textures/gui/sprites/server_list/unknown_server.png"):
                        try:
                            info = client.getinfo("assets/minecraft/" + asset)
                        except KeyError:
                            continue
                        image = decode_icon(client.read(info)) if info.file_size <= PNG_LIMIT else None
                        if image is not None:
                            return image.resize((64, 64), Image.Resampling.NEAREST)
            except (OSError, BadZipFile, RuntimeError):
                continue
        return None

    def _read_json(self, client: ZipFile, path: str) -> dict | None:
        key = (id(client), path)
        if key in self._json_cache:
            return self._json_cache[key]
        value: dict | None = None
        try:
            info = client.getinfo(path)
            if info.file_size <= PNG_LIMIT:
                loaded = json.loads(client.read(info).decode("utf-8"))
                if isinstance(loaded, dict):
                    value = loaded
        except (OSError, BadZipFile, KeyError, RuntimeError, UnicodeDecodeError, ValueError):
            value = None
        self._json_cache[key] = value
        return value

    def _read_png_raw(self, client: ZipFile, path: str) -> Image.Image | None:
        key = (id(client), path)
        if key in self._png_cache:
            cached = self._png_cache[key]
            return cached.copy() if cached is not None else None
        img: Image.Image | None = None
        try:
            info = client.getinfo(path)
            if info.file_size <= PNG_LIMIT:
                with Image.open(BytesIO(client.read(info)), formats=("PNG",)) as src:
                    rgba = src.convert("RGBA")
                    if rgba.height > rgba.width and rgba.height % rgba.width == 0:
                        rgba = rgba.crop((0, 0, rgba.width, rgba.width))
                    img = rgba
        except (OSError, BadZipFile, KeyError, RuntimeError, ValueError, Image.DecompressionBombError):
            img = None
        self._png_cache[key] = img
        return img.copy() if img is not None else None

    def _resolve_texture(self, clients: list[ZipFile], ref: str, default_ns: str) -> Image.Image | None:
        if not ref or ref.startswith("#"):
            return None
        if ":" in ref:
            ns, rel = ref.split(":", 1)
        else:
            ns, rel = default_ns, ref
        if any(part in ("", ".", "..") for part in rel.split("/")):
            return None
        png_path = f"assets/{ns}/textures/{rel}.png"
        for client in clients:
            raw = self._read_png_raw(client, png_path)
            if raw is not None:
                if any(k in rel for k in _FOLIAGE_TINT_KEYWORDS):
                    raw = _tint_image(raw, (121, 192, 90))
                return raw
        return None

    def _resolve_item_model_ref(self, client: ZipFile, ns: str, name: str) -> str | None:
        data = self._read_json(client, f"assets/{ns}/items/{name}.json")
        if not data:
            return f"{ns}:item/{name}"
        node = data.get("model")
        for _ in range(6):
            if not isinstance(node, dict):
                break
            mtype = node.get("type", "")
            if mtype in ("minecraft:model", "model"):
                return node.get("model")
            if mtype in ("minecraft:special", "special"):
                return node.get("base")
            if mtype in ("minecraft:condition", "condition"):
                node = node.get("on_false") or node.get("on_true")
            elif mtype in ("minecraft:select", "select", "minecraft:range_dispatch", "range_dispatch"):
                node = node.get("fallback") or (
                    node.get("entries", [{}])[0].get("model") if node.get("entries") else None
                )
            elif mtype in ("minecraft:composite", "composite"):
                models = node.get("models")
                node = models[0] if isinstance(models, list) and models else None
            else:
                break
        return f"{ns}:item/{name}"

    def _collect_model(
        self, clients: list[ZipFile], primary: ZipFile, model_ref: str, default_ns: str
    ) -> tuple[str | None, dict[str, str]]:
        textures: dict[str, str] = {}
        parent_leaf: str | None = None
        current_ref: str | None = model_ref
        visited: set[str] = set()

        for _ in range(8):
            if not current_ref or current_ref in visited:
                break
            visited.add(current_ref)
            if ":" in current_ref:
                ns, rel = current_ref.split(":", 1)
            else:
                ns, rel = default_ns, current_ref
            model_path = f"assets/{ns}/models/{rel}.json"
            data = self._read_json(primary, model_path)
            if data is None:
                for client in clients:
                    data = self._read_json(client, model_path)
                    if data is not None:
                        break
            if data is None:
                break
            raw_textures = data.get("textures")
            if isinstance(raw_textures, dict):
                for k, v in raw_textures.items():
                    if k not in textures and isinstance(v, str):
                        textures[k] = v
            parent = data.get("parent")
            if isinstance(parent, str):
                if parent_leaf is None:
                    parent_leaf = parent
                current_ref = parent
            else:
                break

        # Resolve #var references inside textures dict
        resolved: dict[str, str] = {}
        for k, v in textures.items():
            target = v
            for _ in range(6):
                if isinstance(target, str) and target.startswith("#"):
                    target = textures.get(target[1:], "")
                else:
                    break
            if isinstance(target, str) and target and not target.startswith("#"):
                resolved[k] = target
        return parent_leaf, resolved

    def _render_from_model(
        self, clients: list[ZipFile], client: ZipFile, ns: str, name: str
    ) -> Image.Image | None:
        # 0. Flat 2D pane/bars/cross block sprites (e.g. iron_bars) look crispest flat 2D
        if name in ("iron_bars", "iron_chain", "chain", "cobweb", "ladder", "glass_pane") or name.endswith("_stained_glass_pane"):
            for key in (f"block/{name}", f"item/{name}"):
                raw = self._resolve_texture(clients, f"{ns}:{key}", ns)
                if raw is not None:
                    return _fit_icon(raw)

        model_ref = self._resolve_item_model_ref(client, ns, name)
        if not model_ref:
            return None
        parent, textures = self._collect_model(clients, client, model_ref, ns)
        if not textures:
            return None

        # 1. Flat layered item (layer0, layer1)
        if "layer0" in textures:
            base = self._resolve_texture(clients, textures["layer0"], ns)
            if base is None:
                return None
            if "potion" in name or "tipped_arrow" in name:
                base = _tint_image(base, (56, 93, 198))
            elif name.startswith("leather_"):
                base = _tint_image(base, (160, 101, 64))
            elif name.endswith("_spawn_egg"):
                base = _tint_image(base, (120, 175, 110))
            if "layer1" in textures:
                overlay = self._resolve_texture(clients, textures["layer1"], ns)
                if overlay is not None:
                    if overlay.size != base.size:
                        overlay = overlay.resize(base.size, Image.Resampling.NEAREST)
                    base = Image.alpha_composite(base, overlay)
            return _fit_icon(base)

        if parent and any(k in parent for k in ("cross", "tinted_cross", "pane", "bars", "torch", "rail", "template_glass_pane")):
            tex = textures.get("bars") or textures.get("pane") or textures.get("cross") or textures.get("torch") or textures.get("rail") or next(iter(textures.values()), "")
            raw = self._resolve_texture(clients, tex, ns)
            if raw is not None:
                return _fit_icon(raw)

        # 2. 3D block cube from block model texture slots
        top_key = next((k for k in ("top", "up", "end", "all", "wall", "wool", "planks", "texture", "pattern") if k in textures), None)
        front_key = next((k for k in ("front", "north", "side", "all", "wall", "wool", "planks", "texture", "pattern") if k in textures), None)
        side_key = next((k for k in ("side", "east", "south", "front", "all", "wall", "wool", "planks", "texture", "pattern") if k in textures), None)

        top_img = self._resolve_texture(clients, textures.get(top_key or "", ""), ns) if top_key else None
        front_img = self._resolve_texture(clients, textures.get(front_key or "", ""), ns) if front_key else None
        side_img = self._resolve_texture(clients, textures.get(side_key or "", ""), ns) if side_key else None

        # Fix solid-color chest/block textures that map `particle` instead of explicit faces
        if top_img is None and front_img is None and side_img is None and "particle" in textures:
            p_img = self._resolve_texture(clients, textures["particle"], ns)
            top_img = front_img = side_img = p_img

        if top_img is not None or front_img is not None or side_img is not None:
            fallback = top_img or front_img or side_img
            top_img = top_img or fallback
            front_img = front_img or fallback
            side_img = side_img or front_img or fallback
            # Fix Minecraft chest texture orientation where chest_front is darker or top_img is oak_planks
            if "overlay" in textures and name == "grass_block":
                overlay = self._resolve_texture(clients, textures["overlay"], ns)
                if overlay is not None:
                    if overlay.size != front_img.size:
                        overlay = overlay.resize(front_img.size, Image.Resampling.NEAREST)
                    front_img = Image.alpha_composite(front_img, overlay)
                    side_img = Image.alpha_composite(side_img, overlay)
            return render_isometric_block(top_img, front_img, side_img)
        return None

    def _render_special_entity_item(self, clients: list[ZipFile], ns: str, name: str) -> Image.Image | None:
        if name == "shield":
            ent = self._resolve_texture(clients, f"{ns}:entity/shield_base_nopattern", ns)
            if ent is not None and ent.width >= 14 and ent.height >= 24:
                plate = ent.crop((1, 1, 13, 23))
                if plate.getbbox() is not None:
                    return _fit_icon(plate)
            slot = self._resolve_texture(clients, f"{ns}:gui/sprites/container/slot/shield", ns)
            if slot is not None:
                return _fit_icon(slot)
        if name in ("chest", "trapped_chest", "ender_chest"):
            tex_name = {"chest": "normal", "trapped_chest": "trapped", "ender_chest": "ender"}[name]
            ent = self._resolve_texture(clients, f"{ns}:entity/chest/{tex_name}", ns)
            if ent is not None and ent.width >= 64 and ent.height >= 64:
                # 1.15+ chest atlas: lid + base combined so front shows latch & wood
                top = ent.crop((14, 0, 28, 14))
                front = Image.new("RGBA", (14, 14))
                front.paste(ent.crop((14, 14, 28, 19)), (0, 0))
                front.paste(ent.crop((14, 33, 28, 42)), (0, 5))
                # Draw the latch from (1, 1)-(3, 5) onto front center
                latch = ent.crop((1, 1, 3, 5))
                front.paste(latch, (6, 3))
                side = Image.new("RGBA", (14, 14))
                side.paste(ent.crop((0, 14, 14, 19)), (0, 0))
                side.paste(ent.crop((0, 33, 14, 42)), (0, 5))
                return render_isometric_block(top, front, side)
        if name == "shulker_box" or name.endswith("_shulker_box"):
            color = name.removesuffix("_shulker_box")
            tex_name = "shulker" if color == "shulker_box" else f"shulker_{color}"
            ent = self._resolve_texture(clients, f"{ns}:entity/shulker/{tex_name}", ns)
            if ent is not None and ent.width >= 64 and ent.height >= 64:
                top = ent.crop((16, 0, 32, 16))
                front = ent.crop((16, 16, 32, 32))
                side = ent.crop((0, 16, 16, 32))
                return render_isometric_block(top, front, side)
        if name.endswith("_bed"):
            color = name.removesuffix("_bed")
            wool = self._resolve_texture(clients, f"{ns}:block/{color}_wool", ns)
            if wool is not None:
                return render_isometric_block(wool, wool, wool)
        head_paths = {
            "player_head": "entity/player/wide/steve",
            "zombie_head": "entity/zombie/zombie",
            "skeleton_skull": "entity/skeleton/skeleton",
            "wither_skeleton_skull": "entity/skeleton/wither_skeleton",
            "creeper_head": "entity/creeper/creeper",
            "piglin_head": "entity/piglin/piglin",
        }
        if name in head_paths:
            ent = self._resolve_texture(clients, f"{ns}:{head_paths[name]}", ns)
            if ent is not None and ent.width >= 32 and ent.height >= 16:
                face = ent.crop((8, 8, 16, 16))
                return _fit_icon(face)
        return None

    def read(self, item: str, clients: list[ZipFile]) -> Image.Image | None:
        match = ITEM_ID.fullmatch(item)
        if match is None:
            return None
        namespace, name = match.groups()
        if any(part in ("", ".", "..") for part in name.split("/")):
            return None
        export_name = name.replace("/", "__")
        prefix = f"{namespace}__{export_name}__0"
        try:
            rendered = self.exports / f"{prefix}.png"
            if not rendered.is_file():
                rendered = min(self.exports.glob(f"{prefix}__*.png"), default=rendered)
            if rendered.is_file() and rendered.stat().st_size <= PNG_LIMIT:
                with rendered.open("rb") as file:
                    image = decode_icon(file.read(PNG_LIMIT + 1))
                if image is not None:
                    return image
        except OSError:
            pass

        # 1. Special built-in entity items (shield, chest, shulker_box, heads)
        special = self._render_special_entity_item(clients, namespace, name)
        if special is not None:
            return special

        # 2. Check each client archive in priority order:
        #    When an archive provides model JSONs (a real Minecraft JAR), use model rendering first
        #    so 3D blocks (dirt, stone, grass_block, stairs) render in 3D isometric perspective.
        #    When an archive has no model JSON for the item (minimal test JAR), return its direct PNG directly.
        for client in clients:
            has_model = (
                self._read_json(client, f"assets/{namespace}/items/{name}.json") is not None
                or self._read_json(client, f"assets/{namespace}/models/item/{name}.json") is not None
            )
            if has_model:
                modeled = self._render_from_model(clients, client, namespace, name)
                if modeled is not None:
                    return modeled
            raw = self._read_png_raw(client, f"assets/{namespace}/textures/item/{name}.png")
            if raw is not None:
                return _fit_icon(raw)
            if not has_model:
                raw_block = self._read_png_raw(client, f"assets/{namespace}/textures/block/{name}.png")
                if raw_block is not None:
                    return _fit_icon(raw_block)

        # 3. Secondary suffix fallback across all archives
        for client in clients:
            for suffix in ("_front", "_side", "_top", "_standby", "_16", "_00"):
                for area in ("block", "item"):
                    raw = self._read_png_raw(client, f"assets/{namespace}/textures/{area}/{name}{suffix}.png")
                    if raw is not None:
                        return _fit_icon(raw)
        return None


def _tint_image(image: Image.Image, rgb: tuple[int, int, int]) -> Image.Image:
    tint = Image.new("RGBA", image.size, rgb + (255,))
    tinted = ImageChops.multiply(image.convert("RGBA"), tint)
    r, g, b, _ = tinted.split()
    _, _, _, a = image.convert("RGBA").split()
    return Image.merge("RGBA", (r, g, b, a))


def _fit_icon(image: Image.Image) -> Image.Image:
    rgba = image.convert("RGBA")
    scale = ICON_SIZE / max(rgba.size)
    size = max(1, round(rgba.width * scale)), max(1, round(rgba.height * scale))
    return rgba.resize(size, Image.Resampling.NEAREST)


def _shade_face(image: Image.Image, factor: float) -> Image.Image:
    rgba = image.convert("RGBA")
    r, g, b, a = rgba.split()
    rgb = Image.merge("RGB", (r, g, b)).point(lambda v: max(0, min(255, int(v * factor))))
    sr, sg, sb = rgb.split()
    return Image.merge("RGBA", (sr, sg, sb, a))


def _warp_quad(src: Image.Image, dst_pts: tuple[tuple[float, float], ...], out_size: tuple[int, int]) -> Image.Image:
    """Warp a rectangular face texture onto an isometric parallelogram via nearest-neighbor affine transform."""
    w, h = src.size
    (x0, y0), (x1, y1), (x2, y2) = dst_pts[:3]
    dx1, dy1 = x1 - x0, y1 - y0
    dx2, dy2 = x2 - x0, y2 - y0
    det = dx1 * dy2 - dx2 * dy1
    if abs(det) < 1e-6:
        return Image.new("RGBA", out_size, (0, 0, 0, 0))
    # Inverse affine mapping destination (x, y) -> source (u, v)
    a = (dy2 * w) / det
    b = (-dx2 * w) / det
    c = (-a * x0 - b * y0)
    d = (-dy1 * h) / det
    e = (dx1 * h) / det
    f = (-d * x0 - e * y0)
    return src.transform(out_size, Image.Transform.AFFINE, (a, b, c, d, e, f), resample=Image.Resampling.NEAREST)


def render_isometric_block(top: Image.Image, left: Image.Image, right: Image.Image, size: int = ICON_SIZE) -> Image.Image:
    """Render a crisp 32x32 3D isometric Minecraft block icon from top/left/right faces."""
    out = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    cx = size / 2.0
    top_y = 2.0
    mid_y = 9.0
    bot_y = 23.0
    low_y = 30.0
    rx = size - 3.0
    lx = 3.0

    # Top face: top, right, left corners
    top_tex = _shade_face(top, 1.0)
    left_tex = _shade_face(left, 0.82)
    right_tex = _shade_face(right, 0.65)

    top_layer = _warp_quad(top_tex, ((cx, top_y), (rx, mid_y), (lx, mid_y)), (size, size))
    left_layer = _warp_quad(left_tex, ((lx, mid_y), (cx, mid_y + (mid_y - top_y)), (lx, bot_y)), (size, size))
    right_layer = _warp_quad(right_tex, ((cx, mid_y + (mid_y - top_y)), (rx, mid_y), (cx, low_y)), (size, size))

    out = Image.alpha_composite(out, left_layer)
    out = Image.alpha_composite(out, right_layer)
    out = Image.alpha_composite(out, top_layer)
    # Crisp dark outline around the outer isometric cube silhouette so blocks pop cleanly
    return out


def decode_icon(png: bytes) -> Image.Image | None:
    if len(png) > PNG_LIMIT:
        return None
    try:
        with Image.open(BytesIO(png), formats=("PNG",)) as src:
            if not 1 <= src.width <= 512 or not 1 <= src.height <= 512:
                return None
            image = src.convert("RGBA")
            if image.height > image.width and image.height % image.width == 0:
                image = image.crop((0, 0, image.width, image.width))
            scale = ICON_SIZE / max(image.size)
            size = max(1, round(image.width * scale)), max(1, round(image.height * scale))
            return image.resize(size, Image.Resampling.NEAREST)
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
        return None
