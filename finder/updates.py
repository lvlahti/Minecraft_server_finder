"""Download a verified Windows release and replace the portable executable."""

from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass
from hashlib import file_digest, sha256
from http.client import HTTPException
from itertools import count
from pathlib import Path
from threading import Event, Thread
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
import ctypes
from ctypes import wintypes
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time

from filelock import FileLock, Timeout

from . import __version__

REPOSITORY = "lvlahti/Minecraft_server_finder"
RELEASES_PAGE = f"https://github.com/{REPOSITORY}/releases"
RELEASES_API = f"https://api.github.com/repos/{REPOSITORY}/releases"
WINDOWS_ASSET = "Minecraft-Server-Finder.exe"
CLASSIC_ASSET = "Minecraft-Server-Finder-Classic.exe"
MODERN_ASSET = "Minecraft-Server-Finder-Modern.exe"
MINECRAFT_THEME_ASSET = "Minecraft-Server-Finder-Minecraft-Theme.exe"
DOWNLOAD_HOSTS = frozenset({"github.com", "release-assets.githubusercontent.com", "objects.githubusercontent.com"})
VERSION_PATTERN = re.compile(r"v?(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)(?:-(alpha|beta|preview|rc)\.([1-9][0-9]*))?")
CHANNEL_ORDER = {"alpha": 0, "beta": 1, "preview": 2, "rc": 3, None: 4}
DIGEST_PATTERN = re.compile(r"[a-f0-9]{64}")
STAGE_PREFIX = ".finder-update-"
STAGE_NAME = re.compile(r"\.finder-update-[a-z0-9_]+")
HELPER = "FinderUpdate.exe"
PAYLOAD = "download.part"
STARTED = "started"
RESTORE = "restore.part"
APPLY_UPDATE = "--apply-finder-update"
STAGE_ENV = "MINECRAFT_FINDER_UPDATE_STAGE"
HELPER_PID_ENV = "MINECRAFT_FINDER_UPDATE_PID"
NETWORK_TIMEOUT = 15
BLOCK_SIZE = 256 * 1024
MAX_METADATA_BYTES = 4 * 1024 * 1024


class UpdateError(Exception):
    pass


class UpdateCancelled(Exception):
    pass


@dataclass(frozen=True)
class UpdateRelease:
    tag: str
    size: int
    digest: str
    filename: str = WINDOWS_ASSET

    @property
    def download_url(self) -> str:
        return f"{RELEASES_PAGE}/download/{self.tag}/{self.filename}"


def version_key(text: str) -> tuple[int, int, int, int, int] | None:
    match = VERSION_PATTERN.fullmatch(text) if len(text) <= 40 else None
    if match is None:
        return None
    major, minor, patch, channel_name, channel_number = match.groups()
    return int(major), int(minor), int(patch), CHANNEL_ORDER[channel_name], int(channel_number or 0)


def track_asset(releases: Iterable[object], current: str, track: str, filename: str, *,
                major: int | None = None, legacy: str | None = None,
                before_legacy: tuple[int, int, int] | None = None) -> tuple[str, dict, str] | None:
    installed = version_key(current)
    if installed is None:
        raise UpdateError("This build has an unrecognized version number.")
    candidate = None
    rank = (installed, False)
    for release in releases:
        if not isinstance(release, dict) or release.get("draft") is not False:
            continue
        tag = release.get("tag_name")
        if not isinstance(tag, str):
            continue
        dedicated = tag.startswith(f"{track}-v")
        key = version_key(tag[len(track) + 1:]) if dedicated else version_key(tag) if legacy and tag.startswith("v") else None
        if not key or key <= installed or major is not None and key[0] != major:
            continue
        if not dedicated and before_legacy is not None and key[:3] >= before_legacy:
            continue
        if (key, dedicated) <= rank:
            continue
        preview = key[3] != CHANNEL_ORDER[None]
        if release.get("prerelease") is not preview or (preview and installed[3] == CHANNEL_ORDER[None]):
            continue
        assets = release.get("assets")
        if not isinstance(assets, list):
            continue
        asset_name = filename if dedicated else legacy
        asset = next((item for item in assets if isinstance(item, dict) and item.get("name") == asset_name
                      and item.get("state") == "uploaded"), None)
        if asset is not None:
            rank, candidate = (key, dedicated), (tag, asset, asset_name)
    return candidate


def select_update(releases: Iterable[object], current: str, *, edition: str = "classic") -> UpdateRelease | None:
    tracks = {
        "classic": (CLASSIC_ASSET, 1, WINDOWS_ASSET),
        "modern": (MODERN_ASSET, 2, None),
        "minecraft-theme": (MINECRAFT_THEME_ASSET, 1, None),
    }
    if edition not in tracks:
        raise UpdateError("This desktop edition has no release track.")
    filename, major, legacy = tracks[edition]
    selected = track_asset(releases, current, edition, filename, major=major, legacy=legacy)
    if selected is None:
        return None
    tag, asset, name = selected
    size = asset.get("size")
    raw_digest = asset.get("digest")
    digest = raw_digest.lower()[7:] if isinstance(raw_digest, str) and raw_digest.startswith("sha256:") else ""
    if type(size) is not int or size < 64 or not DIGEST_PATTERN.fullmatch(digest):
        raise UpdateError("GitHub did not provide a valid size and SHA-256 for the new Windows release.")
    update = UpdateRelease(tag, size, digest, name)
    if asset.get("browser_download_url") != update.download_url:
        raise UpdateError("GitHub returned an unexpected link for the new Windows release.")
    return update


