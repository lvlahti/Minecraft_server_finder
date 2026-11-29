"""Optional Microsoft sign-in and Java profile lookup."""

import asyncio
from dataclasses import dataclass, field
import json
from pathlib import Path
import re
import time
from urllib.parse import urlsplit
from uuid import UUID

import aiohttp
import msal
from msal_extensions import CrossPlatLock, FilePersistenceWithDataProtection, PersistedTokenCache
from PIL import Image

from .images import MAX_PNG_BYTES, skin_portrait

MICROSOFT_AUTHORITY = "https://login.microsoftonline.com/consumers"
XBOX_USER_URL = "https://user.auth.xboxlive.com/user/authenticate"
XBOX_XSTS_URL = "https://xsts.auth.xboxlive.com/xsts/authorize"
MINECRAFT_API = "https://api.minecraftservices.com"
XBOX_SCOPES = ["XboxLive.signin"]
SETUP_REQUIRED = "Set a Mojang-approved Microsoft application Client ID."


class AccountError(Exception):
    """Safe to show in the account panel."""

    def __init__(self, message: str, *, retryable: bool = False) -> None:
        super().__init__(message)
        self.retryable = retryable


@dataclass(frozen=True, slots=True)
class AccountProfile:
    username: str
    uuid: UUID | None
    owns_java: bool
    expires_at: float
    skin: Image.Image | None = field(default=None, repr=False)

    @property
    def valid(self) -> bool:
        return time.monotonic() < self.expires_at


def client_id_from_text(value: str) -> str:
    value = value.strip()
    if not value:
        raise AccountError(SETUP_REQUIRED)
    try:
        return str(UUID(value))
    except ValueError:
        raise AccountError("Enter the Application (Client) ID from your app registration.") from None


class AccountService:
    def __init__(self, directory: Path) -> None:
        self.directory = directory
        self.config_path = directory / "microsoft-client-id.txt"
        self.client_id = ""
        if self.config_path.is_file():
            try:
                with self.config_path.open(encoding="utf-8") as config:
                    self.client_id = client_id_from_text(config.read(128))
            except (OSError, UnicodeError, AccountError):
                pass

    @property
    def cache_path(self) -> Path:
        return self.directory / f"microsoft-{self.client_id}.bin"

    @property
    def has_session(self) -> bool:
        return bool(self.client_id) and self.cache_path.is_file()

    def configure(self, client_id: str) -> None:
        approved_id = client_id_from_text(client_id)
        if approved_id != self.client_id:
            self.directory.mkdir(parents=True, exist_ok=True)
            self.config_path.write_text(approved_id + "\n", encoding="utf-8")
            self.client_id = approved_id

    def _application(self) -> msal.PublicClientApplication:
        if not self.client_id:
            raise AccountError(SETUP_REQUIRED)
        self.directory.mkdir(parents=True, exist_ok=True)
        persistence = FilePersistenceWithDataProtection(str(self.cache_path))
        return msal.PublicClientApplication(
            self.client_id, authority=MICROSOFT_AUTHORITY, token_cache=PersistedTokenCache(persistence),
            timeout=8, enable_pii_log=False,
        )

    def sign_in(self, client_id: str) -> AccountProfile:
        self.configure(client_id)
        app = self._application()
        result = app.acquire_token_interactive(XBOX_SCOPES, prompt="select_account", timeout=120)
        if not isinstance(result, dict) or not isinstance(result.get("access_token"), str):
            raise AccountError("Microsoft sign-in was cancelled or rejected. Check the app registration and try again.")
        # A single saved account makes silent sign-in deterministic after a restart.
        claims = result.get("id_token_claims")
        signed_in_id = (claims.get("oid") or claims.get("sub")) if isinstance(claims, dict) else None
        if signed_in_id:
            for account in app.get_accounts():
                if account.get("local_account_id") != signed_in_id:
                    app.remove_account(account)
        return self._profile(result)

    def refresh(self) -> AccountProfile | None:
        if not self.has_session:
            return None
        app = self._application()
        accounts = app.get_accounts()
        if not accounts:
            return None
        if len(accounts) != 1:
            raise AccountError("More than one saved account. Sign out and select an account again.")
        result = app.acquire_token_silent_with_error(XBOX_SCOPES, accounts[0])
        if not isinstance(result, dict) or not isinstance(result.get("access_token"), str):
            transient = isinstance(result, dict) and result.get("error") in ("temporarily_unavailable", "server_error")
            raise AccountError("Microsoft sign-in could not be refreshed. Sign in again if the issue persists.", retryable=transient)
        return self._profile(result)

    def sign_out(self) -> None:
        if not self.has_session:
            return
        with CrossPlatLock(str(self.cache_path) + ".lockfile"):
            self.cache_path.unlink(missing_ok=True)

    @staticmethod
    def _profile(result: dict) -> AccountProfile:
        expires = token_lifetime(result)
        return asyncio.run(java_profile(result["access_token"], time.monotonic() + expires))


