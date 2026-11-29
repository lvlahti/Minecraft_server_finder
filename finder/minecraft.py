"""Work with Java multiplayer lists and the Bedrock add-server link."""

from collections.abc import Callable
from dataclasses import dataclass, field
from io import BytesIO
from ipaddress import IPv4Address, IPv6Address
import os
from pathlib import Path
import re
from struct import error as StructError
from tempfile import NamedTemporaryFile

from filelock import FileLock, Timeout
from pynbt import NBTFile, TAG_Byte, TAG_Compound, TAG_List, TAG_String

from .models import DEFAULT_JAVA_PORT, ServerStatus

MAX_SERVER_FILE_BYTES = 16 * 1024 * 1024


class MinecraftImportError(Exception):
    """A message to display when the client or server list is unavailable."""


@dataclass(frozen=True, slots=True)
class SavedServer:
    index: int
    name: str
    address: str
    port: int | None
    packs: str


@dataclass(frozen=True, slots=True)
class JavaServerList:
    path: Path
    contents: bytes | None = field(repr=False)
    servers: tuple[SavedServer, ...]


def default_game_directory() -> Path:
    roaming = Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming")
    return roaming / ".minecraft"


def bedrock_link(server: ServerStatus) -> str:
    address = scanned_address(server)
    return f"minecraft://?addExternalServer={address}|{address}"


def open_bedrock(server: ServerStatus) -> None:
    os.startfile(bedrock_link(server))


def scanned_address(server: ServerStatus) -> str:
    if not 1 <= server.port <= 65535:
        raise ValueError("Invalid server port.")
    return f"{IPv4Address(server.ip)}:{server.port}"


def java_address(value: str) -> tuple[str, int]:
    """Read an address with an optional port, without resolving hostnames."""
    if value.startswith("["):
        host, bracket, suffix = value[1:].partition("]")
        if not bracket or (suffix and not suffix.startswith(":")):
            raise ValueError("Invalid IPv6 address.")
        host = str(IPv6Address(host))
        colon, port = suffix[:1], suffix[1:]
    elif value.count(":") > 1:
        return str(IPv6Address(value)), DEFAULT_JAVA_PORT
    else:
        host, colon, port = value.partition(":")
        host = host.encode("idna").decode("ascii").lower()
        if not re.fullmatch(r"[a-z0-9_.-]+", host) or not host.strip("."):
            raise ValueError("Invalid server address.")
    if colon:
        if not re.fullmatch(r"[0-9]{1,5}", port) or not 1 <= int(port) <= 65535:
            raise ValueError("Port must be between 1 and 65535.")
        return host, int(port)
    return host, DEFAULT_JAVA_PORT


class ServerListInput(BytesIO):
    def read(self, size: int = -1) -> bytes:
        if not 0 <= size <= self.getbuffer().nbytes - self.tell():
            raise ValueError("Invalid NBT length.")
        return super().read(size)


def server_file(directory: Path) -> Path:
    if not directory.is_absolute() or not directory.is_dir():
        raise MinecraftImportError("Choose the Java game folder used by your launcher.")
    return (directory / "servers.dat").resolve()


def read_server_file(path: Path) -> bytes | None:
    try:
        with path.open("rb") as stream:
            data = stream.read(MAX_SERVER_FILE_BYTES + 1)
    except FileNotFoundError:
        return None
    if len(data) > MAX_SERVER_FILE_BYTES:
        raise MinecraftImportError("Java's server list is too large to edit safely.")
    return data


def parse_server_file(contents: bytes | None) -> tuple[NBTFile, TAG_List]:
    try:
        source = ServerListInput(contents or b"")
        document = NBTFile(source) if contents is not None else NBTFile()
        entries = document.get("servers")
        if source.tell() != len(contents or b"") or (entries is not None and (
            not isinstance(entries, TAG_List) or (entries and entries.type_ is not TAG_Compound)
        )):
            raise ValueError("Invalid Java server list.")
        if not entries:
            entries = document["servers"] = TAG_List(TAG_Compound)
    except (OSError, ValueError, TypeError, IndexError, OverflowError, RecursionError, StructError) as error:
        raise MinecraftImportError("Could not read the Java server list. Check the selected game folder.") from error
    return document, entries


def saved_rows(entries: TAG_List) -> tuple[SavedServer, ...]:
    rows = []
    for index, entry in enumerate(entries):
        if hidden(entry):
            continue
        name = saved_text(entry, "name")
        address = saved_text(entry, "ip")
        try:
            _, port = java_address(address)
        except ValueError:
            port = None
        setting = entry.get("acceptTextures")
        packs = ("Enabled" if setting.value else "Disabled") if isinstance(setting, TAG_Byte) else "Prompt"
        rows.append(SavedServer(index, name, address, port, packs))
    return tuple(rows)


