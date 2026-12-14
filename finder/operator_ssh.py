"""Authenticate one SSH server and reach its local Minecraft Finder Bridge."""

from dataclasses import dataclass, field
from hashlib import sha256
from http.client import HTTPException, HTTPResponse
from ipaddress import ip_address
from pathlib import Path
import base64
import re
from threading import Timer

from filelock import FileLock, Timeout as LockTimeout
import paramiko

from .models import bounded_int
from .storage import atomic_text

PASSWORD = "Password"
PRIVATE_KEY = "Private key"
SSH_AGENT = "SSH agent or default keys"
AUTH_METHODS = (PASSWORD, PRIVATE_KEY, SSH_AGENT)
DNS_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")
REQUEST_TIMEOUT = 8


class SSHError(ValueError):
    pass


class SSHSessionLost(SSHError):
    pass


class SSHHostKeyNeeded(SSHError):
    def __init__(self, host: str, key: paramiko.PKey, previous: paramiko.PKey | None = None) -> None:
        super().__init__("The saved SSH host key has changed. Check its fingerprint." if previous is not None
                         else "Confirm the SSH server's host key before signing in.")
        self.host = host
        self.key = key
        self.previous = previous

    @staticmethod
    def fingerprint_for(key: paramiko.PKey) -> str:
        digest = base64.b64encode(sha256(key.asbytes()).digest()).decode("ascii").rstrip("=")
        return f"SHA256:{digest}"

    @property
    def fingerprint(self) -> str:
        return self.fingerprint_for(self.key)


@dataclass(frozen=True, slots=True)
class SSHLogin:
    host: str = ""
    port: int = 22
    username: str = ""
    bridge_port: int = 8765
    method: str = PASSWORD
    key_file: str = ""
    secret: str = field(default="", repr=False)

    @property
    def host_key_name(self) -> str:
        return self.host if self.port == 22 else f"[{self.host}]:{self.port}"

    @classmethod
    def parse(cls, host: str, port: str, username: str, bridge_port: str,
              method: str, key_file: str, secret: str, *, require_secret: bool = True) -> "SSHLogin":
        host = host.strip()
        try:
            host = str(ip_address(host.removeprefix("[").removesuffix("]")))
        except ValueError:
            try:
                host = host.encode("idna").decode("ascii").lower().rstrip(".")
            except UnicodeError:
                host = ""
            if len(host) > 253 or not all(DNS_LABEL.fullmatch(part) for part in host.split(".")):
                raise SSHError("Enter the SSH hostname or IP. Set the SSH port under Advanced.") from None
        username = username.strip()
        if not username or any(char.isspace() or not char.isprintable() for char in username):
            raise SSHError("Enter your SSH username.")
        if method not in AUTH_METHODS:
            raise SSHError("Choose an SSH authentication method.")
        if require_secret and method == PASSWORD and not secret:
            raise SSHError("Enter your SSH password.")
        if method == PRIVATE_KEY and not key_file.strip():
            raise SSHError("Choose your SSH private key file.")
        return cls(host, bounded_int(port, "SSH port", 1, 65535), username,
                   bounded_int(bridge_port, "Bridge port", 1, 65535), method,
                   key_file.strip() if method == PRIVATE_KEY else "", secret if method != SSH_AGENT else "")


class ConfirmHostKey(paramiko.MissingHostKeyPolicy):
    def missing_host_key(self, _client: paramiko.SSHClient, hostname: str, key: paramiko.PKey) -> None:
        raise SSHHostKeyNeeded(hostname, key)


def read_host_keys(path: Path) -> paramiko.HostKeys:
    records = paramiko.HostKeys()
    if path.is_file():
        records.load(str(path))
    return records


def verify_saved_key(keys, approval: SSHHostKeyNeeded) -> None:
    if keys and approval.key not in keys.values() and approval.previous not in keys.values():
        raise SSHError("The saved SSH identity changed while you were confirming it. Reconnect and verify again.")


def remember_host_key(path: Path, approval: SSHHostKeyNeeded) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with FileLock(str(path) + ".lock", timeout=2):
        records = read_host_keys(path)
        verify_saved_key(records.lookup(approval.host), approval)
        with atomic_text(path, "utf-8", None) as out:
            for host, keys in records.items():
                if host == approval.host or (host.startswith("|1|")
                                             and paramiko.HostKeys.hash_host(approval.host, host) == host):
                    continue
                for key in keys.values():
                    out.write(f"{host} {key.get_name()} {key.get_base64()}\n")
            key = approval.key
            out.write(f"{approval.host} {key.get_name()} {key.get_base64()}\n")