class ReleaseRedirects(HTTPRedirectHandler):
    def __init__(self, hosts: frozenset[str]) -> None:
        self.hosts = hosts

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        self.validate(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)

    def validate(self, url: str) -> None:
        parts = urlsplit(url)
        if parts.scheme != "https" or parts.netloc not in self.hosts:
            raise UpdateError("GitHub redirected the request to an unexpected address.")


def open_release_url(url: str, hosts: frozenset[str], *, metadata: bool = False):
    redirects = ReleaseRedirects(hosts)
    redirects.validate(url)
    headers = {"User-Agent": f"Minecraft-Server-Finder/{__version__}"}
    if metadata:
        headers.update({"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2026-03-10"})
    return build_opener(redirects).open(Request(url, headers=headers), timeout=NETWORK_TIMEOUT)


def published_releases() -> Iterator[object]:
    for page in count(1):
        try:
            with open_release_url(f"{RELEASES_API}?per_page=30&page={page}", frozenset({"api.github.com"}),
                                  metadata=True) as response:
                body = response.read(MAX_METADATA_BYTES + 1)
            if len(body) > MAX_METADATA_BYTES:
                raise UpdateError("GitHub returned too much release metadata.")
            releases = json.loads(body)
        except HTTPError as error:
            if error.code == 429 or error.headers.get("X-RateLimit-Remaining") == "0":
                raise UpdateError("GitHub's request limit was reached. Try again later.") from None
            raise UpdateError("GitHub could not list the project's releases.") from None
        except (OSError, HTTPException):
            raise UpdateError("Could not reach GitHub. Check your internet connection and try again.") from None
        except (ValueError, RecursionError):
            raise UpdateError("GitHub returned unreadable release information.") from None
        if not isinstance(releases, list):
            raise UpdateError("GitHub returned unreadable release information.")
        yield from releases
        if len(releases) < 30:
            return


def check_for_update(current: str = __version__, *, edition: str = "classic") -> UpdateRelease | None:
    return select_update(published_releases(), current, edition=edition)


def portable_executable() -> Path | None:
    if os.name != "nt" or not getattr(sys, "frozen", False):
        return None
    executable = Path(sys.executable).resolve()
    return executable if executable.suffix.lower() == ".exe" else None


def require_x64_executable(path: Path) -> None:
    with path.open("rb") as file:
        header = file.read(64)
        if len(header) == 64 and header[:2] == b"MZ":
            file.seek(int.from_bytes(header[60:64], "little"))
            if file.read(6) == b"PE\x00\x00\x64\x86":
                return
    raise UpdateError("The download is not a Windows x64 executable.")


def stream_executable(release: UpdateRelease, path: Path, progress: Callable[[int], None], cancelled: Event) -> None:
    digest = sha256()
    received = 0
    try:
        response = open_release_url(release.download_url, DOWNLOAD_HOSTS)
    except (OSError, HTTPException):
        raise UpdateError("Could not start the download from GitHub. Try again.") from None
    with response, path.open("xb") as file:
        while not cancelled.is_set():
            try:
                block = response.read(BLOCK_SIZE)
            except (OSError, HTTPException):
                raise UpdateError("The download was interrupted. Try again.") from None
            if not block:
                break
            received += len(block)
            if received > release.size:
                raise UpdateError("The download exceeded the size reported by GitHub.")
            digest.update(block)
            file.write(block)
            progress(received)
        if cancelled.is_set():
            raise UpdateCancelled()
    if received != release.size or digest.hexdigest() != release.digest:
        raise UpdateError("The download did not match GitHub's size or SHA-256. Try again.")
    require_x64_executable(path)


def clean_stage(stage: Path) -> None:
    """Remove only files created for this update."""
    for name in (HELPER, PAYLOAD, STARTED, RESTORE):
        (stage / name).unlink(missing_ok=True)
    stage.rmdir()


def discard_stage(stage: Path) -> None:
    try:
        clean_stage(stage)
    except OSError:
        pass


def prepare_update(release: UpdateRelease, target: Path, progress: Callable[[int], None], cancelled: Event) -> Path:
    if cancelled.is_set():
        raise UpdateCancelled()
    # Keep the payload on the target volume so the final change can be atomic.
    stage = Path(tempfile.mkdtemp(prefix=STAGE_PREFIX, dir=target.parent))
    try:
        stream_executable(release, stage / PAYLOAD, progress, cancelled)
        shutil.copyfile(target, stage / HELPER)
        if cancelled.is_set():
            raise UpdateCancelled()
        return stage
    except (OSError, UpdateError, UpdateCancelled):
        discard_stage(stage)
        raise


