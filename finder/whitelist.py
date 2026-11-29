"""Read the official Java Server Management API for one authorized server."""

import asyncio
from contextlib import suppress
from dataclasses import dataclass, field
from ipaddress import IPv4Address
import re
from threading import Event
from uuid import UUID

import aiohttp

from .models import WhitelistState, bounded_int

ALLOWLIST_SETTING = "minecraft:serversettings/use_allowlist"
ALLOWLIST = "minecraft:allowlist"
PLAYERS = "minecraft:players"


@dataclass(frozen=True, slots=True)
class ManagementTarget:
    address: IPv4Address
    port: int
    secret: str = field(repr=False)
    use_tls: bool = True

    @classmethod
    def parse(cls, ip: str, port: str, secret: str, use_tls: bool) -> "ManagementTarget":
        address = IPv4Address(ip)
        if not use_tls and not address.is_loopback:
            raise ValueError("TLS is required for a remote management connection.")
        if not re.fullmatch(r"[a-zA-Z0-9]{40}", secret):
            raise ValueError("Enter the 40-character management secret from your server configuration.")
        return cls(address, bounded_int(port, "Management port", 1, 65535), secret, use_tls)

    @property
    def url(self) -> str:
        return f"{'wss' if self.use_tls else 'ws'}://{self.address}:{self.port}/"


@dataclass(frozen=True, slots=True)
class WhitelistResult:
    state: WhitelistState
    reason: str


class ManagementError(Exception):
    """Safe to show in the server details."""


async def refuse_redirect(*_args) -> None:
    raise ManagementError("The management endpoint redirected the connection.")


async def rpc_query(ws: aiohttp.ClientWebSocketResponse, request_id: int, method: str) -> object:
    await ws.send_json({"jsonrpc": "2.0", "id": request_id, "method": method})
    while True:
        packet = await ws.receive()
        if packet.type is not aiohttp.WSMsgType.TEXT:
            raise ManagementError("The management endpoint closed or returned an invalid reply.")
        data = packet.json()
        if not isinstance(data, dict) or data.get("jsonrpc") != "2.0":
            raise ManagementError("The endpoint did not return a valid management response.")
        if type(data.get("id")) is not int or data["id"] != request_id:
            continue  # The server may send unrelated notifications while a request is pending.
        error = data.get("error")
        if isinstance(error, dict):
            if error.get("code") == -32601:
                return None
            raise ManagementError("The server reported an error for the management query.")
        return data.get("result")


def includes_profile(value: object, player_id: UUID) -> bool | None:
    if not isinstance(value, list):
        return None
    ids = set()
    for entry in value:
        if not isinstance(entry, dict) or not isinstance(entry.get("id"), str):
            return None
        try:
            ids.add(UUID(entry["id"]))
        except ValueError:
            return None
    return player_id in ids


async def check_whitelist(target: ManagementTarget, player_id: UUID) -> WhitelistResult:
    trace = aiohttp.TraceConfig()
    trace.on_request_redirect.append(refuse_redirect)
    try:
        async with asyncio.timeout(10):
            async with aiohttp.ClientSession(trace_configs=[trace], cookie_jar=aiohttp.DummyCookieJar()) as client:
                async with client.ws_connect(
                    target.url, headers={"Authorization": "Bearer " + target.secret}, max_msg_size=512 * 1024,
                    timeout=aiohttp.ClientWSTimeout(ws_close=0.5),
                ) as ws:
                    setting = await rpc_query(ws, 1, ALLOWLIST_SETTING)
                    if setting is False:
                        return WhitelistResult(WhitelistState.DISABLED, "The server management API reports that the allowlist is off.")
                    if setting is True:
                        membership = includes_profile(await rpc_query(ws, 2, ALLOWLIST), player_id)
                        reason = {
                            True: "The server reports the allowlist is on and the signed-in account is listed.",
                            False: "The server reports the allowlist is on and the signed-in account is absent from the list.",
                            None: "The server reports the allowlist is on. Account membership could not be verified.",
                        }[membership]
                        return WhitelistResult(WhitelistState.ENABLED, reason)
                    present = includes_profile(await rpc_query(ws, 2, PLAYERS), player_id)
                    if present:
                        return WhitelistResult(WhitelistState.ACCESS_GRANTED,
                                               "The server reports the signed-in account is currently connected. Its allowlist setting is unavailable.")
                    return WhitelistResult(WhitelistState.UNKNOWN, "The server did not provide a verifiable allowlist setting or account connection.")
    except aiohttp.WSServerHandshakeError as error:
        if error.status in (401, 403):
            return WhitelistResult(WhitelistState.ERROR, "The management endpoint rejected the server secret.")
        return WhitelistResult(WhitelistState.ERROR, "The endpoint is not accepting Java management WebSocket connections.")
    except aiohttp.ClientConnectorCertificateError:
        return WhitelistResult(WhitelistState.ERROR, "The management certificate is untrusted or invalid for the selected IP.")
    except TimeoutError:
        return WhitelistResult(WhitelistState.ERROR, "The management check timed out.")
    except ManagementError as error:
        return WhitelistResult(WhitelistState.ERROR, str(error))
    except (aiohttp.ClientError, OSError, ValueError, RecursionError):
        return WhitelistResult(WhitelistState.ERROR, "Could not read the Java management API. Check the port and protocol settings.")


async def cancellable_check(target: ManagementTarget, player_id: UUID, cancel: Event) -> WhitelistResult | None:
    if cancel.is_set():
        return None
    task = asyncio.create_task(check_whitelist(target, player_id))
    try:
        while not task.done() and not cancel.is_set():
            await asyncio.wait({task}, timeout=0.05)
        return None if cancel.is_set() else task.result()
    finally:
        if not task.done():
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task


def run_check(target: ManagementTarget, player_id: UUID, cancel: Event) -> WhitelistResult | None:
    return asyncio.run(cancellable_check(target, player_id, cancel))
