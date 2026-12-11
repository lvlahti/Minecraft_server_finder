"""Android request handlers shared with the desktop scan and Bridge engines."""

from base64 import b64encode
from dataclasses import asdict, is_dataclass, replace
from datetime import date, datetime
from io import BytesIO
import json
from pathlib import Path
import shutil
import sqlite3
from threading import Event
from time import monotonic
from android_updates import AndroidUpdates
from jalaali import Jalaali
import re

from finder import operator_bridge as bridge
from finder import operator_tools as tools
from finder.updates import UpdateError
from finder.moderation_text import FormattedReason
from finder.inspection import check_java_query, check_status
from finder.images import default_icon
from finder.item_icons import ItemIcons
from finder.library import ServerLibrary, ServerNotes
from finder.minecraft import (
    MinecraftImportError, add_java_servers, bedrock_link, edit_java_server, load_java_servers, remove_java_servers,
)
from finder.models import ScanOptions, bounded_int
from finder.monitoring import AlertSettings, Monitor
from finder.operator_ssh import SSHError, SSHHostKeyNeeded, SSHLogin
from finder import player_status as player_stats
from finder.results import ResultFilters, ResultStore, SORT_KEYS
from finder.scanner import ScanSession
from finder.snapshots import load_scan, save_scan
from finder.storage import ScanRecord, atomic_text, export_csv, load_records, save_record
from finder.usage import format_bytes


def json_value(value):
    if is_dataclass(value):
        return asdict(value)
    if isinstance(value, bytes):
        return b64encode(value).decode("ascii")
    return str(value)


def png(image):
    if image is None:
        return None
    with BytesIO() as data:
        image.save(data, format="PNG")
        return b64encode(data.getvalue()).decode("ascii")


def profile_icon(root, file):
    from PIL import Image
    source = imported(root, file, "server-icon.png")
    if source.stat().st_size > 65536:
        raise ValueError("Choose a 64 × 64 PNG under 64 KiB.")
    with Image.open(source, formats=("PNG",)) as image:
        if image.size != (64, 64):
            raise ValueError("Choose a PNG exactly 64 × 64 pixels.")
        return png(image.convert("RGBA"))


