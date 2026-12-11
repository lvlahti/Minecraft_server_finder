"""Native inventory, settings, health and monitoring workspaces."""

from datetime import datetime
from functools import partial

from PySide6.QtCore import QTime, QTimer, Qt
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QFormLayout, QGridLayout, QLabel,
                              QLineEdit, QInputDialog, QMessageBox, QPushButton, QSpinBox, QTimeEdit,
                              QVBoxLayout, QWidget)
from finder.monitoring import AlertSettings, Monitor
from finder.operator_bridge import (clear_inventory, fetch_inventory, fetch_offline_inventory, get_server_settings,
                                    move_inventory, request_json, trash_inventory)
from finder.player_status import CATEGORIES, PERIODS, category_view, fetch_status, live_view
from finder.world_time import clock_to_ticks, world_clock
from .discovery import confirm_fields
from .widgets import Rows, Table, action, heading, toolbar


class Inventory(QWidget):
    def __init__(self, operator, player, offline):
        super().__init__()
        self.operator, self.player, self.offline = operator, player, offline
        self.connection = operator.connection
        self.snapshot = None
        self.source = None
        self.buttons = {}
        root = QVBoxLayout(self)
        root.addWidget(heading(f"{player.name} · {'Saved inventory' if offline else 'Live inventory'}"))
        self.help = heading("Read-only" if offline else "Click a source slot and then a destination.", "muted")
        root.addWidget(self.help)
        self.grid = QGridLayout()
        root.addLayout(self.grid)
        row = toolbar(root)
        action(row, "Refresh", self.refresh)
        self.trash_button = action(row, "Delete selected item…", self.trash)
        self.clear_button = action(row, "Clear inventory…", self.clear)
        row.addStretch()
        root.addStretch()
        operator.changed.connect(self.controls)
        self.controls()
        self.refresh()

    def available(self):
        return self.connection is not None and self.connection is self.operator.connection and self.operator.roster

    def can_edit(self):
        return bool(self.available() and not self.offline and self.operator.roster.inventory_write
                    and self.snapshot and self.snapshot.revision)

    def controls(self):
        roster = self.operator.roster
        self.trash_button.setEnabled(self.can_edit() and self.source is not None and roster.inventory_trash)
        self.clear_button.setEnabled(self.can_edit() and roster.inventory_clear)
        if not self.available():
            self.snapshot = self.source = None
            for button in self.buttons.values():
                button.setText("")
                button.setToolTip("")
                button.setEnabled(False)
            self.help.setText("The inventory belongs to a disconnected server.")

    def refresh(self):
        if self.available():
            service = fetch_offline_inventory if self.offline else fetch_inventory
            self.operator.run("Reading inventory", lambda c: service(c, self.player.uuid), self.fill)

    def fill(self, snapshot):
        self.snapshot, self.source = snapshot, None
        for button in self.buttons.values():
            self.grid.removeWidget(button)
            button.deleteLater()
        self.buttons.clear()
        for slot in snapshot.slots:
            if not 0 <= slot.index <= 40:
                continue
            column = slot.index % 9 if slot.index <= 35 else 10
            row = (slot.index // 9 - 1) % 4 if slot.index <= 35 else slot.index - 36
            label = slot.name or slot.item or "—"
            if slot.amount > 1:
                label = f"{label} ×{slot.amount}"
            button = QPushButton(label[:20])
            button.setToolTip(f"{slot.section} {slot.slot} · {label}")
            button.setMinimumHeight(48)
            button.clicked.connect(partial(self.click, slot.index))
            self.grid.addWidget(button, row, column)
            self.buttons[slot.index] = button
        self.controls()

    def click(self, index):
        if not self.can_edit():
            return
        if self.source is None:
            if any(slot.index == index and slot.item and slot.amount for slot in self.snapshot.slots):
                self.source = index
                self.buttons[index].setStyleSheet("border: 2px solid #58ae82;")
                self.controls()
        elif self.source == index:
            self.source = None
            self.buttons[index].setStyleSheet("")
            self.controls()
        else:
            self.mutate("Moving item", move_inventory, self.source, index)

    def mutate(self, label, operation, *args):
        if not self.can_edit():
            return
        revision = self.snapshot.revision
        self.snapshot = None
        self.controls()
        self.operator.run(label, lambda c: operation(c, self.player.uuid, revision, *args),
                          self.fill, lambda _error: self.refresh())

    def trash(self):
        if self.source is not None and QMessageBox.question(self, "Delete item", "Delete the selected item?") == QMessageBox.Yes:
            self.mutate("Deleting item", trash_inventory, self.source)

    def clear(self):
        if QMessageBox.question(self, "Clear inventory", f"Clear all items for {self.player.name}?") == QMessageBox.Yes:
            self.mutate("Clearing inventory", clear_inventory)


class Health(QWidget):
    def __init__(self, operator):
        super().__init__()
        self.operator = operator
        self.request = None
        self.connection = None
        root = QVBoxLayout(self)
        root.addWidget(heading("Server health"))
        bar = toolbar(root)
        action(bar, "Refresh", self.refresh)
        bar.addStretch()
        self.state = heading("Connect to a server to read health metrics.", "muted")
        root.addWidget(self.state)
        self.metrics = heading("", "reading")
        root.addWidget(self.metrics)
        self.model = Rows(("Time", "Level", "Plugin"), lambda row, c: row.get(("time", "level", "plugin")[c], ""), parent=self)
        root.addWidget(Table(self.model), 1)
        self.timer = QTimer(self, interval=6000)
        self.timer.timeout.connect(self.refresh)
        self.timer.start()

    def refresh(self):
        if self.connection is not self.operator.connection:
            self.connection = self.operator.connection
            self.request = None
            self.metrics.clear()
            self.model.replace(())
        if not self.isVisible() or self.request or not self.operator.connection:
            return
        if not self.operator.roster.server_settings:
            self.state.setText("Server settings access is disabled.")
            return

        def show(data):
            self.request = None
            ticks = " / ".join(f"{item:.2f}" for item in data.get("tps", []))
            mspt = f"{data['mspt']:.2f} ms" if "mspt" in data else "Unavailable"
            heap = f"{data['heapUsed'] / 2**20:.0f} / {data['heapMax'] / 2**20:.0f} MiB"
            disk = f"{data['diskAvailable']/2**30:.1f} GiB free" if "diskAvailable" in data else "Unavailable"
            self.metrics.setText(f"TPS (1 / 5 / 15 min)  {ticks or 'Unavailable'}\nMSPT  {mspt}\nHeap  {heap}\nDisk  {disk}")
            self.model.replace(data.get("pluginEvents", []))
            self.state.setText(f"Updated {data.get('serverTime', '')}")

        def failed(error):
            self.request = None
            self.state.setText(str(error))

        self.request = self.operator.run("Reading server health",
                        lambda c: request_json(c, "/v1/server-health", 16 * 1024, {"action": "server-health"}),
                        show, failed)


class Settings(QWidget):
    def __init__(self, operator):
        super().__init__()
        self.operator = operator
        self.snapshot = None
        self.connection = None
        root = QVBoxLayout(self)
        root.addWidget(heading("Server settings"))
        toolbar_row = toolbar(root)
        action(toolbar_row, "Read settings", self.refresh)
        toolbar_row.addStretch()
        self.caption = heading("Connect through SSH to edit server settings.", "muted")
        root.addWidget(self.caption)
        form = QFormLayout()
        root.addLayout(form)
        self.world = QComboBox()
        self.world.currentIndexChanged.connect(self.select_world)
        self.ticks = QLineEdit()
        self.freeze = QCheckBox("Freeze ticks")
        self.pvp, self.keep, self.whitelist = QCheckBox(), QCheckBox(), QCheckBox()
        self.weather = QComboBox()
        self.weather.addItems(("Clear", "Rain", "Thunder"))
        self.difficulty = QComboBox()
        self.difficulty.addItems(("Peaceful", "Easy", "Normal", "Hard"))
        self.gamemode = QComboBox()
        self.gamemode.addItems(("Survival", "Creative", "Adventure", "Spectator"))
        self.time = QTimeEdit()
        self.time.setDisplayFormat("h:mm AP")
        changes = (
            ("Tick rate", self.ticks, "tick-rate", lambda: float(self.ticks.text()), False),
            ("Freeze server ticks", self.freeze, "freeze-ticks", self.freeze.isChecked, False),
            ("Default game mode", self.gamemode, "default-game-mode", lambda: self.gamemode.currentText().upper(), False),
            ("Whitelist", self.whitelist, "whitelist-enabled", self.whitelist.isChecked, False),
            ("World PvP", self.pvp, "pvp", self.pvp.isChecked, True),
            ("Keep inventory", self.keep, "keep-inventory", self.keep.isChecked, True),
            ("Weather", self.weather, "weather", lambda: self.weather.currentText().lower(), True),
            ("Difficulty", self.difficulty, "difficulty", lambda: self.difficulty.currentText().upper(), True),
            ("World time", self.time, "time", self.world_ticks, True),
        )
        self.form_controls = []
        form.addRow("World", self.world)
        for label, control, name, value, world in changes:
            from PySide6.QtWidgets import QHBoxLayout
            row = QHBoxLayout()
            row.addWidget(control)
            button = action(row, "Apply", lambda _checked=False, key=name, read=value, scoped=world: self.apply(key, read, scoped))
            self.form_controls.append(button)
            form.addRow(label, row)
        root.addWidget(heading("Whitelist members", "section"))
        self.whitelist_model = Rows(("Player", "UUID"), lambda player, col: (player.name, player.uuid)[col], parent=self)
        self.whitelist_table = Table(self.whitelist_model)
        root.addWidget(self.whitelist_table, 1)
        whitelist_actions = toolbar(root)
        self.add_member_button = action(whitelist_actions, "Add player…", self.add_member)
        self.remove_member_button = action(whitelist_actions, "Remove player…", self.remove_members)
        whitelist_actions.addStretch()
        self.whitelist_table.selectionModel().selectionChanged.connect(self.controls)
        self.controls()
        operator.changed.connect(self.controls)

    def controls(self, *_):
        if self.connection is not self.operator.connection:
            self.snapshot = None
            self.connection = self.operator.connection
            self.world.clear()
            self.whitelist_model.replace(())
            self.caption.setText("Read settings from the connected server." if self.connection
                                 else "Connect through SSH to edit server settings.")
        for button in self.form_controls:
            button.setEnabled(self.snapshot is not None)
        available = self.snapshot is not None and self.snapshot.whitelist_enabled is not None
        self.add_member_button.setEnabled(available)
        self.remove_member_button.setEnabled(available and bool(self.whitelist_table.selected()))

    def refresh(self):
        if self.operator.roster and self.operator.roster.server_settings:
            self.operator.run("Reading server settings", get_server_settings, self.show_snapshot)

    def show_snapshot(self, snapshot):
        self.snapshot = snapshot
        selected = self.world.currentData()
        self.world.blockSignals(True)
        self.world.clear()
        for world in snapshot.worlds:
            self.world.addItem(world.name, world.uuid)
        match = self.world.findData(selected)
        if match >= 0:
            self.world.setCurrentIndex(match)
        self.world.blockSignals(False)
        self.ticks.setText(f"{snapshot.tick_rate:g}")
        self.freeze.setChecked(snapshot.frozen)
        self.whitelist.setChecked(bool(snapshot.whitelist_enabled))
        self.whitelist_model.replace(snapshot.whitelisted)
        self.gamemode.setCurrentText(snapshot.default_game_mode.title())
        self.select_world()
        self.caption.setText("Settings reflect the connected server.")
        self.controls()

    def select_world(self, *_):
        if not self.snapshot:
            return
        world = next((row for row in self.snapshot.worlds if row.uuid == self.world.currentData()), None)
        if world:
            self.pvp.setChecked(world.pvp)
            self.keep.setChecked(world.keep_inventory)
            self.weather.setCurrentText(world.weather.title())
            self.difficulty.setCurrentText(world.difficulty.title())
            self.time.setTime(QTime(*world_clock(world.time)))

    def world_ticks(self):
        time = self.time.time()
        return clock_to_ticks(time.hour() % 12 or 12, time.minute(), "AM" if time.hour() < 12 else "PM")

    def add_member(self):
        name, accepted = QInputDialog.getText(self, "Add whitelist player", "Minecraft username")
        name = name.strip()
        if accepted and name:
            self.apply("whitelist-add", lambda: name, False)

    def remove_members(self):
        members = self.whitelist_table.selected()
        if not members or not self.snapshot or not self.operator.roster.server_settings:
            return
        answer = QMessageBox.question(self, "Remove whitelist access", f"Remove {len(members)} selected player(s)?")
        if answer != QMessageBox.Yes:
            return

        def remove(connection):
            for player in members:
                get_server_settings(connection, {"setting": "whitelist-remove", "value": player.uuid})
            return get_server_settings(connection)

        self.operator.run("Removing whitelist access", remove, self.show_snapshot,
                          lambda error: (self.caption.setText(str(error)), self.refresh()))

    def apply(self, key, value, scoped):
        if not self.snapshot or not self.operator.roster.server_settings:
            return
        try:
            payload = {"setting": key, "value": value()}
        except ValueError:
            self.caption.setText("Enter a valid number.")
            return
        if scoped:
            payload["world"] = self.world.currentData()
            if not payload["world"]:
                return
        self.operator.run("Saving server settings", lambda c: get_server_settings(c, payload), self.show_snapshot)


class Statistics(QWidget):
    def __init__(self, operator):
        super().__init__()
        self.operator = operator
        self.target = None
        self.connection = None
        root = QVBoxLayout(self)
        root.addWidget(heading("PlayerStatus"))
        self.status = heading("Choose a player in Player management.", "muted")
        root.addWidget(self.status)
        row = toolbar(root)
        self.category, self.period = QComboBox(), QComboBox()
        self.category.addItems((*CATEGORIES, "Live status"))
        self.period.addItems(PERIODS)
        row.addWidget(self.category)
        row.addWidget(self.period)
        action(row, "Refresh", self.refresh)
        row.addStretch()
        self.model = Rows(("Metric", "Value"), lambda item, c: str(item[c]), parent=self)
        root.addWidget(Table(self.model), 1)
        self.category.currentIndexChanged.connect(self.refresh)
        self.period.currentIndexChanged.connect(self.refresh)
        self.revision = 0
        operator.changed.connect(self.clear_disconnected)

    def clear_disconnected(self):
        if self.connection is self.operator.connection:
            return
        self.connection = self.operator.connection
        self.target = None
        self.revision += 1
        self.model.replace(())
        self.status.setText("Choose a player in Player management.")

    def choose(self, player):
        self.revision += 1
        self.model.replace(())
        self.target = player
        self.connection = self.operator.connection
        self.status.setText(f"{player.name} · {player.uuid}")
        self.refresh()

    def refresh(self, *_):
        if not self.target or self.connection is not self.operator.connection or not self.operator.roster or not self.operator.roster.player_status:
            return
        self.revision += 1
        token = self.revision
        category, period, uuid = self.category.currentText(), PERIODS[self.period.currentText()], self.target.uuid

        def read(connection):
            caps = fetch_status(connection, {"action": "capabilities"})
            if category == "Live status":
                data = fetch_status(connection, {"action": "live", "player": uuid})
                return [(name, value) for name, value in live_view(data, caps.get("auditAllowed", False))]
            result = fetch_status(connection, {"action": "summary", "player": uuid,
                                  "period": period, "metrics": list(CATEGORIES[category].metrics)})
            return category_view(category, result, caps)

        def show(data):
            if token == self.revision:
                self.model.replace(data)
        self.operator.run("Reading player statistics", read, show)


class Monitoring(QWidget):
    def __init__(self, directory):
        super().__init__()
        self.monitor = Monitor(directory / "monitoring.sqlite3")
        root = QVBoxLayout(self)
        root.addWidget(heading("Monitoring"))
        row = toolbar(root)
        action(row, "Stop selected", self.stop)
        row.addStretch()
        self.alerts = heading("", "muted")
        root.addWidget(self.alerts)
        self.model = Rows(("Server", "Edition", "Monitoring", "Last checked", "Avg ping", "Peak players"),
                          self.values, parent=self)
        self.table = Table(self.model)
        root.addWidget(self.table, 1)
        self.timer = QTimer(self, interval=1000)
        self.timer.timeout.connect(self.refresh)
        self.timer.start()

    def watch(self, server):
        dialog = QDialog(self)
        dialog.setWindowTitle("Monitor " + server.address)
        form = QFormLayout(dialog)
        interval = QSpinBox()
        interval.setRange(15, 3600)
        interval.setValue(60)
        offline, recovery, room = QCheckBox(), QCheckBox(), QCheckBox()
        for name, item in (("Check interval (s)", interval), ("Alert on downtime", offline),
                           ("Alert on recovery", recovery), ("Alert when a player slot opens", room)):
            form.addRow(name, item)
        if confirm_fields(dialog, form):
            self.monitor.start(server.endpoint, server.address, interval.value(),
                               AlertSettings(offline.isChecked(), recovery.isChecked(), room.isChecked()))
            self.refresh()

    def refresh(self):
        messages = self.monitor.poll()
        if messages:
            self.alerts.setText("\n".join(messages))
        if self.isVisible():
            rows = tuple(self.monitor.store.summaries().values())
            if rows != self.model.rows:
                self.model.replace(rows)

    def stop(self):
        for summary in self.table.selected():
            self.monitor.stop(summary.endpoint)
        self.refresh()

    def values(self, summary, index):
        when = datetime.fromtimestamp(summary.last_checked).strftime("%Y-%m-%d %H:%M") if summary.last_checked else "—"
        ping = f"{summary.average_ping:.1f} ms" if summary.average_ping is not None else "—"
        return (summary.endpoint.address, summary.endpoint.edition, self.monitor.status(summary.endpoint), when,
                ping, summary.peak_players if summary.peak_players is not None else "—")[index]