def token_lifetime(payload: dict) -> int:
    try:
        lifetime = int(payload["expires_in"])
    except (KeyError, TypeError, ValueError, OverflowError):
        raise AccountError("The authentication service returned an invalid expiration.") from None
    if lifetime <= 0:
        raise AccountError("The authentication service returned an expired token.")
    return lifetime


async def read_body(response: aiohttp.ClientResponse, limit: int) -> bytes:
    data = bytearray()
    async for chunk in response.content.iter_chunked(8192):
        if len(data) + len(chunk) > limit:
            raise AccountError("The service response exceeded its expected size.")
        data.extend(chunk)
    return bytes(data)


async def json_request(client, method, url, label, *, missing=False, **kwargs) -> dict | None:
    async with client.request(method, url, allow_redirects=False, **kwargs) as response:
        if missing and response.status == 404:
            return None
        if url == MINECRAFT_API + "/authentication/login_with_xbox" and response.status == 403:
            raise AccountError("Minecraft rejected the app registration. Use a Client ID approved by Mojang.")
        if not 200 <= response.status < 300:
            raise AccountError(f"{label} rejected the request (HTTP {response.status}).",
                               retryable=response.status == 429 or response.status >= 500)
        data = json.loads(await read_body(response, 512 * 1024))
        if not isinstance(data, dict):
            raise AccountError(f"{label} returned an unexpected response.")
        return data


def skin_url(profile: dict) -> str | None:
    skins = profile.get("skins")
    if not isinstance(skins, list):
        return None
    for skin in skins:
        if isinstance(skin, dict) and skin.get("state") == "ACTIVE" and isinstance(skin.get("url"), str):
            address = urlsplit(skin["url"])
            if (address.scheme in ("https", "http") and address.netloc == "textures.minecraft.net"
                    and re.fullmatch(r"/texture/[a-f0-9]{32,64}", address.path)):
                return "https://textures.minecraft.net" + address.path
    return None


async def load_skin(client, profile: dict) -> Image.Image | None:
    try:
        url = skin_url(profile)
        if url:
            async with client.get(url, allow_redirects=False) as response:
                if response.status == 200:
                    return skin_portrait(await read_body(response, MAX_PNG_BYTES))
    except (aiohttp.ClientError, AccountError, OSError, ValueError):
        pass
    return None


async def java_profile(microsoft_token: str, microsoft_expiry: float) -> AccountProfile:
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10),
                                         cookie_jar=aiohttp.DummyCookieJar()) as client:
            xbox_headers = {"x-xbl-contract-version": "1"}
            user = await json_request(client, "POST", XBOX_USER_URL, "Xbox sign-in", headers=xbox_headers, json={
                "Properties": {"AuthMethod": "RPS", "SiteName": "user.auth.xboxlive.com", "RpsTicket": "d=" + microsoft_token},
                "RelyingParty": "http://auth.xboxlive.com", "TokenType": "JWT",
            })
            xsts = await json_request(client, "POST", XBOX_XSTS_URL, "Xbox authorization", headers=xbox_headers, json={
                "Properties": {"SandboxId": "RETAIL", "UserTokens": [user["Token"]]},
                "RelyingParty": "rp://api.minecraftservices.com/", "TokenType": "JWT",
            })
            user_hash = xsts["DisplayClaims"]["xui"][0]["uhs"]
            login = await json_request(client, "POST", MINECRAFT_API + "/authentication/login_with_xbox", "Minecraft sign-in",
                                       json={"identityToken": f"XBL3.0 x={user_hash};{xsts['Token']}"})
            expires_at = min(microsoft_expiry, time.monotonic() + token_lifetime(login))
            verified_headers = {"Authorization": "Bearer " + login["access_token"]}
            ownership = await json_request(client, "GET", MINECRAFT_API + "/entitlements/mcstore", "Java ownership",
                                          headers=verified_headers)
            items = ownership["items"]
            if not isinstance(items, list) or any(not isinstance(item, dict) or not isinstance(item.get("name"), str)
                                                  for item in items):
                raise AccountError("Minecraft returned an unexpected entitlement list.")
            owns_java = any(item["name"] in {"game_minecraft", "product_minecraft"} for item in items)
            profile = await json_request(client, "GET", MINECRAFT_API + "/minecraft/profile", "Minecraft profile",
                                         headers=verified_headers, missing=True)
            if profile is None:
                return AccountProfile("", None, owns_java, expires_at)
            username, player_id = profile["name"], UUID(profile["id"])
            if not isinstance(username, str) or not re.fullmatch(r"[A-Za-z0-9_]{1,16}", username):
                raise AccountError("Minecraft returned an invalid Java profile name.")
            return AccountProfile(username, player_id, owns_java, expires_at, await load_skin(client, profile))
    except (aiohttp.ClientError, OSError):
        raise AccountError("Could not reach the Xbox or Minecraft service. Check your connection and try again.", retryable=True) from None
    except (KeyError, IndexError, ValueError, TypeError, AttributeError, RecursionError):
        raise AccountError("An authentication service returned an unexpected response.") from None