class SSHBridge:
    def __init__(self, client: paramiko.SSHClient, login: SSHLogin) -> None:
        self.client = client
        self.host = login.host
        self.bridge_port = login.bridge_port

    @classmethod
    def open(cls, login: SSHLogin, trust_file: Path, approval: SSHHostKeyNeeded | None = None) -> "SSHBridge":
        client = paramiko.SSHClient()
        ready = False
        hostname = login.host_key_name
        try:
            saved = read_host_keys(trust_file).lookup(hostname)
            keys = client.get_host_keys()
            if approval is not None:
                if approval.host != hostname:
                    raise SSHError("The SSH host or port changed. Connect again to verify that server.")
                verify_saved_key(saved, approval)
                keys.add(hostname, approval.key.get_name(), approval.key)
            elif saved:
                for key in saved.values():
                    keys.add(hostname, key.get_name(), key)
            else:
                client.load_system_host_keys()
            client.set_missing_host_key_policy(ConfirmHostKey())
            use_agent = login.method == SSH_AGENT
            client.connect(
                login.host, port=login.port, username=login.username,
                password=login.secret if login.method == PASSWORD else None,
                passphrase=(login.secret or None) if login.method == PRIVATE_KEY else None,
                key_filename=str(Path(login.key_file).expanduser()) if login.method == PRIVATE_KEY else None,
                look_for_keys=use_agent, allow_agent=use_agent,
                timeout=8, banner_timeout=8, auth_timeout=12, channel_timeout=REQUEST_TIMEOUT,
            )
            if approval is not None:
                remember_host_key(trust_file, approval)
            ready = True
            return cls(client, login)
        except paramiko.BadHostKeyException as error:
            if approval is not None:
                raise SSHError("The SSH identity changed during verification. Reconnect and verify again.") from None
            raise SSHHostKeyNeeded(hostname, error.key, error.expected_key) from None
        except paramiko.PasswordRequiredException:
            raise SSHError("Enter the passphrase for your SSH private key.") from None
        except paramiko.AuthenticationException:
            raise SSHError("SSH sign-in failed. Check the username and authentication method.") from None
        except LockTimeout:
            raise SSHError("The SSH host key store is busy. Try again.") from None
        except paramiko.ssh_exception.NoValidConnectionsError:
            raise SSHError(f"Could not reach SSH at {hostname}. Check the SSH port and that the server is online.") from None
        except paramiko.SSHException:
            raise SSHError("Could not establish SSH. Check the host, port, and authentication method.") from None
        except OSError:
            raise SSHError("Could not start SSH. Check the host, port, and selected key file.") from None
        finally:
            if not ready:
                client.close()

    def request(self, method: str, path: str, headers: dict[str, str], body: bytes,
                limit: int) -> tuple[int, str, bytes]:
        transport = self.client.get_transport()
        if transport is None or not transport.is_active():
            raise SSHSessionLost("The SSH session closed.")
        try:
            channel = transport.open_channel(
                "direct-tcpip", ("127.0.0.1", self.bridge_port), ("127.0.0.1", 0), timeout=REQUEST_TIMEOUT,
            )
        except paramiko.ChannelException as error:
            if error.code == 1:
                raise SSHError(
                    f"SSH signed in. Allow local TCP forwarding to 127.0.0.1:{self.bridge_port} for this SSH account."
                ) from None
            if error.code == 2:
                raise SSHError(
                    f"SSH signed in. Start Minecraft Finder Bridge and check its port ({self.bridge_port}) under Advanced."
                ) from None
            raise SSHError(f"SSH signed in, but opening the Bridge tunnel failed (SSH code {error.code}).") from None
        except (paramiko.SSHException, OSError) as error:
            if not transport.is_active() or str(error) == "Timeout opening channel.":
                raise SSHSessionLost("The SSH server stopped responding.") from None
            raise SSHError(
                f"SSH connected, but could not reach Bridge at 127.0.0.1:{self.bridge_port} on the server."
            ) from None
        with channel:
            channel.settimeout(REQUEST_TIMEOUT)
            timer = Timer(REQUEST_TIMEOUT, channel.close)
            timer.daemon = True
            timer.start()
            try:
                request = (
                    f"{method} {path} HTTP/1.1\r\nHost: 127.0.0.1:{self.bridge_port}\r\n"
                    + "".join(f"{name}: {value}\r\n" for name, value in headers.items())
                    + "Connection: close\r\n\r\n"
                )
                channel.sendall(request.encode("ascii") + body)
                with HTTPResponse(channel, method=method) as response:
                    response.begin()
                    content_type = response.headers.get_content_type()
                    if response.status == 200:
                        body = response.read(limit + 1)
                    else:
                        body = response.read(513) if content_type == "application/json" else b""
                    return response.status, content_type, body
            except TimeoutError:
                if not transport.is_active():
                    raise SSHSessionLost("The SSH session closed.") from None
                raise SSHError("The bridge did not respond in time over SSH.") from None
            except (HTTPException, OSError, paramiko.SSHException):
                if not transport.is_active():
                    raise SSHSessionLost("The SSH session closed.") from None
                raise SSHError("The bridge could not send a valid reply over SSH.") from None
            finally:
                timer.cancel()

    def close(self) -> None:
        self.client.close()