def hidden(entry: TAG_Compound) -> bool:
    flag = entry.get("hidden")
    return isinstance(flag, TAG_Byte) and bool(flag.value)


def saved_text(entry: TAG_Compound, key: str) -> str:
    tag = entry.get(key)
    return tag.value if isinstance(tag, TAG_String) else ""


def load_java_servers(directory: Path) -> JavaServerList:
    path = server_file(directory)
    contents = read_server_file(path)
    _, entries = parse_server_file(contents)
    return JavaServerList(path, contents, saved_rows(entries))


def write_server_file(path: Path, data: bytes, verify: Callable[[], None] | None = None) -> None:
    staged = None
    try:
        with NamedTemporaryFile(dir=path.parent, prefix=f".{path.name}-", delete=False) as stream:
            staged = Path(stream.name)
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        if verify is not None:
            verify()
        staged.replace(path)
    finally:
        if staged is not None:
            staged.unlink(missing_ok=True)


def save_java_server_file(path: Path, original: bytes | None, document: NBTFile) -> bytes:
    output = BytesIO()
    try:
        document.save(output)
    except (TypeError, ValueError, StructError, OverflowError, RecursionError) as error:
        raise MinecraftImportError("The updated server list could not be saved. Check the server details.") from error
    data = output.getvalue()
    if len(data) > MAX_SERVER_FILE_BYTES:
        raise MinecraftImportError("Java's server list would be too large to save safely.")

    def verify() -> None:
        if read_server_file(path) != original:
            raise MinecraftImportError("The server list changed. Reload it and try again.")

    try:
        with FileLock(str(path) + ".finder-lock", timeout=2):
            verify()
            if original is not None:
                write_server_file(path.with_name(path.name + ".finder-backup"), original)
            write_server_file(path, data, verify)
    except Timeout as error:
        raise MinecraftImportError("Another Finder window is saving this list. Try again.") from error
    return data


def add_java_servers(directory: Path, servers: tuple[ServerStatus, ...]) -> int:
    selected = dict.fromkeys(scanned_address(server) for server in servers)
    path = server_file(directory)
    original = read_server_file(path)
    document, entries = parse_server_file(original)
    visible = set()
    hidden_entries = {}
    for entry in entries:
        try:
            endpoint = java_address(saved_text(entry, "ip").strip())
        except ValueError:
            continue
        if hidden(entry):
            hidden_entries.setdefault(endpoint, entry)
        else:
            visible.add(endpoint)
    added = 0
    for address in selected:
        endpoint = java_address(address)
        if endpoint in visible:
            continue
        if (previous := hidden_entries.get(endpoint)) is not None:
            previous.pop("hidden")
        else:
            entries.append(TAG_Compound({"name": TAG_String(address), "ip": TAG_String(address)}))
        added += 1
    if added:
        save_java_server_file(path, original, document)
    return added


def edit_java_server(servers: JavaServerList, index: int, name: str, address: str) -> JavaServerList:
    row = next((server for server in servers.servers if server.index == index), None)
    if row is None:
        raise MinecraftImportError("Select one saved server to edit.")
    name = name.strip()
    if address != row.address:
        address = address.strip()
    if (name, address) == (row.name, row.address):
        return servers
    if not name:
        raise MinecraftImportError("Enter a server name.")
    if address != row.address:
        try:
            java_address(address)
        except ValueError as error:
            raise MinecraftImportError("Enter a hostname or IP address with an optional port (1–65535).") from error
    document, entries = parse_server_file(servers.contents)
    entries[index]["name"] = TAG_String(name)
    entries[index]["ip"] = TAG_String(address)
    data = save_java_server_file(servers.path, servers.contents, document)
    return JavaServerList(servers.path, data, saved_rows(entries))


def remove_java_servers(servers: JavaServerList, indexes: tuple[int, ...]) -> JavaServerList:
    selected = set(indexes)
    if not selected or not selected.issubset({row.index for row in servers.servers}):
        raise MinecraftImportError("Select saved servers to remove.")
    document, entries = parse_server_file(servers.contents)
    for index in sorted(selected, reverse=True):
        del entries[index]
    data = save_java_server_file(servers.path, servers.contents, document)
    return JavaServerList(servers.path, data, saved_rows(entries))
