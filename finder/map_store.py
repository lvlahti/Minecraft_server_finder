"""Persistent, world-coordinate terrain tiles for the desktop map."""

from collections import OrderedDict
from contextlib import closing
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
import sqlite3
from time import time

from PIL import Image, ImageChops

TILE_SIZE = 192
BACKGROUND = (36, 43, 49)
MAX_TILES = 1600
MAX_IMPORT_PIXELS = 16_777_216


@dataclass(frozen=True)
class Tile:
    image: Image.Image
    revision: str
    pending: bool = False


@dataclass(frozen=True)
class Overlay:
    image: Image.Image
    x: int
    z: int
    step: float
    linked: bool = False


def terrain_image(image):
    difference = ImageChops.difference(image, Image.new("RGB", image.size, BACKGROUND))
    mask = ImageChops.lighter(ImageChops.lighter(difference.getchannel("R"), difference.getchannel("G")),
                             difference.getchannel("B")).point([0] + [255] * 255)
    image.putalpha(mask)
    return image


def png(image):
    with BytesIO() as buffer:
        image.save(buffer, "PNG", compress_level=2)
        return buffer.getvalue()


class MapStore:
    def __init__(self, path):
        self.path = Path(path)

    def database(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(self.path, timeout=1)
        try:
            db.execute("""CREATE TABLE IF NOT EXISTS tiles (
                server TEXT, world TEXT, x INTEGER, z INTEGER, step INTEGER, revision TEXT,
                image BLOB, updated INTEGER,
                PRIMARY KEY (server, world, x, z, step))""")
            db.execute("""CREATE TABLE IF NOT EXISTS overlays (
                server TEXT, world TEXT, x INTEGER, z INTEGER, step REAL, image BLOB,
                PRIMARY KEY (server, world))""")
            db.execute("""CREATE TABLE IF NOT EXISTS markers (
                server TEXT, world TEXT, id TEXT, name TEXT, color TEXT, x REAL, z REAL, y REAL,
                PRIMARY KEY (server, world, id))""")
            db.execute("""CREATE TABLE IF NOT EXISTS xaero_links (
                server TEXT, world TEXT, path TEXT, identity TEXT,
                PRIMARY KEY (server, world))""")
            return db
        except sqlite3.Error:
            db.close()
            raise

    def read(self, namespace, keys, overlay=False):
        result = OrderedDict()
        source = None
        try:
            with closing(self.database()) as db, db:
                for key in keys:
                    row = db.execute("SELECT revision,image FROM tiles WHERE server=? AND world=? AND x=? AND z=? AND step=?",
                                     (*namespace, *key)).fetchone()
                    if row:
                        with Image.open(BytesIO(row[1])) as image:
                            result[key] = Tile(image.convert("RGBA"), row[0])
                if overlay:
                    row = db.execute("""SELECT x,z,step,image, xaero_links.path IS NOT NULL
                        FROM overlays LEFT JOIN xaero_links USING(server,world)
                        WHERE server=? AND world=?""", namespace).fetchone()
                    if row:
                        with Image.open(BytesIO(row[3])) as image:
                            source = Overlay(image.convert("RGBA"), *row[:3], bool(row[4]))
        except (OSError, sqlite3.Error):
            pass
        return result, source

    def write(self, namespace, key, tile):
        try:
            with closing(self.database()) as db, db:
                db.execute("INSERT OR REPLACE INTO tiles VALUES(?,?,?,?,?,?,?,?)",
                           (*namespace, *key, tile.revision, png(tile.image), int(time())))
                if db.execute("SELECT count(*) FROM tiles").fetchone()[0] > MAX_TILES + 32:
                    db.execute("DELETE FROM tiles WHERE rowid IN (SELECT rowid FROM tiles ORDER BY updated DESC LIMIT -1 OFFSET ?)",
                               (MAX_TILES,))
        except (OSError, sqlite3.Error):
            pass

    @staticmethod
    def read_png(path, x, z, step, linked=False):
        with Image.open(path, formats=("PNG",)) as image:
            if not 1 <= image.width * image.height <= MAX_IMPORT_PIXELS:
                raise ValueError("Choose a PNG with at most 16 million pixels.")
            return Overlay(image.convert("RGBA"), x, z, step, linked)

    def import_overlay(self, namespace, path, x, z, step, linked=False):
        path = str(Path(path).resolve())
        identity = self.file_identity(path) if linked else None
        source = self.read_png(path, x, z, step, linked)
        if linked and self.file_identity(path) != identity:
            raise ValueError("The Xaero PNG is being written. Try again after the export completes.")
        with closing(self.database()) as db, db:
            db.execute("INSERT OR REPLACE INTO overlays VALUES(?,?,?,?,?,?)",
                       (*namespace, x, z, step, png(source.image)))
            db.execute("DELETE FROM xaero_links WHERE server=? AND world=?", namespace)
            if linked:
                db.execute("INSERT INTO xaero_links VALUES(?,?,?,?)", (*namespace, path, identity))
        return source

    @staticmethod
    def file_identity(path):
        info = Path(path).stat()
        return f"{info.st_mtime_ns}:{info.st_size}"

    def poll_xaero(self, namespace):
        with closing(self.database()) as db:
            row = db.execute("""SELECT path,identity,x,z,step FROM xaero_links
                JOIN overlays USING(server,world) WHERE server=? AND world=?""", namespace).fetchone()
            if row is None:
                return None
            path, old_identity, x, z, step = row
            identity = self.file_identity(path)
            if identity == old_identity:
                return None
            source = self.read_png(path, x, z, step, True)
            if self.file_identity(path) != identity:
                return None
            with db:
                changed = db.execute("""UPDATE xaero_links SET identity=?
                    WHERE server=? AND world=? AND path=? AND identity=?""",
                                     (identity, *namespace, path, old_identity)).rowcount
                if changed:
                    db.execute("UPDATE overlays SET image=? WHERE server=? AND world=?",
                               (png(source.image), *namespace))
                    return source
            return None

    def markers(self, namespace, change=None, remove=None):
        with closing(self.database()) as db, db:
            if change:
                db.execute("INSERT OR REPLACE INTO markers VALUES(?,?,?,?,?,?,?,?)",
                           (*namespace, *(change[key] for key in ("id", "name", "color", "x", "z", "y"))))
            if remove:
                db.execute("DELETE FROM markers WHERE server=? AND world=? AND id=?", (*namespace, remove))
            names = ("id", "name", "color", "x", "z", "y")
            return [dict(zip(names, row, strict=True)) | {"type": "pin", "world": namespace[1]}
                    for row in db.execute("SELECT id,name,color,x,z,y FROM markers WHERE server=? AND world=? ORDER BY name",
                                          namespace)]
