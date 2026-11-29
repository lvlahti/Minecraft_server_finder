"""Add status results to the user's Minecraft client on Windows."""

from dataclasses import dataclass
from io import BytesIO
from ipaddress import IPv4Address
import json
import os
from pathlib import Path
from struct import error as StructError
import subprocess
from tempfile import NamedTemporaryFile

from msal_extensions import CrossPlatLock
from pynbt import NBTFile, TAG_Compound, TAG_List, TAG_String

from .models import DEFAULT_JAVA_PORT, ServerStatus

STORE_LAUNCHER = "Microsoft.4297127D64EC6_8wekyb3d8bbwe!Minecraft"
MAX_SERVER_FILE_BYTES = 16 * 1024 * 1024


class MinecraftImportError(Exception):
    """A message to display when the client or server list is unavailable."""


@dataclass(frozen=True, slots=True)
class Launcher:
    name: str
    target: str


def default_game_directory() -> Path:
    roaming = Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming")
    return roaming / ".minecraft"


def installed_launchers() -> list[Launcher]:
    if os.name != "nt":
        return []
    query = (
        "[Console]::OutputEncoding = [Text.Encoding]::UTF8; "
        "ConvertTo-Json -Compress -InputObject @(Get-StartApps | "
        f"Where-Object {{ $_.AppID -eq '{STORE_LAUNCHER}' -or $_.Name -in @('Minecraft Launcher', 'TLauncher') }} | "
        "Select-Object Name, AppID)"
    )
    try:
        powershell = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32/WindowsPowerShell/v1.0/powershell.exe"
        result = subprocess.run([str(powershell), "-NoProfile", "-NonInteractive", "-Command", query],
                                capture_output=True, encoding="utf-8-sig", check=True, timeout=8,
                                creationflags=subprocess.CREATE_NO_WINDOW)
        apps = json.loads(result.stdout)
    except (OSError, ValueError, subprocess.SubprocessError):
        apps = []
    launchers: dict[str, Launcher] = {}
    for app in apps:
        target = app["AppID"]
        if target == STORE_LAUNCHER:
            launchers["Minecraft Launcher"] = Launcher("Minecraft Launcher", rf"shell:AppsFolder\{target}")
        elif (path := Path(target)).is_absolute() and path.suffix.casefold() == ".exe" and path.is_file():
            launchers.setdefault(app["Name"], Launcher(app["Name"], str(path)))
    for key in ("ProgramFiles(x86)", "ProgramFiles"):
        if "Minecraft Launcher" not in launchers and (programs := os.environ.get(key)):
            legacy = Path(programs) / "Minecraft Launcher" / "MinecraftLauncher.exe"
            if legacy.is_file():
                launchers["Minecraft Launcher"] = Launcher("Minecraft Launcher", str(legacy))
    tlauncher = default_game_directory() / "TLauncher.exe"
    if "TLauncher" not in launchers and tlauncher.is_file():
        launchers["TLauncher"] = Launcher("TLauncher", str(tlauncher))
    return sorted(launchers.values(), key=lambda launcher: launcher.name)


def open_launcher(launcher: Launcher) -> None:
    os.startfile(launcher.target)


def bedrock_link(server: ServerStatus) -> str:
    address = scanned_address(server)
    return f"minecraft://?addExternalServer={address}|{address}"


def open_bedrock(server: ServerStatus) -> None:
    os.startfile(bedrock_link(server))


def scanned_address(server: ServerStatus) -> str:
    if not 1 <= server.port <= 65535:
        raise ValueError("Invalid server port.")
    return f"{IPv4Address(server.ip)}:{server.port}"


class ServerListInput(BytesIO):
    def read(self, size: int = -1) -> bytes:
        # Reject invalid lengths before the parser can read or allocate an array.
        if not 0 <= size <= self.getbuffer().nbytes - self.tell():
            raise ValueError("Invalid NBT length.")
        return super().read(size)


def read_server_file(path: Path) -> bytes | None:
    try:
        with path.open("rb") as stream:
            data = stream.read(MAX_SERVER_FILE_BYTES + 1)
    except FileNotFoundError:
        return None
    if len(data) > MAX_SERVER_FILE_BYTES:
        raise MinecraftImportError("Java's server list is too large to edit safely.")
    return data


def write_server_file(path: Path, data: bytes) -> None:
    staged = None
    try:
        with NamedTemporaryFile(dir=path.parent, prefix=f".{path.name}-", delete=False) as stream:
            staged = Path(stream.name)
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        staged.replace(path)
    finally:
        if staged is not None:
            staged.unlink(missing_ok=True)


def add_java_servers(directory: Path, servers: tuple[ServerStatus, ...]) -> int:
    selected = dict.fromkeys(scanned_address(server) for server in servers)
    path = directory / "servers.dat"
    with CrossPlatLock(str(path) + ".finder-lock"):
        original = read_server_file(path)
        try:
            source = ServerListInput(original or b"")
            document = NBTFile(source) if original is not None else NBTFile()
            entries = document.get("servers")
            if source.tell() != len(original or b"") or (entries is not None and (
                not isinstance(entries, TAG_List) or (entries and entries.type_ is not TAG_Compound)
            )):
                raise ValueError("Invalid Java server list.")
            if not entries:
                entries = document["servers"] = TAG_List(TAG_Compound)

            existing = set()
            for entry in entries:
                ip = entry.get("ip")
                if isinstance(ip, TAG_String):
                    address = ip.value.strip()
                    existing.add(address if ":" in address else f"{address}:{DEFAULT_JAVA_PORT}")
            missing = [address for address in selected if address not in existing]
            if not missing:
                return 0
            for address in missing:
                entries.append(TAG_Compound({"name": TAG_String(address), "ip": TAG_String(address)}))
            updated = BytesIO()
            document.save(updated)
        except (OSError, ValueError, TypeError, IndexError, OverflowError, RecursionError, StructError) as error:
            raise MinecraftImportError("Could not read the Java server list. Check the selected game folder.") from error

        if read_server_file(path) != original:
            raise MinecraftImportError("The server list changed. Close Java Edition and try again.")
        data = updated.getvalue()
        if len(data) > MAX_SERVER_FILE_BYTES:
            raise MinecraftImportError("Java's server list would be too large to save safely.")
        if original is not None:
            write_server_file(directory / "servers.dat.finder-backup", original)
        write_server_file(path, data)
        return len(missing)
