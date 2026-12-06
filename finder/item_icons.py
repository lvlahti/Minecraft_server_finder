"""Read artwork from an installed client or a local export made by its renderer."""

from contextlib import ExitStack
from io import BytesIO
from pathlib import Path
import re
from zipfile import BadZipFile, ZipFile

from PIL import Image

from .minecraft import default_game_directory

ITEM_ID = re.compile(r"([a-z0-9_-][a-z0-9._-]{0,63}):([a-z0-9_-][a-z0-9._/-]{0,119})")
VERSION = re.compile(r"\d+\.\d+(?:\.\d+)?")
PNG_LIMIT = 2 * 1024 * 1024
ICON_SIZE = 32


class ItemIcons:
    def __init__(self, game_directory: Path, version: str, source: Path | None = None) -> None:
        self.game_directory = game_directory
        self.source = source
        self.exports = source if source is not None and source.suffix.lower() not in (".jar", ".zip") else game_directory / "icon-exports-x64"
        match = VERSION.match(version)
        self.release = match.group() if match is not None else ""
        self.clients: tuple[Path, ...] | None = None
        self.cache: dict[str, Image.Image | None] = {}

    def find_clients(self) -> tuple[Path, ...]:
        paths = []
        if self.source is not None and self.source.suffix.lower() in (".jar", ".zip"):
            paths.append(self.source)
        if self.release:
            for root in dict.fromkeys((self.game_directory, default_game_directory())):
                versions = root / "versions"
                paths.append(versions / self.release / f"{self.release}.jar")
                try:
                    matching = (folder for folder in versions.iterdir()
                                if folder.name.endswith(("-" + self.release, " " + self.release)))
                    for folder in sorted(matching, reverse=True):
                        paths.append(folder / f"{folder.name}.jar")
                except OSError:
                    pass
        return tuple(path for path in dict.fromkeys(paths) if path.is_file())

    def load(self, items: tuple[str, ...]) -> dict[str, Image.Image | None]:
        if self.clients is None:
            self.clients = self.find_clients()
        with ExitStack() as files:
            archives = []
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
        for client in clients:
            for area in ("item", "block"):
                try:
                    asset = client.getinfo(f"assets/{namespace}/textures/{area}/{name}.png")
                    if asset.file_size <= PNG_LIMIT:
                        image = decode_icon(client.read(asset))
                        if image is not None:
                            return image
                except (OSError, BadZipFile, KeyError, RuntimeError):
                    continue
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
