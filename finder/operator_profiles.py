"""Remember server addresses and optionally protect credentials with Windows DPAPI."""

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

    @property
    def label(self) -> str:
        login = self.login
        bridge = f" · Bridge {login.bridge_port}" if login.bridge_port != 8765 else ""
        return f"{login.username}@{login.host_key_name}{bridge}"

    def entropy(self) -> bytes:
        login = self.login
        context = json.dumps((*self.address, login.method, login.key_file), ensure_ascii=False).encode("utf-8")
        return sha256(b"Minecraft Server Finder operator profile\0" + context).digest()

    def recover(self) -> tuple[str, str]:
        try:
            data = windows_protect(b64decode(self.protected, validate=True), self.entropy(), encrypt=False)
            operator, ssh = json.loads(data)
            if not isinstance(operator, str) or not isinstance(ssh, str):
                raise ValueError
            return operator, ssh
        except (ValueError, OSError, TypeError):
            raise ProfileError("Windows couldn't unlock the saved passwords. Enter them again.") from None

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


def update_profiles(path: Path, profile: ServerProfile, *, forget: bool = False) -> tuple[ServerProfile, ...]:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with FileLock(str(path) + ".lock", timeout=1):
            remaining = tuple(entry for entry in load_profiles(path) if entry.address != profile.address)
            entries = remaining if forget else (profile, *remaining)
            with atomic_text(path, "utf-8", None) as file:
                json.dump([entry.fields() for entry in entries], file, ensure_ascii=False, indent=2)
                file.write("\n")
            return entries
    except (OSError, LockTimeout):
        raise ProfileError("Saved servers couldn't be updated.") from None


def save_profile(path: Path, login: SSHLogin, password: str, remember: bool) -> tuple[ServerProfile, ...]:
    profile = ServerProfile(replace(login, secret=""))
    if remember:
        try:
            data = json.dumps((password, login.secret), ensure_ascii=False).encode("utf-8")
            protected = windows_protect(data, profile.entropy(), encrypt=True)
            profile = replace(profile, protected=b64encode(protected).decode("ascii"))
        except (ValueError, OSError):
            raise ProfileError("Windows couldn't protect the passwords.") from None
    return update_profiles(path, profile)
