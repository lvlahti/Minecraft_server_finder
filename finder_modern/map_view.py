"""Native Qt terrain map with the shared Bridge decoder and disk cache."""

from collections import OrderedDict
from math import ceil, floor, log2
from pathlib import Path
from time import monotonic
from uuid import uuid4, uuid5

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QFileDialog, QInputDialog, QMenu,
                              QVBoxLayout, QWidget)
from finder.map_store import MapStore, TILE_SIZE
from finder.map_transport import fetch_map
from finder.operator_bridge import request_json
from .widgets import action, heading, toolbar


TILE_PIXELS = TILE_SIZE
WORLD_BORDER = 29_999_984
COLORS = {"spawn": "#f1ca6b", "warp": "#79cdef", "jail": "#f88f8d", "player": "#a3ebaf", "pin": "#f5d881"}


def limit(value):
    return max(-WORLD_BORDER, min(WORLD_BORDER, value))


def qimage(image):
    rgba = image.convert("RGBA")
    return QImage(rgba.tobytes(), rgba.width, rgba.height, rgba.width * 4, QImage.Format_RGBA8888).copy()


class Canvas(QWidget):
    coordinates = Signal(str)
    moved = Signal()
    marker_selected = Signal(object)

    def __init__(self):
        super().__init__()
        self.setFocusPolicy(Qt.StrongFocus)
        self.setMouseTracking(True)
        self.setMinimumHeight(240)
        self.setAccessibleName("Live world map")
        self.center = (0, 0)
        self.scale = 2.0
        self.tiles = OrderedDict()
        self.overlay = None
        self.markers = []
        self.regions = []
        self.visible_kinds = set(COLORS)
        self.anchor = None
        self.dragged = False
        self.select = False
        self.space = False
        self.corner = None
        self.rectangle = None

    def project(self, x, z):
        return QPointF(self.width() / 2 + (x - self.center[0]) * self.scale,
                       self.height() / 2 + (z - self.center[1]) * self.scale)

    def position(self, point):
        return (limit(self.center[0] + (point.x() - self.width() / 2) / self.scale),
                limit(self.center[1] + (point.y() - self.height() / 2) / self.scale))

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor("#222b30"))
        rect = QRectF(self.rect())
        for (x, z, step), (frame, _) in sorted(self.tiles.items(), key=lambda entry: -entry[0][2]):
            pos = self.project(x, z)
            edge = TILE_PIXELS * step * self.scale
            bounds = QRectF(pos.x(), pos.y(), edge, edge)
            if rect.intersects(bounds):
                painter.drawImage(bounds, frame)
        if self.overlay:
            source, x, z, step = self.overlay
            pos = self.project(x, z)
            painter.drawImage(QRectF(pos.x(), pos.y(), source.width() * step * self.scale,
                                     source.height() * step * self.scale), source)
        painter.setRenderHint(QPainter.Antialiasing)
        for region in reversed(self.regions):
            polygon = QPolygonF([self.project(point["x"], point["z"]) for point in region["points"]])
            painter.setBrush(QColor(75, 180, 216, 52))
            painter.setPen(QPen(QColor("#79c9d8"), 1))
            painter.drawPolygon(polygon)
            bounds = polygon.boundingRect()
            if bounds.width() > 45:
                contacts = region.get("owners") or []
                painter.drawText(bounds, Qt.AlignCenter, contacts[0]["label"] if contacts else region["id"])
        for marker in self.markers:
            if marker["type"] not in self.visible_kinds:
                continue
            point = self.project(marker["x"], marker["z"])
            if not rect.adjusted(-30, -30, 30, 30).contains(point):
                continue
            color = QColor(marker.get("color", COLORS.get(marker["type"], "#ffffff")))
            painter.setPen(QPen(color, 1))
            painter.setBrush(color)
            painter.drawEllipse(point, 4, 4)
            painter.drawText(point + QPointF(9, 4), str(marker["name"])[:80])
        if self.rectangle:
            start, end = self.rectangle
            painter.setBrush(QColor(255, 224, 135, 38))
            painter.setPen(QPen(QColor("#ffe087"), 2, Qt.DashLine))
            painter.drawRect(QRectF(self.project(*start), self.project(*end)).normalized())

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Space:
            self.space = True
            self.setCursor(Qt.OpenHandCursor)
        else:
            super().keyPressEvent(event)

    def keyReleaseEvent(self, event):
        if event.key() == Qt.Key_Space:
            self.space = False
            self.unsetCursor()
        else:
            super().keyReleaseEvent(event)

    def focusOutEvent(self, event):
        self.space = False
        self.unsetCursor()
        super().focusOutEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.setFocus()
            self.dragged = False
            self.anchor = event.position()
            if self.select and not self.space:
                self.corner = tuple(floor(value) for value in self.position(event.position()))
                self.rectangle = self.corner, self.corner

    def mouseMoveEvent(self, event):
        position = event.position()
        x, z = self.position(position)
        self.coordinates.emit(f"X {floor(x):,}   Z {floor(z):,}   ·   {self.scale:g} px/block")
        if self.anchor is None:
            return
        if self.corner is not None:
            self.rectangle = self.corner, (floor(x), floor(z))
        else:
            diff = position - self.anchor
            if diff.manhattanLength() > 0:
                self.dragged = True
                self.center = (limit(self.center[0] - diff.x() / self.scale),
                               limit(self.center[1] - diff.y() / self.scale))
                self.anchor = position
        self.update()

    def mouseReleaseEvent(self, event):
        if event.button() != Qt.LeftButton:
            return
        if self.dragged:
            self.moved.emit()
        elif self.corner is None:
            point = event.position()
            nearest = [row for row in self.markers if row["type"] in self.visible_kinds
                       and (self.project(row["x"], row["z"]) - point).manhattanLength() < 12]
            if nearest:
                self.marker_selected.emit(nearest[0])
        self.anchor = self.corner = None

    def wheelEvent(self, event):
        position = event.position()
        start = self.position(position)
        self.scale = min(16, max(1 / 32, self.scale * (2 if event.angleDelta().y() > 0 else .5)))
        end = self.position(position)
        self.center = tuple(limit(current + before - after) for current, before, after in zip(self.center, start, end, strict=True))
        self.update()
        self.moved.emit()
        event.accept()


