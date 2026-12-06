"""Run a status ping through the installed Android app on a test emulator."""

from contextlib import suppress
import json
from pathlib import Path
import re
import socketserver
from subprocess import CalledProcessError, TimeoutExpired, check_output
from sys import argv
from threading import Thread
from time import monotonic, sleep
from xml.etree import ElementTree

PACKAGE = "io.github.lvlahti.finder"
LAYOUT = "/data/local/tmp/finder-layout.xml"
PORT = 25565


def adb(*arguments, timeout=30):
    return check_output(("adb", *arguments), encoding="utf-8", errors="replace", timeout=timeout)


def varint(n):
    result = []
    while n > 127:
        result.append(128 + (n & 127))
        n >>= 7
    return bytes([*result, n])


def packet(payload):
    return varint(len(payload)) + payload


class JavaStatus(socketserver.StreamRequestHandler):
    def handle(self):
        self.request.settimeout(3)
        length = self.rfile.read(1)
        if not length:
            return
        handshake = self.rfile.read(length[0])
        if not handshake.startswith(b"\0") or self.rfile.read(2) != b"\1\0":
            raise ValueError("Unexpected status handshake")
        answer = json.dumps({
            "version": {"name": "Android smoke", "protocol": 774},
            "players": {"online": 1, "max": 3},
            "description": {"text": "Android smoke test server"},
        }).encode()
        self.wfile.write(packet(b"\0" + packet(answer)))


def ui(text, *, click=False):
    deadline = monotonic() + 48
    last = []
    while monotonic() < deadline:
        try:
            output = adb("shell", "uiautomator", "dump", LAYOUT, timeout=8)
        except (CalledProcessError, TimeoutExpired):
            sleep(1)
            continue
        if "UI hierchary dumped" not in output and "dumped to" not in output:
            sleep(1)
            continue
        layout = ElementTree.fromstring(adb("exec-out", "cat", LAYOUT))
        last = []
        for item in layout.iter("node"):
            attrs = item.attrib
            descriptions = [value for value in (attrs.get("text"), attrs.get("content-desc")) if value]
            last.extend(descriptions)
            if text not in descriptions or (click and attrs.get("clickable") != "true"):
                continue
            if click:
                x0, y0, x1, y1 = (int(value) for value in re.findall(r"\d+", attrs["bounds"]))
                if x0 == x1 or y0 == y1:
                    continue
                adb("shell", "input", "tap", str((x0 + x1) // 2), str((y0 + y1) // 2))
            print(f"{'Tapped' if click else 'Saw'} {text}", flush=True)
            return
        sleep(1)
    raise AssertionError(f"Could not find {text!r}. Last screen: {last}")


def rotate(value, orientation):
    adb("shell", "cmd", "window", "user-rotation", "lock", str(value))
    deadline = monotonic() + 20
    while monotonic() < deadline:
        if f"-{orientation}-" in adb("shell", "am", "get-config").splitlines()[0]:
            print(f"Android reported {orientation}", flush=True)
            return
        sleep(1)
    raise AssertionError(f"Device did not switch to {orientation}")


def check_scan():
    adb("shell", "am", "start", "-W", "-n", f"{PACKAGE}/.FinderActivity")
    ui("Choose a mode")
    ui("Automatic Update…")
    ui("Minecraft Server Finder", click=True)
    ui("Start scan", click=True)
    ui("127.0.0.1:25565", click=True)
    ui("Android smoke test server")
    ui("Close", click=True)
    ui("Servers")


def main(apk):
    with socketserver.TCPServer(("127.0.0.1", PORT), JavaStatus) as server:
        Thread(target=server.serve_forever, daemon=True).start()
        adb("reverse", f"tcp:{PORT}", f"tcp:{PORT}")
        try:
            rotate(0, "port")
            adb("shell", "wm", "size", "1080x2160")
            adb("shell", "wm", "density", "320")
            adb("shell", "wm", "dismiss-keyguard")
            adb("install", "-r", str(apk.resolve()), timeout=90)
            check_scan()
            adb("shell", "am", "force-stop", PACKAGE)
            adb("shell", "wm", "size", "1440x2160")
            adb("shell", "wm", "density", "240")
            check_scan()
            rotate(1, "land")
            ui("Servers")
            ui("127.0.0.1:25565")
            ui("Home", click=True)
            ui("Operator Panel", click=True)
            ui("SSH Connection")
            ui("Connect")
            rotate(0, "port")
            ui("SSH Connection")
            ui("Connect")
            if not adb("shell", "pidof", PACKAGE).strip():
                raise AssertionError("The app stopped")
        finally:
            server.shutdown()
            with suppress(Exception):
                adb("reverse", "--remove", f"tcp:{PORT}")
                adb("shell", "wm", "size", "reset")
                adb("shell", "wm", "density", "reset")
                adb("shell", "cmd", "window", "user-rotation", "free")


if __name__ == "__main__":
    main(Path(argv[1]))