class Finder:
    def __init__(self, path):
        self.path = path
        self.library = ServerLibrary(path / "library.sqlite3")
        self.history = path / "history.sqlite3"
        self.store = ResultStore(self.library)
        self.monitor = Monitor(path / "monitor.sqlite3")
        self.rows = {}
        self.options = None
        self.task = None
        self.total = 0
        self.started = ""
        self.clock = 0
        self.last = None
        self.javadata = None

    def settings(self, form):
        return ScanOptions.parse(
            form["first"], form.get("last", ""), form.get("java"), form.get("bedrock"),
            form["timeout"], form["workers"], custom_port=form.get("custom"),
        )

    def sync(self):
        if self.task is None:
            return
        self.last = self.task.progress()
        if self.task.refresh_count is None:
            self.total = self.last.found
        if self.last.outcome:
            if self.task.refresh_count is None:
                save_record(self.history, ScanRecord(
                    self.started, self.options, self.last.checked, self.last.found,
                    round(monotonic() - self.clock), self.last.outcome,
                ))
            self.task = None

    def start(self, form):
        self.sync()
        if self.task is not None:
            raise ValueError("Stop the current scan before starting another.")
        options = self.settings(form)
        self.store.close()
        self.store = ResultStore(self.library)
        self.rows.clear()
        self.options = options
        self.total = 0
        self.last = None
        self.begin(ScanSession(options, self.store))
        return options.size

    def begin(self, session):
        self.clock = monotonic()
        self.started = datetime.now().astimezone().isoformat(timespec="seconds")
        self.task = session
        self.task.start()

    def refresh(self, selected):
        self.sync()
        if self.task or not self.total or self.options is None:
            raise ValueError("Wait for the current scan or load a saved scan first.")
        ids = tuple(dict.fromkeys(int(row) for row in selected))
        for row in ids:
            self.server(row)
        self.begin(ScanSession(self.options, self.store, refresh_count=self.total, refresh_rows=ids))

    def pause(self, value):
        if self.task:
            self.task.pause(bool(value))

    def stop(self):
        if self.task:
            self.task.stop()

    def page(self, form):
        self.sync()
        order = form.get("sort")
        if order not in SORT_KEYS:
            raise ValueError("Choose a supported sort column.")
        options = {name: form[name] for name in ResultFilters.__dataclass_fields__ if name in form}
        marker = form.get("after")
        rows, matching = self.store.read_page(
            self.total, filters=ResultFilters(**options), sort=order, reverse=bool(form.get("reverse")),
            after=tuple(marker) if marker else None,
        )
        self.rows.update((row.id, row.server) for row in rows)
        if len(self.rows) > 4000:
            self.rows = dict((row.id, row.server) for row in rows)
        stat = self.task.progress() if self.task else self.last
        return {
            "rows": [dict(asdict(row), address=row.server.address) for row in rows],
            "matching": matching, "all": self.total, "running": self.task is not None,
            "progress": stat and asdict(stat), "seconds": round(monotonic() - self.clock) if stat else 0,
            "traffic": format_bytes(stat.sent + stat.received) if stat else "0 B",
            "monitor_alerts": self.monitor.poll(),
        }

    def server(self, row):
        return self.rows[int(row)]

    def note(self, row, favorite, tags, note):
        self.library.save(self.server(row).endpoint, ServerNotes(bool(favorite), tags.strip()[:160], note.strip()[:1200]))

    def players(self, row, refresh=False, query_port=None):
        server = self.server(row)
        if query_port is not None:
            port = bounded_int(str(query_port), "Query port", 1, 65535)
            players = check_java_query(server.endpoint, port)
            self.store.set_player_list(row, players)
            self.rows[row] = replace(server, player_list=players)
            return players
        if refresh:
            reply = check_status(server.endpoint)
            if reply is None:
                raise ValueError("The server did not respond.")
            with self.store.writer() as db:
                self.store.update_status(db, row, reply)
            self.rows[row] = reply
            return reply.player_list
        return server.player_list

    def monitor_server(self, row, mode, interval=60, offline=False, recovery=False, room=False):
        endpoint = self.server(row).endpoint
        if mode == "start":
            seconds = bounded_int(str(interval), "Monitoring interval", 5, 86_400)
            self.monitor.start(endpoint, endpoint.address, seconds, AlertSettings(bool(offline), bool(recovery), bool(room)))
        elif mode == "stop":
            self.monitor.stop(endpoint)
        summary = self.monitor.store.summaries().get(endpoint)
        return {"summary": summary, "status": self.monitor.status(endpoint),
                "entries": self.monitor.store.history(summary.id, None, None) if summary else None}

    def export(self, kind):
        self.sync()
        if self.options is None:
            raise ValueError("Start a scan or open a saved scan first.")
        if kind == "csv":
            path = self.path / "exports" / "Minecraft Servers.csv"
            export_csv(path, self.store.servers(self.total, None, False))
        elif kind == "scan":
            path = self.path / "exports" / "Minecraft Servers.fnd"
            save_scan(path, self.store, self.total, self.options, Event())
        else:
            raise ValueError("Choose CSV or a scan file.")
        return str(path)

    def import_scan(self, selected):
        self.sync()
        if self.task:
            raise ValueError("Stop the current scan before opening a file.")
        loaded = load_scan(imported(self.path, selected, "scan.fnd"), self.library, Event())
        self.store.close()
        self.store, self.options, self.total = loaded.store, loaded.options, loaded.found
        self.rows.clear()
        self.last = None

    def java_list(self, selected=None):
        if selected:
            imported_file = imported(self.path, selected, "servers.dat")
            self.javadata = load_java_servers(imported_file.parent)
        return () if self.javadata is None else self.javadata.servers

    def java_change(self, action, index=None, name="", address="", rows=()):
        if not self.javadata:
            raise ValueError("Open servers.dat from your Android launcher first.")
        if action == "add":
            servers = tuple(self.server(r) for r in rows)
            if not servers or any(server.edition != "Java" for server in servers):
                raise ValueError("Select Java Edition servers for this list.")
            add_java_servers(self.javadata.path.parent, servers)
            self.javadata = load_java_servers(self.javadata.path.parent)
        elif action == "edit":
            self.javadata = edit_java_server(self.javadata, int(index), name, address)
        elif action == "remove":
            self.javadata = remove_java_servers(self.javadata, (int(index),))
        else:
            raise ValueError("Choose an edit action.")
        return self.javadata.servers

    def java_export(self):
        if not self.javadata:
            raise ValueError("Open a launcher server list first.")
        target = self.path / "exports" / "servers.dat"
        shutil.copyfile(self.javadata.path, target)
        return str(target)


def imported(root, selected, name):
    path = Path(selected).resolve()
    if not path.is_relative_to(root / "imports") or path.name != name or not path.is_file():
        raise ValueError("Choose the document again using the Android file picker.")
    return path


