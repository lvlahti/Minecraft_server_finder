"""Local Windows Rust core. Never search PATH or the working directory for the DLL."""
import ctypes as c
from pathlib import Path
import sys

from PIL import Image


class _Tile(c.Structure):
    _fields_ = [("x", c.c_int32), ("z", c.c_int32), ("step", c.c_int32)]


def _load():
    if sys.platform != "win32" or c.sizeof(c.c_void_p) != 8:
        return None
    path = Path(__file__).resolve().parents[1] / "native" / "target" / "release" / "finder_core.dll"
    if not path.is_file():
        if getattr(sys, "frozen", False):
            raise RuntimeError("Missing bundled Finder core")
        return None
    dll = c.CDLL(str(path))
    dll.finder_abi.argtypes = []
    dll.finder_abi.restype = c.c_uint32
    if dll.finder_abi() != 1:
        raise RuntimeError("Unsupported Finder core version")
    dll.surface_rgba.argtypes = [c.c_char_p, c.c_size_t, c.c_void_p, c.c_size_t]
    dll.surface_rgba.restype = c.c_bool
    dll.visible.argtypes = [c.c_double]*3 + [c.c_int32]*4 + [c.POINTER(_Tile), c.c_size_t]
    dll.visible.restype = c.c_int32
    return dll


core = _load()


def surface(pixels, size):
    if core is None or len(pixels) != size[0]*size[1]*3 or not 0 < len(pixels) <= 384*256*3:
        return None
    buffer = bytearray(size[0]*size[1]*4)
    view = (c.c_ubyte * len(buffer)).from_buffer(buffer)
    if not core.surface_rgba(pixels, len(pixels), view, len(buffer)):
        return None
    return Image.frombuffer("RGBA", size, buffer, "raw", "RGBA", 0, 1)


def visible(center, scale, width, height, step, margin):
    if core is None:
        return None
    tiles = (_Tile*256)()
    count = core.visible(*center, scale, width, height, step or 0, margin, tiles, len(tiles))
    if count < 0:
        return None
    return tuple((t.x, t.z, t.step) for t in tiles[:count])