class WorldMap(QWidget):
    inspect = Signal(str, object)
    destination = Signal(str, int, int)
    area = Signal(str, object)

    def __init__(self, operator, directory):
        super().__init__()
        self.operator = operator
        self.store = MapStore(directory / "operator-map.sqlite3")
        self.worlds = {}
        self.connection = None
        self.generation = 0
        self.query = None
        self.viewer = uuid4()
        self.surface_at = {}
        self.checked_markers = 0
        root = QVBoxLayout(self)
        root.addWidget(heading("Live world map"))
        row = toolbar(root)
        self.world = QComboBox()
        self.world.currentIndexChanged.connect(self.reset_view)
        row.addWidget(self.world)
        action(row, "Spawn", self.reset_view)
        action(row, "Refresh", self.reload)
        action(row, "Import PNG…", self.import_png)
        action(row, "Copy selection", self.copy_selection)
        action(row, "Use in WorldEdit", self.send_area)
        selection = QCheckBox("Select area")
        selection.toggled.connect(self.select_mode)
        row.addWidget(selection)
        self.guard = QCheckBox("WorldGuard")
        self.guard.setChecked(True)
        self.guard.toggled.connect(self.reload)
        row.addWidget(self.guard)
        row.addStretch()
        self.canvas = Canvas()
        self.canvas.moved.connect(self.tick)
        self.canvas.marker_selected.connect(self.marker_info)
        self.canvas.setContextMenuPolicy(Qt.CustomContextMenu)
        self.canvas.customContextMenuRequested.connect(self.menu)
        root.addWidget(self.canvas, 1)
        self.pointer = heading("Space + drag to pan · Wheel to zoom", "muted")
        self.canvas.coordinates.connect(self.pointer.setText)
        root.addWidget(self.pointer)
        self.timer = QTimer(self, interval=600)
        self.timer.timeout.connect(self.tick)
        self.timer.start()
        operator.changed.connect(self.connected)

    def connected(self):
        if self.connection is not self.operator.connection:
            self.connection = self.operator.connection
            self.query = None
            self.worlds.clear()
            self.world.clear()
            self.reset_view()

    def select_mode(self, value):
        self.canvas.select = value
        if not value:
            self.canvas.rectangle = None
            self.canvas.update()

    def reset_view(self, *_):
        self.generation += 1
        world = self.world.currentData()
        info = self.worlds.get(world, {})
        self.canvas.center = (info.get("x", 0), info.get("z", 0))
        self.canvas.tiles.clear()
        self.canvas.overlay = None
        self.canvas.markers = []
        self.canvas.regions = []
        self.canvas.rectangle = None
        self.surface_at.clear()
        self.checked_markers = 0
        self.canvas.update()

    def reload(self, *_):
        self.surface_at.clear()
        self.checked_markers = 0
        self.tick()

    def namespace(self):
        return f"{self.connection.ssh.host.lower()}:{self.connection.ssh.bridge_port}", self.world.currentData()

    def tick(self):
        if not self.isVisible() or self.query or self.canvas.anchor is not None or not self.connection:
            return
        if not self.operator.roster.server_settings:
            return
        token = self.generation
        id = self.world.currentData()
        if id is None:
            if self.worlds.get(None):
                return

            def show(data):
                if token != self.generation:
                    return
                self.worlds = {row["world"]: row for row in data["worlds"]}
                if not self.worlds:
                    self.worlds[None] = True
                for key, row in self.worlds.items():
                    if key:
                        self.world.addItem(row["worldName"], key)
            self.request("Loading map worlds", lambda c: request_json(c, "/v1/server-map", 192 * 1024,
                         {"action": "map-worlds"}), show)
            return
        step = 2 ** max(0, round(log2(1 / self.canvas.scale)))
        interval = step * TILE_PIXELS
        low = self.canvas.position(QPointF(0, 0))
        high = self.canvas.position(QPointF(self.canvas.width(), self.canvas.height()))
        keys = [(x, z, step) for x in range(floor(low[0] / interval) * interval, floor(high[0] / interval) * interval + 1, interval)
                for z in range(floor(low[1] / interval) * interval, floor(high[1] / interval) * interval + 1, interval)]
        now = monotonic()
        missing = [key for key in keys if key not in self.canvas.tiles]
        wanted = sorted((key for key in keys if now - self.surface_at.get(key, 0) > 15),
                        key=lambda key: self.surface_at.get(key, 0))[:3]
        pins = now - self.checked_markers > 4
        namespace = self.namespace()
        cache = self.store

        def read(connection):
            cached, overlay = cache.read(namespace, missing, overlay=pins)
            requests = []
            if pins:
                requests.append({"action": "map-markers", "world": id})
            for key in wanted:
                x, z, step = key
                prior = cached.get(key)
                known = prior.revision if prior else revisions.get(key, "")
                requests.append({"action": "map-image", "world": id, "x": x, "z": z, "step": step,
                                 "width": TILE_PIXELS, "height": TILE_PIXELS,
                                 "viewer": str(uuid5(self.viewer, str(key))), "known": known})
            data = fetch_map(connection, requests, cache, namespace)
            regions = None
            if pins and guard:
                bounds = {"minX": floor(low[0]), "maxX": ceil(high[0]), "minZ": floor(low[1]), "maxZ": ceil(high[1])}
                regions = request_json(connection, "/v1/worldguard", 512 * 1024, {"world": id, "action": "wg-map", **bounds})
            return cached, data, cache.markers(namespace) if pins else None, overlay, regions

        revisions = {key: tile[1] for key, tile in self.canvas.tiles.items()}
        guard = self.guard.isChecked() and self.operator.roster.world_guard

        def show(result):
            if token != self.generation:
                return
            cached, data, pins_local, overlay, regions = result
            for key, tile in cached.items():
                self.canvas.tiles[key] = qimage(tile.image), tile.revision
            if overlay:
                self.canvas.overlay = qimage(overlay.image), overlay.x, overlay.z, overlay.step
            for item in data:
                if "markers" in item:
                    self.canvas.markers = item["markers"] + (pins_local or [])
                    self.checked_markers = monotonic()
                if key := item.get("tile"):
                    self.surface_at[key] = monotonic() - (14 if item.get("pending") else 0)
                    if frame := item.get("frame"):
                        self.canvas.tiles[key] = qimage(frame.image), frame.revision
            if regions is not None:
                self.canvas.regions = regions["regions"]
            elif not guard:
                self.canvas.regions = []
            while len(self.canvas.tiles) > 160:
                self.canvas.tiles.popitem(last=False)
            self.canvas.update()

        if wanted or pins:
            self.request("Loading map terrain", read, show)

    def request(self, label, operation, callback):
        def done(value):
            self.query = None
            callback(value)

        def failed(_error):
            self.query = None
        self.query = self.operator.run(label, operation, done, failed)

    def marker_info(self, row):
        self.inspect.emit(f"{row['name']}\n{row['type'].title()}\nX {row['x']:.1f}  Z {row['z']:.1f}", None)

    def menu(self, position):
        if not self.connection or self.world.currentData() is None:
            return
        x, z = (floor(value) for value in self.canvas.position(position))
        menu = QMenu(self)
        menu.addAction("Copy coordinates", lambda: QApplication.clipboard().setText(f"{x} {z}"))
        if self.operator.roster.world_edit:
            menu.addAction("Use as WorldEdit destination", lambda: self.destination.emit(self.world.currentData(), x, z))
        menu.addAction("Add marker…", lambda: self.marker(x, z))
        menu.exec(self.canvas.mapToGlobal(position))

    def marker(self, x, z):
        text, accepted = QInputDialog.getText(self, "Add map marker", "Name")
        if accepted and text.strip():
            change = {"id": str(uuid4()), "name": text.strip()[:80], "color": "#f5d881", "x": x, "z": z, "y": None}
            namespace = self.namespace()
            self.operator.run("Saving map marker", lambda _connection: self.store.markers(namespace, change),
                              lambda _: self.reload())

    def copy_selection(self):
        if rect := self.canvas.rectangle:
            (x1, z1), (x2, z2) = rect
            left, right = sorted((x1, x2))
            top, bottom = sorted((z1, z2))
            QApplication.clipboard().setText(
                f"{left} {top}; {right} {top}; {right} {bottom}; {left} {bottom}\n"
                f"{right - left + 1} × {bottom - top + 1} blocks")

    def send_area(self):
        if self.canvas.rectangle and self.operator.roster and self.operator.roster.world_edit:
            self.area.emit(self.world.currentData(),
                           [{"x": x, "z": z} for x, z in self.canvas.rectangle])

    def show_area(self, world, points):
        index = self.world.findData(world)
        if index < 0 or not points:
            return
        self.world.setCurrentIndex(index)
        xs, zs = [row["x"] for row in points], [row["z"] for row in points]
        left, right, top, bottom = min(xs), max(xs), min(zs), max(zs)
        self.canvas.center = (left + right) / 2, (top + bottom) / 2
        self.canvas.scale = min(8, max(1 / 32, (min(self.canvas.width(), self.canvas.height()) - 80)
                                      / max(right - left, bottom - top, 1)))
        self.canvas.rectangle = (left, top), (right, bottom)
        self.canvas.update()
        self.reload()

    def import_png(self):
        if not self.connection or self.world.currentData() is None:
            return
        path = QFileDialog.getOpenFileName(self, "Import map overlay", "", "PNG images (*.png)")[0]
        if not path:
            return
        x, okay = QInputDialog.getInt(self, "Map overlay", "Upper-left X", 0, -WORLD_BORDER, WORLD_BORDER)
        if not okay:
            return
        z, okay = QInputDialog.getInt(self, "Map overlay", "Upper-left Z", 0, -WORLD_BORDER, WORLD_BORDER)
        if not okay:
            return
        step, okay = QInputDialog.getDouble(self, "Map overlay", "Blocks per pixel", 1, .001, 4096, 3)
        if okay:
            namespace = self.namespace()
            self.operator.run("Importing map overlay", lambda _c: self.store.import_overlay(namespace, Path(path), x, z, step),
                              lambda _: self.reload())
