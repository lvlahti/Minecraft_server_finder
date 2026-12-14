"""Stage verified, project-owned releases through an existing SSH connection."""
from dataclasses import dataclass
from hashlib import sha256
from io import BytesIO
import json
import posixpath as path
import re
import stat
from uuid import uuid4
from zipfile import ZipFile

from .updates import DOWNLOAD_HOSTS, open_release_url

LIMIT = 48 * 1024 * 1024
COLLECTION = "lvl-minecraftplugin"
PROJECTS = {
    "MinecraftFinderBridge": ("Minecraft_server_finder", r"Minecraft-Finder-Bridge-Paper-26\.3\.jar"),
    "lvl_CustomItems": (COLLECTION, r"lvl_CustomItems(?:-[\w.-]+)?\.jar"),
    "lvl-timelimit": (COLLECTION, r"lvl-timelimit(?:-[\w.-]+)?\.jar"),
    "lvl_PlayerStatus": (COLLECTION, r"lvl_PlayerStatus(?:-[\w.-]+)?\.jar"),
}


@dataclass(frozen=True)
class Release:
    name: str
    version: str
    data: bytes
    digest: str
    notes: str
    preview: bool


def version(value):
    match = re.fullmatch(r"(\d+)\.(\d+)\.(\d+)(?:-(alpha|beta|finder|preview|rc)\.(\d+))?", value)
    if not match:
        raise ValueError(f"Unsupported version: {value[:60]}")
    return (*map(int, match.groups()[:3]), ("alpha","beta","finder","preview","rc",None).index(match[4]),
            int(match[5] or 0))


MAINS = {
    "MinecraftFinderBridge": "io.github.lvlahti.finderbridge.FinderBridge",
    "lvl_CustomItems": "io.github.lvlahti.customitems.CustomItems",
    "lvl-timelimit": "me.najian.lvlTimelimit.LvlTimelimit",
    "lvl_PlayerStatus": "io.github.lvlahti.playerstatus.PlayerStatus",
}


def descriptor(stream):
    with ZipFile(stream) as jar:
        info = jar.getinfo("plugin.yml")
        if info.file_size > 128 * 1024 or jar.namelist().count("plugin.yml") != 1:
            raise ValueError("Invalid plugin descriptor")
        entries = set(jar.namelist())
        text = jar.read(info).decode("utf-8-sig")

    def field(key):
        result = re.findall(rf"^{key}:[ \t]*['\"]?([\w.-]+)['\"]?[ \t]*\r?$", text, re.M)
        if len(result) != 1:
            raise ValueError(f"Invalid {key} in plugin.yml")
        return result[0]
    main = field("main")
    if MAINS.get(field("name")) != main or main.replace(".", "/") + ".class" not in entries:
        raise ValueError("Invalid plugin entry point")
    return field("name"), field("version"), field("api-version")


def latest(name, previews, game):
    repo, pattern = PROJECTS[name]
    url = f"https://api.github.com/repos/lvlahti/{repo}/releases?per_page=30"
    with open_release_url(url, frozenset({"api.github.com"}), metadata=True) as response:
        raw = response.read(4_194_305)
    if len(raw) > 4_194_304:
        raise ValueError("Release list too large")
    for release in json.loads(raw):
        if release["draft"]:
            continue
        tag = release["tag_name"]
        collection = repo == COLLECTION and re.fullmatch(r"bundle-v\d+\.\d+\.\d+", tag)
        preview = release["prerelease"] and (not collection or name == "lvl_PlayerStatus")
        if preview and not (previews and name == "lvl_PlayerStatus"):
            continue
        if not re.fullmatch(r"[\w.-]+", tag):
            continue
        assets = [a for a in release["assets"] if re.fullmatch(pattern, a["name"], re.I)]
        if not assets:
            continue
        if len(assets) != 1:
            raise ValueError("Ambiguous release")
        asset = assets[0]
        url = f"https://github.com/lvlahti/{repo}/releases/download/{tag}/{asset['name']}"
        if asset["browser_download_url"] != url or not 0 < asset["size"] <= LIMIT:
            raise ValueError("Invalid release URL or size")
        with open_release_url(url, DOWNLOAD_HOSTS) as response:
            data = response.read(asset["size"] + 1)
        digest = sha256(data).hexdigest()
        if len(data) != asset["size"] or asset.get("digest") != "sha256:" + digest:
            raise ValueError("GitHub SHA-256 or size mismatch")
        plugin, number, api = descriptor(BytesIO(data))
        version(number)
        if plugin != name or not re.fullmatch(r"\d+\.\d+", api) or tuple(map(int, api.split("."))) > game:
            raise ValueError("Incompatible JAR identity or Minecraft version")
        return Release(name, number, data, digest, (release.get("body") or "")[:6000], preview)
    raise ValueError("No matching release" if previews else "No stable release")