class Operator:
    def __init__(self, path):
        self.path = path
        self.connection = None
        self.approval = None
        self.artwork = None
        self.profiles_file = path / "servers.json"

    def profiles(self):
        return json.loads(self.profiles_file.read_text(encoding="utf-8")) if self.profiles_file.is_file() else []

    def write_profiles(self, values):
        with atomic_text(self.profiles_file, "utf-8", None) as file:
            json.dump(values, file)

    def forget(self, identity):
        values = [profile for profile in self.profiles() if profile["identity"] != identity]
        self.write_profiles(values)
        return values

    def connect(self, form, verified=""):
        if self.connection is not None:
            raise ValueError("Disconnect the current server first.")
        key = str(imported(self.path, form["key"], "ssh-key")) if form.get("key") else ""
        login = SSHLogin.parse(form["host"], str(form.get("port", 22)), form["user"], str(form.get("bridge", 8765)),
                               form.get("method", "Password"), key, form.get("ssh", ""))
        password = bridge.operator_password(form.get("password", ""))
        accepted = self.approval
        self.approval = None
        if verified:
            if not accepted or accepted.host != login.host_key_name or accepted.fingerprint != verified.strip():
                raise SSHError("The verified fingerprint must exactly match the selected server.")
        try:
            self.connection, roster = bridge.connect_ssh(
                login, password, self.path / "known-hosts", accepted if verified else None,
            )
        except SSHHostKeyNeeded as approval:
            self.approval = approval
            return {"verify": approval.fingerprint, "host": approval.host, "algorithm": approval.key.get_name(),
                    "changed": approval.previous is not None}
        identity = json.dumps([login.host, login.port, login.username, login.bridge_port, login.method, login.key_file])
        record = {"identity": identity, "host": login.host, "port": login.port, "user": login.username,
                  "bridge": login.bridge_port, "method": login.method, "key": login.key_file}
        values = [profile for profile in self.profiles() if profile["identity"] != identity]
        self.write_profiles([record, *values])
        return {"profile": record, "roster": roster, "placeholder": png(default_icon())}

    def disconnect(self):
        if self.connection:
            self.connection.close()
            self.connection = None
        self.approval = None

    def request(self, action, args):
        connection = self.connection
        if connection is None:
            raise SSHError("Connect to your server first.")
        match action:
            case "roster":
                return bridge.fetch_roster(connection)
            case "offline":
                return bridge.fetch_offline(connection, int(args["offset"]), args["query"], args.get("archived", False))
            case "timelimit" | "profile":
                path = "/v1/timelimit" if action == "timelimit" else "/v1/server-profile"
                reply = bridge.request_json(connection, path, 224 * 1024, args)
                if "error" in reply:
                    raise ValueError(str(reply["error"]))
                if action == "profile":
                    reply["placeholder"] = png(self.artwork.server_placeholder() if self.artwork else None) or png(default_icon())
                return reply
            case "health":
                return bridge.request_json(connection, "/v1/server-health", 16 * 1024, {"action": "server-health"})
            case "login-teleport":
                return bridge.request_json(connection, "/v1/login-teleport", 512 * 1024, args)
            case "dimensions":
                return bridge.request_json(connection, "/v1/dimensions", 224 * 1024, args)
            case "player-status":
                query = args["query"]
                result = player_stats.fetch_status(connection, query)
                if query["action"] == "capabilities":
                    result.update(categories=player_stats.CATEGORIES, periods=player_stats.PERIODS,
                                  labels=player_stats.HISTORY_LABELS, states=player_stats.STATUS_LABELS,
                                  comparisonOptions=player_stats.comparison_options(result),
                                  comparisonLimit=player_stats.COMPARISON_COLUMN_LIMIT,
                                  pageSize=player_stats.PLAYER_PAGE_SIZE)
                elif query["action"] == "compare":
                    result["display"] = player_stats.comparison_rows(result, query["metrics"])
                elif query["action"] == "summary" and args.get("category"):
                    result["display"] = player_stats.category_view(args["category"], result, args["capabilities"])
                elif query["action"] == "live":
                    result["display"] = player_stats.live_view(result, "position" in result or args.get("auditAllowed", False))
                elif query["action"] == "details":
                    for row in result.get("rows", []):
                        row["display"] = player_stats.display_counter(query["metric"], row["value"])
                return result
            case "player-status-skin":
                skin, avatar = player_stats.skin_images(args["texture"])
                return {"skin": png(skin), "avatar": png(avatar)}
            case "player-status-icons":
                source = imported(self.path, args["file"], "client.zip") if args.get("file") else None
                if self.artwork is None or self.artwork.source != source:
                    self.artwork = ItemIcons(self.path / "imports", args["version"], source)
                items = player_stats.minecraft_items(args["metric"], args["keys"][:50])
                images = self.artwork.load(items)
                return [png(images.get(item)) for item in items]
            case "plugin":
                key = args.get("action")
                if key not in ("overview", "authme-settings", "essentials-settings", "authme-accounts",
                               "unregister-account", "ban-account"):
                    raise ValueError("Choose a supported plugin operation.")
                return bridge.request_json(connection, "/v1/plugins", 64 * 1024, args)
            case "luckperms":
                return bridge.request_json(connection, "/v1/luckperms", 256 * 1024, args)
            case "essentials":
                return bridge.request_json(connection, "/v1/essentials", 2 * 1024 * 1024, args)
            case "entities":
                return bridge.request_json(connection, "/v1/world-entities", 256 * 1024, args)
            case "archive":
                return tools.archive_profile(connection, bridge.OfflinePlayer(args["name"], args["uuid"]), args["archived"])
            case "clear":
                return bridge.clear_inventory(connection, args["uuid"], args["revision"])
            case "bans":
                return bridge.fetch_bans(connection)
            case "moderate":
                return bridge.moderate_player(connection, args["action"], args["uuid"],
                                              FormattedReason(args.get("reason", "")), args.get("minutes"))
            case "action":
                return bridge.manage_player(connection, args["action"], args["uuid"], args.get("options", {}))
            case "batch":
                return bridge.manage_online_players(connection, args["action"], args.get("options", {}))
            case "attrs":
                return bridge.get_attributes(connection, args["uuid"])
            case "settings":
                return bridge.get_server_settings(connection, args.get("change"))
            case "inventory":
                if args.get("offline"):
                    return bridge.fetch_offline_inventory(connection, args["uuid"])
                return bridge.fetch_inventory(connection, args["uuid"])
            case "move":
                return bridge.move_inventory(connection, args["uuid"], args["revision"], args["from"], args["to"])
            case "trash":
                return bridge.trash_inventory(connection, args["uuid"], args["revision"], args["from"])
            case "authme":
                player = bridge.OfflinePlayer(args["name"], args["uuid"])
                return bridge.authme_account(connection, args["action"], player, args.get("password"))
            case "avatars":
                return {texture: png(image) for texture, image in bridge.fetch_heads(tuple(args["ids"][:40])).items()}
            case "artwork":
                source = imported(self.path, args["file"], "client.zip") if args.get("file") else None
                self.artwork = ItemIcons(self.path / "imports", args["version"], source)
                return {item: png(image) for item, image in self.artwork.load(tuple(args["items"][:41])).items()}
            case _:
                raise ValueError("Choose a supported operator action.")