def start_installation(stage: Path, target: Path, release: UpdateRelease) -> None:
    env = {**os.environ, "PYINSTALLER_RESET_ENVIRONMENT": "1"}
    subprocess.Popen([str(stage / HELPER), APPLY_UPDATE, target.name, str(os.getpid()), release.digest],
                     cwd=target.parent, env=env)


def checksum(path: Path) -> str:
    with path.open("rb") as file:
        return file_digest(file, "sha256").hexdigest()


def wait_for_exit(pid: int, timeout_ms: int) -> bool:
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    open_process = kernel.OpenProcess
    open_process.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    open_process.restype = wintypes.HANDLE
    wait = kernel.WaitForSingleObject
    wait.argtypes = (wintypes.HANDLE, wintypes.DWORD)
    wait.restype = wintypes.DWORD
    close_handle = kernel.CloseHandle
    close_handle.argtypes = (wintypes.HANDLE,)
    handle = open_process(0x00100000, False, pid)  # SYNCHRONIZE
    if not handle:
        # ERROR_INVALID_PARAMETER is returned when the PID has already exited.
        return ctypes.get_last_error() == 87
    try:
        return wait(handle, timeout_ms) == 0
    finally:
        close_handle(handle)


def replace_executable(payload: Path, target: Path) -> None:
    deadline = time.monotonic() + 8
    while True:
        try:
            os.replace(payload, target)
            return
        except PermissionError:
            # The frozen app's outer process or the antivirus may still hold the file.
            if time.monotonic() >= deadline:
                raise UpdateError("Windows still has the executable open or the folder is read-only.") from None
            time.sleep(0.2)


def install_and_restart(stage: Path, target: Path, digest: str) -> None:
    payload = stage / PAYLOAD
    if checksum(target) != checksum(stage / HELPER):
        raise UpdateError("The installed executable changed while this update was downloading.")
    if checksum(payload) != digest:
        raise UpdateError("The verified download changed before installation.")
    replace_executable(payload, target)
    env = {**os.environ, "PYINSTALLER_RESET_ENVIRONMENT": "1", STAGE_ENV: stage.name,
           HELPER_PID_ENV: str(os.getpid())}
    try:
        program = subprocess.Popen([str(target)], cwd=target.parent, env=env)
        deadline = time.monotonic() + 40
        while program.poll() is None and not (stage / STARTED).is_file() and time.monotonic() < deadline:
            time.sleep(0.15)
        if (stage / STARTED).is_file() or program.poll() is None:
            return
    except OSError:
        pass
    try:
        shutil.copyfile(stage / HELPER, stage / RESTORE)
        replace_executable(stage / RESTORE, target)
    except (OSError, UpdateError):
        raise UpdateError(f"The new version did not start. The previous EXE is available in:\n{stage}") from None
    raise UpdateError("The new version did not start. The previous executable was restored.")


def apply_update_command(arguments: list[str]) -> int:
    executable = portable_executable()
    if (executable is None or executable.name != HELPER or not STAGE_NAME.fullmatch(executable.parent.name)
            or len(arguments) != 3):
        return 2
    name, pid, digest = arguments
    if (not re.fullmatch(r'[^/\\:*?"<>|]+\.exe', name, re.IGNORECASE) or not pid.isascii()
            or not pid.isdecimal() or len(pid) > 10 or not 0 < int(pid) <= 0xFFFFFFFF
            or not DIGEST_PATTERN.fullmatch(digest)):
        return 2
    stage = executable.parent
    target = stage.parent / name
    try:
        if not wait_for_exit(int(pid), 45_000):
            raise UpdateError("The app did not close in time. Close any other copies and retry the update.")
        with FileLock(str(target) + ".finder-update-lock", timeout=1):
            install_and_restart(stage, target, digest)
    except UpdateError as error:
        ctypes.windll.user32.MessageBoxW(None, str(error), "Minecraft Server Finder Update", 0x10)
        return 1
    except (OSError, Timeout):
        ctypes.windll.user32.MessageBoxW(None, "Could not install the update. Check the app folder and try again.",
                                        "Minecraft Server Finder Update", 0x10)
        return 1
    return 0


def cleanup_after_restart(stage: Path, pid: int) -> None:
    if wait_for_exit(pid, 45_000):
        # The updater has its own one-file bootloader, which can remain briefly after its Python process.
        for _ in range(40):
            try:
                clean_stage(stage)
                return
            except PermissionError:
                time.sleep(0.2)
            except OSError:
                return


def acknowledge_restart() -> None:
    stage_name = os.environ.pop(STAGE_ENV, "")
    raw_pid = os.environ.pop(HELPER_PID_ENV, "")
    target = portable_executable()
    if not target or not STAGE_NAME.fullmatch(stage_name) or not re.fullmatch(r"[0-9]{1,10}", raw_pid):
        return
    pid = int(raw_pid)
    stage = target.parent / stage_name
    try:
        if (not 0 < pid <= 0xFFFFFFFF or stage.resolve().parent != target.parent or
                not (stage / HELPER).is_file()):
            return
        (stage / STARTED).touch(exist_ok=False)
    except (OSError, RuntimeError):
        return
    Thread(target=cleanup_after_restart, args=(stage, pid), daemon=True).start()