def exists(fs, filename):
    try:
        return fs.lstat(filename)
    except FileNotFoundError:
        return None


def directory(fs, folder):
    if not exists(fs, folder):
        fs.mkdir(folder, 0o750)
    if not stat.S_ISDIR(fs.lstat(folder).st_mode):
        raise ValueError("Expected a directory, not a link")


def read_jar(fs, filename):
    meta = fs.lstat(filename)
    if not stat.S_ISREG(meta.st_mode) or not 0 < meta.st_size <= LIMIT:
        raise ValueError("Invalid remote JAR")
    with fs.open(filename, "rb") as stream:
        stream.prefetch(meta.st_size, max_concurrent_requests=16)
        data = stream.read(meta.st_size + 1)
    if len(data) != meta.st_size:
        raise ValueError("Remote file changed")
    return data


def upload(fs, filename, data):
    temp = path.join(path.dirname(filename), uuid4().hex + ".part")
    try:
        with fs.open(temp, "wx") as stream:
            stream.set_pipelined(True)
            stream.write(data)
        if sha256(read_jar(fs, temp)).digest() != sha256(data).digest():
            raise ValueError("SFTP verification failed")
        fs.rename(temp, filename)  # Standard SFTP rename refuses existing destinations.
    finally:
        if exists(fs, temp):
            fs.remove(temp)


def inspect_server(fs, folder):
    root = fs.normalize(folder.strip())
    if path.basename(root) != "plugins" or not path.isabs(root):
        raise ValueError("Select the server's plugins folder")
    with fs.open(path.join(path.dirname(root), "bukkit.yml"), "rb") as f:
        config = f.read(262145)
    if len(config) > 262144 or not re.search(rb"(?m)^[ \t]+update-folder:[ \t]*['\"]?update['\"]?[ \t]*\r?$", config):
        raise ValueError("Expected update-folder: update in bukkit.yml")
    update = path.join(root, "update")
    if exists(fs, update) and not stat.S_ISDIR(fs.lstat(update).st_mode):
        raise ValueError("Unsafe update folder")
    pending = fs.listdir(update) if exists(fs, update) else []
    found = {}
    for entry in fs.listdir_attr(root):
        file = entry.filename
        if not re.fullmatch(r"[\w. +_-]+\.jar", file, re.I) or not stat.S_ISREG(entry.st_mode):
            continue
        if not any(re.fullmatch(pattern, file, re.I) for _, pattern in PROJECTS.values()):
            continue
        if not 0 < entry.st_size <= LIMIT:
            continue
        with fs.open(path.join(root, file), "rb") as stream:
            name, number, _ = descriptor(stream)
        if name in PROJECTS:
            if name in found or any(n != file and re.fullmatch(PROJECTS[name][1], n, re.I) for n in pending):
                raise ValueError("Duplicate JAR for " + name)
            found[name] = (file, number)
    return root, found


def stage(fs, root, file, current, release):
    old = path.join(root, file)
    update = path.join(root, "update")
    backups = path.join(path.dirname(root), "finder-plugin-backups")
    directory(fs, update)
    directory(fs, backups)
    target = path.join(update, file)
    if exists(fs, target):
        raise ValueError("An update is already staged")
    data = read_jar(fs, old)
    if descriptor(BytesIO(data))[:2] != (release.name, current) or version(current) >= version(release.version):
        raise ValueError("Installed version changed or not older")
    if sha256(release.data).hexdigest() != release.digest:
        raise ValueError("Release changed")
    backup = path.join(backups, release.name + "-" + sha256(data).hexdigest() + ".bak")
    if not exists(fs, backup):
        upload(fs, backup, data)
    elif read_jar(fs, backup) != data:
        raise ValueError("Backup checksum mismatch")
    if read_jar(fs, old) != data:
        raise ValueError("Installed JAR changed")
    upload(fs, target, release.data)