class Runtime:
    def __init__(self, directory, version=None):
        self.path = Path(directory).resolve()
        (self.path / "exports").mkdir(parents=True, exist_ok=True)
        self.finder = Finder(self.path)
        self.operator = Operator(self.path)
        self.updates = AndroidUpdates(self.path / "updates", version)

    def dispatch(self, method, encoded):
        finder, op = self.finder, self.operator
        services = {
            "start": finder.start, "page": finder.page, "stop": finder.stop, "pause": finder.pause, "refresh": finder.refresh,
            "note": finder.note, "players": finder.players, "monitor": finder.monitor_server, "export": finder.export,
            "importScan": finder.import_scan, "bedrock": lambda row: bedrock_link(finder.server(row)),
            "history": lambda: load_records(finder.history), "javaList": finder.java_list,
            "javaChange": finder.java_change, "javaExport": finder.java_export,
            "connect": op.connect, "disconnect": op.disconnect, "profiles": op.profiles,
            "forget": op.forget, "operator": op.request,
            "checkUpdate": self.updates.check, "downloadUpdate": self.updates.download, "calendarDate": calendar_date,
            "profileIcon": lambda file: profile_icon(self.path, file),
        }
        try:
            value = services[method](**json.loads(encoded))
            return json.dumps({"value": value}, default=json_value, ensure_ascii=False, allow_nan=False)
        except (ValueError, KeyError, TypeError, OSError, sqlite3.Error, MinecraftImportError, UpdateError) as error:
            message = str(error) if isinstance(error, (ValueError, MinecraftImportError, UpdateError)) else "The selected data is unavailable."
            return json.dumps({"error": message}, ensure_ascii=False)

    def close(self):
        self.finder.stop()
        if self.finder.task is None:
            self.finder.store.close()
        self.finder.monitor.close()
        self.operator.disconnect()


def create_runtime(directory, version=None):
    return Runtime(directory, version)


def calendar_date(value, jalali=False):
    value = value.strip().translate(str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")).replace("/", "-")
    if not re.fullmatch(r"[0-9]{4}-[0-9]{1,2}-[0-9]{1,2}", value):
        raise ValueError("Enter a date in YYYY-MM-DD format.")
    year, month, day = map(int, value.split("-"))
    if jalali:
        if not 1 <= year <= 3177 or not Jalaali.is_valid_jalaali_date(year, month, day):
            raise ValueError("Enter a valid Solar Hijri date.")
        converted = Jalaali.to_gregorian(year, month, day)
        year, month, day = (converted[key] for key in ("gy", "gm", "gd"))
    return date(year, month, day).isoformat()
