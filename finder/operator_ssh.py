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


class SSHHostKeyNeeded(SSHError):
    def __init__(self, host: str, key: paramiko.PKey) -> None:
        super().__init__("Confirm the SSH server's host key before signing in.")
        self.host = host
        self.key = key
        digest = base64.b64encode(sha256(key.asbytes()).digest()).decode("ascii").rstrip("=")
        self.fingerprint = f"SHA256:{digest}"


@dataclass(frozen=True, slots=True)
class SSHLogin:
    host: str = ""
    port: int = 22
    username: str = ""
    bridge_port: int = 8765
    method: str = PASSWORD
    key_file: str = ""
    secret: str = field(default="", repr=False)

    @classmethod
    def parse(cls, host: str, port: str, username: str, bridge_port: str,
              method: str, key_file: str, secret: str) -> "SSHLogin":
        host = host.strip()
        try:
            host = str(ip_address(host.removeprefix("[").removesuffix("]")))
        except ValueError:
            try:
                host = host.encode("idna").decode("ascii").lower().rstrip(".")
            except UnicodeError:
                host = ""
            if len(host) > 253 or not all(DNS_LABEL.fullmatch(part) for part in host.split(".")):
                raise SSHError("Enter the SSH hostname or IP. Use the separate field for the port.") from None
        username = username.strip()
        if not username or any(char.isspace() or not char.isprintable() for char in username):
            raise SSHError("Enter your SSH username.")
        if method not in AUTH_METHODS:
            raise SSHError("Choose an SSH authentication method.")
        if method == PASSWORD and not secret:
            raise SSHError("Enter your SSH password.")
        if method == PRIVATE_KEY and not key_file.strip():
            raise SSHError("Choose your SSH private key file.")
        return cls(host, bounded_int(port, "SSH port", 1, 65535), username,
                   bounded_int(bridge_port, "Bridge port", 1, 65535), method,
                   key_file.strip() if method == PRIVATE_KEY else "", secret if method != SSH_AGENT else "")


class ConfirmHostKey(paramiko.MissingHostKeyPolicy):
    def __init__(self, path: Path, approval: SSHHostKeyNeeded | None) -> None:
        self.path = path
        self.approval = approval

    def missing_host_key(self, _client: paramiko.SSHClient, hostname: str, key: paramiko.PKey) -> None:
        if self.approval is None:
            raise SSHHostKeyNeeded(hostname, key)
        if self.approval.host != hostname or self.approval.key != key:
            raise SSHError("The SSH host key changed before sign-in. Check its fingerprint.")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with FileLock(str(self.path) + ".lock", timeout=2):
            saved = paramiko.HostKeys()
            previous = ""
            if self.path.is_file():
                saved.load(str(self.path))
                previous = self.path.read_text(encoding="utf-8")
            if hostname in saved:
                if not saved.check(hostname, key):
                    raise SSHError("The saved SSH host key has changed. Check its fingerprint.")
                return
            with atomic_text(self.path, "utf-8", None) as out:
                if previous:
                    out.write(previous.rstrip("\n") + "\n")
                out.write(f"{hostname} {key.get_name()} {key.get_base64()}\n")


class SSHBridge:
    def __init__(self, client: paramiko.SSHClient, login: SSHLogin) -> None:
        self.client = client
        self.host = login.host
        self.bridge_port = login.bridge_port

    @classmethod
    def open(cls, login: SSHLogin, trust_file: Path, approval: SSHHostKeyNeeded | None = None) -> "SSHBridge":
        client = paramiko.SSHClient()
        ready = False
        try:
            client.load_system_host_keys()
            if trust_file.is_file():
                client.load_host_keys(str(trust_file))
            client.set_missing_host_key_policy(ConfirmHostKey(trust_file, approval))
            use_agent = login.method == SSH_AGENT
            client.connect(
                login.host, port=login.port, username=login.username,
                password=login.secret if login.method == PASSWORD else None,
                passphrase=(login.secret or None) if login.method == PRIVATE_KEY else None,
                key_filename=str(Path(login.key_file).expanduser()) if login.method == PRIVATE_KEY else None,
                look_for_keys=use_agent, allow_agent=use_agent,
                timeout=8, banner_timeout=8, auth_timeout=12, channel_timeout=REQUEST_TIMEOUT,
            )
            ready = True
            return cls(client, login)
        except paramiko.BadHostKeyException:
            raise SSHError("The saved SSH host key has changed. Check its fingerprint.") from None
        except paramiko.PasswordRequiredException:
            raise SSHError("Enter the passphrase for your SSH private key.") from None
        except paramiko.AuthenticationException:
            raise SSHError("SSH sign-in failed. Check the username and authentication method.") from None
        except LockTimeout:
            raise SSHError("The SSH host key store is busy. Try again.") from None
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
            raise SSHError("The SSH session closed. Disconnect and connect again.")
        try:
            channel = transport.open_channel(
                "direct-tcpip", ("127.0.0.1", self.bridge_port), ("127.0.0.1", 0), timeout=REQUEST_TIMEOUT,
            )
        except (paramiko.SSHException, OSError):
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
                    body = response.read(limit + 1) if response.status == 200 else b""
                    return response.status, response.headers.get_content_type(), body
            except TimeoutError:
                raise SSHError("The bridge did not respond in time over SSH.") from None
            except (HTTPException, OSError, paramiko.SSHException):
                raise SSHError("The bridge could not send a valid reply over SSH.") from None
            finally:
                timer.cancel()

    def close(self) -> None:
        self.client.close()
