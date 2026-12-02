"""Local stack traces for the windowed executable."""

from datetime import datetime
import faulthandler
from pathlib import Path
from traceback import walk_tb
from typing import TextIO

from . import __version__

MAX_LOG_BYTES = 256 * 1024
_log: TextIO | None = None


def start_diagnostics(directory: Path) -> None:
    global _log
    try:
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / "diagnostics.log"
        mode = "w" if path.is_file() and path.stat().st_size >= MAX_LOG_BYTES else "a"
        _log = path.open(mode, encoding="utf-8", buffering=1)
        faulthandler.enable(_log)
    except (OSError, RuntimeError):
        return
    record(f"Minecraft Server Finder {__version__} started")


def record(message: str) -> None:
    if _log is not None:
        try:
            _log.write(f"{datetime.now().astimezone().isoformat(timespec='seconds')} {message}\n")
        except OSError:
            pass


def record_callback_error(error_type, _error, traceback) -> None:
    record(f"Tk callback error ({error_type.__name__})")
    for frame, line in walk_tb(traceback):
        record(f"  {Path(frame.f_code.co_filename).name}:{line} in {frame.f_code.co_name}")
