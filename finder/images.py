"""Decode only small inline PNG textures and reuse the rendered icons."""

import base64
from functools import lru_cache
from io import BytesIO
import struct
import zlib

from PIL import Image, ImageDraw

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
PNG_URI = "data:image/png;base64,"
MAX_PNG_BYTES = 32 * 1024


def inline_icon(value: object) -> bytes | None:
    if not isinstance(value, str) or not value.startswith(PNG_URI):
        return None
    encoded = value[len(PNG_URI):]
    if len(encoded) > ((MAX_PNG_BYTES + 2) // 3) * 4:
        return None
    try:
        png = base64.b64decode(encoded, validate=True)
    except ValueError:
        return None
    if png_dimensions(png) == (64, 64):
        return png
    return None


def png_dimensions(png: bytes) -> tuple[int, int] | None:
    if (33 <= len(png) <= MAX_PNG_BYTES and png.startswith(PNG_SIGNATURE)
            and png[8:16] == b"\x00\x00\x00\rIHDR"):
        return struct.unpack_from(">II", png, 16)
    return None


def load_png(png: bytes, sizes: tuple[tuple[int, int], ...]) -> Image.Image | None:
    if png_dimensions(png) not in sizes:
        return None
    # Retain the pixel data and transparency. Compressed text and color profiles are unnecessary.
    stripped = bytearray(PNG_SIGNATURE)
    offset = len(PNG_SIGNATURE)
    while offset + 12 <= len(png):
        size, kind = struct.unpack_from(">I4s", png, offset)
        end = offset + 12 + size
        if end > len(png):
            return None
        if zlib.crc32(png[offset + 4:end - 4]) != struct.unpack_from(">I", png, end - 4)[0]:
            return None
        if kind in (b"IHDR", b"PLTE", b"tRNS", b"IDAT", b"IEND"):
            stripped.extend(png[offset:end])
        elif not kind[0] & 32:
            return None
        offset = end
        if kind == b"IEND" and size == 0 and offset == len(png):
            try:
                with Image.open(BytesIO(stripped), formats=("PNG",)) as image:
                    return image.convert("RGBA")
            except (OSError, ValueError, SyntaxError, IndexError, struct.error):
                return None
    return None


@lru_cache(maxsize=1)
def default_icon() -> Image.Image:
    pixel = Image.new("RGBA", (16, 16), "#c8cdce")
    draw = ImageDraw.Draw(pixel)
    draw.rectangle((2, 2, 13, 13), fill="#35464a", outline="#17252a")
    for y in (3, 7, 11):
        draw.rectangle((3, y, 12, y + 1), fill="#899b99")
        draw.point((10, y), fill="#86eb9b")
    draw.line((2, 14, 13, 14), fill="#a3aeae")
    return pixel.resize((64, 64), Image.Resampling.NEAREST)


@lru_cache(maxsize=256)
def server_images(png: bytes | None) -> tuple[Image.Image, Image.Image]:
    original = load_png(png, ((64, 64),)) if png is not None else None
    if original is None:
        original = default_icon()
    return original.resize((32, 32), Image.Resampling.NEAREST), original


def skin_portrait(png: bytes) -> Image.Image | None:
    skin = load_png(png, ((64, 64), (64, 32)))
    if skin is None:
        return None
    face = skin.crop((8, 8, 16, 16))
    face.alpha_composite(skin.crop((40, 8, 48, 16)))
    return face.resize((64, 64), Image.Resampling.NEAREST)
