"""Select and download the signed Android asset using the Finder release channel."""

from dataclasses import asdict, dataclass
from hashlib import sha256
from pathlib import Path

from finder import __version__
from finder.updates import (BLOCK_SIZE, DIGEST_PATTERN, DOWNLOAD_HOSTS, RELEASES_PAGE,
                            UpdateError, open_release_url, published_releases, version_key)

ANDROID_ASSET = "Minecraft-Server-Finder-Android.apk"
MAX_APK = 256 * 1024 * 1024


@dataclass(frozen=True)
class AndroidRelease:
    tag: str
    size: int
    digest: str

    @property
    def url(self):
        return f"{RELEASES_PAGE}/download/{self.tag}/{ANDROID_ASSET}"


def select_release(releases, current):
    installed = version_key(current)
    if installed is None:
        raise UpdateError("Unrecognized Android version.")
    newest, candidate = installed, None
    for release in releases:
        if not isinstance(release, dict) or release.get("draft") is not False:
            continue
        tag = release.get("tag_name")
        key = version_key(tag) if isinstance(tag, str) and tag.startswith("v") else None
        if not key or key <= newest:
            continue
        preview = not key[3]
        if release.get("prerelease") is not preview or (preview and installed[3]):
            continue
        assets = release.get("assets")
        if not isinstance(assets, list):
            continue
        for asset in assets:
            if isinstance(asset, dict) and asset.get("name") == ANDROID_ASSET and asset.get("state") == "uploaded":
                newest, candidate = key, (tag, asset)
                break
    if candidate is None:
        return None
    tag, asset = candidate
    size, digest = asset.get("size"), asset.get("digest")
    if type(size) is not int or not 100 <= size <= MAX_APK or not isinstance(digest, str):
        raise UpdateError("GitHub did not report a valid APK size or digest.")
    if not digest.startswith("sha256:") or not DIGEST_PATTERN.fullmatch(digest[7:]):
        raise UpdateError("GitHub did not report an APK SHA-256.")
    result = AndroidRelease(tag, size, digest[7:])
    if asset.get("browser_download_url") != result.url:
        raise UpdateError("GitHub returned an unexpected APK link.")
    return result


class AndroidUpdates:
    def __init__(self, directory):
        self.directory = Path(directory)
        self.release = None

    def check(self):
        self.release = select_release(published_releases(), __version__)
        return {"installed": __version__, "release": asdict(self.release) if self.release else None}

    def download(self, tag):
        release = self.release
        if release is None or release.tag != tag:
            raise UpdateError("Check for the Android update again.")
        self.directory.mkdir(exist_ok=True)
        stage = self.directory / "download.part"
        target = self.directory / "update.apk"
        target.unlink(missing_ok=True)
        checksum, size = sha256(), 0
        try:
            with open_release_url(release.url, DOWNLOAD_HOSTS) as response, stage.open("wb") as output:
                while block := response.read(BLOCK_SIZE):
                    size += len(block)
                    if size > release.size:
                        raise UpdateError("APK is larger than GitHub reported.")
                    checksum.update(block)
                    output.write(block)
            if size != release.size or checksum.hexdigest() != release.digest:
                raise UpdateError("APK size or SHA-256 did not match GitHub.")
            stage.replace(target)
        finally:
            stage.unlink(missing_ok=True)
        return True
