import ctypes as c
from ctypes import wintypes as w
from hashlib import file_digest
import os
from pathlib import Path
from shutil import copyfile
import struct
import subprocess
from tempfile import TemporaryDirectory
import time

from PyInstaller.archive.readers import CArchiveReader

exe = Path("dist/modern/Minecraft-Server-Finder-Modern.exe").resolve()
with exe.open("rb") as file:
    file.seek(60)
    offset = struct.unpack("<I", file.read(4))[0]
    file.seek(offset)
    assert file.read(6) == b"PE\0\0\x64\x86", "Expected native x64 PE"
with exe.open("rb") as file:
    print(exe.stat().st_size, "bytes, SHA-256", file_digest(file, "sha256").hexdigest())

archive = CArchiveReader(str(exe))
paths = {path.replace("\\", "/") for path in archive.toc}
assert {"assets/finder.ico", "licenses/qt/lgpl-3.0.txt", "licenses/qt/gpl-3.0.txt"} <= paths
assert any(path.endswith("/Qt6Widgets.dll") for path in paths)
modules = archive.open_embedded_archive("PYZ.pyz").toc
assert {"finder_modern.main", "finder_modern.map_view", "finder_modern.world_tools", "finder.updates"} <= modules.keys()
user32 = c.WinDLL("user32", use_last_error=True)
kernel32 = c.WinDLL("kernel32", use_last_error=True)
proc_open = kernel32.OpenProcess
proc_open.argtypes = (w.DWORD, w.BOOL, w.DWORD)
proc_open.restype = w.HANDLE
query = kernel32.QueryFullProcessImageNameW
query.argtypes = (w.HANDLE, w.DWORD, w.LPWSTR, c.POINTER(w.DWORD))
query.restype = w.BOOL
kernel32.CloseHandle.argtypes = (w.HANDLE,)


def find_window(path):
    result = None

    @c.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
    def inspect(hwnd, _):
        nonlocal result
        title = c.create_unicode_buffer(128)
        user32.GetWindowTextW(w.HWND(hwnd), title, len(title))
        if not title.value.startswith("Minecraft Server Finder Modern"):
            return True
        pid = w.DWORD()
        user32.GetWindowThreadProcessId(w.HWND(hwnd), c.byref(pid))
        handle = proc_open(0x1000, False, pid)
        if handle:
            try:
                filename = c.create_unicode_buffer(1024)
                size = w.DWORD(len(filename))
                if query(handle, 0, filename, c.byref(size)) and Path(filename.value) == path:
                    result = hwnd
                    return False
            finally:
                kernel32.CloseHandle(handle)
        return True

    user32.EnumWindows(inspect, 0)
    return result


work = Path(__file__).resolve().parent
with TemporaryDirectory(prefix="launch-", ignore_cleanup_errors=True) as folder:
    test_exe = Path(folder) / "Minecraft-Server-Finder-Modern-smoke.exe"
    copyfile(exe, test_exe)
    environment = os.environ.copy()
    environment["LOCALAPPDATA"] = str(Path(folder) / "appdata")
    startup = subprocess.STARTUPINFO()
    startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    startup.wShowWindow = subprocess.SW_HIDE
    process = subprocess.Popen([str(test_exe)], cwd=folder, env=environment, startupinfo=startup)
    hwnd = None
    try:
        deadline = time.monotonic() + 30
        while process.poll() is None and time.monotonic() < deadline:
            hwnd = find_window(test_exe)
            if hwnd:
                break
            time.sleep(0.2)
        assert hwnd, f"Packaged app did not reach its main window (process status {process.poll()})."
        user32.PostMessageW(w.HWND(hwnd), 0x0010, 0, 0)  # WM_CLOSE
        assert process.wait(timeout=8) == 0
        print("Modern Windows x64 executable reached its native Qt window and closed normally.")
    finally:
        if process.poll() is None:
            if hwnd:
                user32.PostMessageW(w.HWND(hwnd), 0x0010, 0, 0)
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.terminate()
                process.wait(timeout=5)
