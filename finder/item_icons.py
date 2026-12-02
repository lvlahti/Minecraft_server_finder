"""Read artwork from an installed client or a local export made by its renderer."""

from io import BytesIO
from pathlib import Path
import re
from zipfile import BadZipFile, ZipFile

from PIL import Image

ITEM_ID = re.compile(r"([a-z0-9_-][a-z0-9._-]{0,63}):([a-z0-9_-][a-z0-9._/-]{0,119})")
VERSION = re.compile(r"\d+\.\d+(?:\.\d+)?")
PNG_LIMIT = 2 * 1024 * 1024
ICON_SIZE = 32


class ItemIcons:
    def __init__(self, game_directory: Path, version: str, exports: Path | None = None) -> None:
        self.exports = exports or game_directory / "icon-exports-x64"
        match = VERSION.match(version)
        self.client = None
        if match is not None:
            release = match.group()
            self.client = game_directory / "versions" / release / f"{release}.jar"
        self.cache: dict[str, Image.Image | None] = {}

    def load(self, items: tuple[str, ...]) -> dict[str, Image.Image | None]:
        result = {}
        for item in items:
            if item not in self.cache:
                if len(self.cache) >= 256:
                    del self.cache[next(iter(self.cache))]
                self.cache[item] = self.read(item)
            result[item] = self.cache[item]
        return result

    def read(self, item: str) -> Image.Image | None:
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
            if self.client is not None and self.client.is_file():
                with ZipFile(self.client) as client:
                    asset = client.getinfo(f"assets/{namespace}/textures/item/{name}.png")
                    if asset.file_size <= PNG_LIMIT:
                        return decode_icon(client.read(asset))
        except (OSError, BadZipFile, KeyError, RuntimeError):
            pass
        return None


def decode_icon(png: bytes) -> Image.Image | None:
    if len(png) > PNG_LIMIT:
        return None
    try:
        with Image.open(BytesIO(png), formats=("PNG",)) as src:
            if not 1 <= src.width <= 512 or not 1 <= src.height <= 512:
                return None
            image = src.convert("RGBA")
            scale = ICON_SIZE / max(image.size)
            size = max(1, round(image.width * scale)), max(1, round(image.height * scale))
            return image.resize(size, Image.Resampling.NEAREST)
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
        return None
