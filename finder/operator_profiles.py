"""Remember server addresses and protect SSH credentials with Windows DPAPI."""

from base64 import b64decode, b64encode
import ctypes
from ctypes import wintypes
from dataclasses import dataclass, field, replace
from hashlib import sha256
import json
from pathlib import Path
import sys

from filelock import FileLock, Timeout as LockTimeout

from .operator_ssh import SSHLogin
from .storage import atomic_text


class ProfileError(ValueError):
    pass


SSH_CREDENTIAL = "ssh:"


class DataBlob(ctypes.Structure):
    _fields_ = (("size", wintypes.DWORD), ("data", ctypes.POINTER(ctypes.c_ubyte)))


def windows_protect(data: bytes, entropy: bytes, *, encrypt: bool) -> bytes:
    if sys.platform != "win32":
        raise ProfileError("Remembering passwords requires Windows.")
    crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    transform = crypt32.CryptProtectData if encrypt else crypt32.CryptUnprotectData
    transform.argtypes = (
        ctypes.POINTER(DataBlob), ctypes.c_void_p, ctypes.POINTER(DataBlob),
        ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(DataBlob),
    )
    transform.restype = wintypes.BOOL
    kernel32.LocalFree.argtypes = (ctypes.c_void_p,)
    kernel32.LocalFree.restype = ctypes.c_void_p
    source = (ctypes.c_ubyte * len(data)).from_buffer_copy(data)
    context = (ctypes.c_ubyte * len(entropy)).from_buffer_copy(entropy)
    output = DataBlob()
    try:
        if not transform(DataBlob(len(source), source), None, DataBlob(len(context), context),
                         None, None, 0x1, ctypes.byref(output)):
            raise ctypes.WinError(ctypes.get_last_error())
        return ctypes.string_at(output.data, output.size)
    finally:
        ctypes.memset(source, 0, len(source))
        if output.data:
            ctypes.memset(output.data, 0, output.size)
            kernel32.LocalFree(output.data)


@dataclass(frozen=True, slots=True)
class ServerProfile:
    login: SSHLogin
    protected: str = field(default="", repr=False)

    @property
    def address(self) -> tuple[str, int, str, int]:
        login = self.login
        return login.host, login.port, login.username, login.bridge_port

    def matches_ssh(self, login: SSHLogin) -> bool:
        saved = self.login
        return (saved.host, saved.port, saved.username, saved.method, saved.key_file) == (
            login.host, login.port, login.username, login.method, login.key_file,
        )

    @property
    def label(self) -> str:
        login = self.login
        bridge = f" · Bridge {login.bridge_port}" if login.bridge_port != 8765 else ""
        return f"{login.username}@{login.host_key_name}{bridge}"

    def entropy(self) -> bytes:
        login = self.login
        context = json.dumps((*self.address, login.method, login.key_file), ensure_ascii=False).encode("utf-8")
        return sha256(b"Minecraft Server Finder operator profile\0" + context).digest()

    def recover_ssh(self) -> str:
        try:
            current = self.protected.startswith(SSH_CREDENTIAL)
            encoded = self.protected.removeprefix(SSH_CREDENTIAL)
            data = windows_protect(b64decode(encoded, validate=True), self.entropy(), encrypt=False)
            saved = json.loads(data)
            if not current:
                if not isinstance(saved, list) or len(saved) != 2:
                    raise ValueError
                saved = saved[1]
            if not isinstance(saved, str):
                raise ValueError
            return saved
        except (ValueError, OSError, TypeError):
            raise ProfileError("Windows couldn't unlock the saved SSH credential. Enter it again.") from None

    def protect_ssh(self, secret: str) -> "ServerProfile":
        if not secret:
            return replace(self, protected="")
        try:
            data = json.dumps(secret, ensure_ascii=False).encode("utf-8")
            protected = windows_protect(data, self.entropy(), encrypt=True)
        except (ValueError, OSError):
            raise ProfileError("Windows couldn't protect the SSH credential.") from None
        return replace(self, protected=SSH_CREDENTIAL + b64encode(protected).decode("ascii"))

    def fields(self) -> dict:
        login = self.login
        return {"host": login.host, "port": login.port, "username": login.username, "bridge_port": login.bridge_port,
                "method": login.method, "key_file": login.key_file, "protected": self.protected}


def load_profiles(path: Path) -> tuple[ServerProfile, ...]:
    try:
        with path.open(encoding="utf-8") as file:
            raw = json.load(file)
    except FileNotFoundError:
        return ()
    except (OSError, ValueError, RecursionError):
        raise ProfileError("Saved servers couldn't be read.") from None
    entries: dict[tuple[str, int, str, int], ServerProfile] = {}
    try:
        if not isinstance(raw, list):
            raise ValueError
        for row in raw:
            login = SSHLogin.parse(row["host"], str(row["port"]), row["username"], str(row["bridge_port"]),
                                   row["method"], row["key_file"], "", require_secret=False)
            protected = row.get("protected", "")
            if not isinstance(protected, str):
                raise ValueError
            profile = ServerProfile(login, protected)
            entries.setdefault(profile.address, profile)
        return tuple(entries.values())
    except (KeyError, ValueError, TypeError, AttributeError):
        raise ProfileError("Saved server settings are invalid.") from None


def write_profiles(path: Path, entries: tuple[ServerProfile, ...]) -> None:
    with atomic_text(path, "utf-8", None) as file:
        json.dump([entry.fields() for entry in entries], file, ensure_ascii=False, indent=2)
        file.write("\n")


def migrate_profiles(path: Path) -> tuple[ServerProfile, ...]:
    entries = load_profiles(path)
    if sys.platform != "win32" or all(not p.protected or p.protected.startswith(SSH_CREDENTIAL) for p in entries):
        return entries
    try:
        with FileLock(str(path) + ".lock", timeout=1):
            migrated = []
            for profile in load_profiles(path):
                if profile.protected and not profile.protected.startswith(SSH_CREDENTIAL):
                    try:
                        profile = profile.protect_ssh(profile.recover_ssh())
                    except ProfileError:
                        profile = replace(profile, protected="")
                migrated.append(profile)
            entries = tuple(migrated)
            write_profiles(path, entries)
            return entries
    except (OSError, LockTimeout):
        raise ProfileError("Saved credentials couldn't be migrated. Close other Finder windows and retry.") from None


def update_profiles(path: Path, profile: ServerProfile, *, forget: bool = False) -> tuple[ServerProfile, ...]:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with FileLock(str(path) + ".lock", timeout=1):
            remaining = tuple(entry for entry in load_profiles(path) if entry.address != profile.address)
            entries = remaining if forget else (profile, *remaining)
            write_profiles(path, entries)
            return entries
    except (OSError, LockTimeout):
        raise ProfileError("Saved servers couldn't be updated.") from None


def save_profile(path: Path, login: SSHLogin) -> tuple[ServerProfile, ...]:
    profile = ServerProfile(replace(login, secret=""))
    if sys.platform == "win32":
        profile = profile.protect_ssh(login.secret)
    return update_profiles(path, profile)
