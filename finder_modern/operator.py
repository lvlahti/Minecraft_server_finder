"""Qt operator workspaces using the shared authenticated Bridge."""

from dataclasses import replace
from functools import partial

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QDialog, QFileDialog, QFormLayout,
                              QInputDialog, QLineEdit, QMenu, QMessageBox, QSpinBox, QVBoxLayout, QWidget)
from finder.operator_bridge import connect_ssh, fetch_bans, fetch_offline, fetch_roster, manage_player, moderate_player
from finder.operator_profiles import ServerProfile, load_profiles, save_profile, update_profiles
from finder.operator_ssh import AUTH_METHODS, PASSWORD, PRIVATE_KEY, SSHHostKeyNeeded, SSHLogin
from finder.operator_tools import archive_profile, player_details, remaining_time
from .discovery import confirm_fields
from .widgets import Rows, Table, action, heading, toolbar


class Operator(QObject):
    changed = Signal()
    status = Signal(str)

    def __init__(self, directory, jobs):
        super().__init__()
        self.jobs = jobs
        self.trust = directory / "operator-known-hosts"
        self.profiles = directory / "operator-servers.json"
        self.connection = self.roster = self.signing_in = None
        self.generation = 0
        self.refreshing = False
        self.timer = QTimer(self, interval=4000)
        self.timer.timeout.connect(self.refresh)
        self.status_text = "Disconnected"

    def report(self, text):
        self.status_text = text
        self.status.emit(text)

    def authenticate(self, login, password, on_verify, remember, done, approval=None):
        if self.signing_in or self.connection:
            return
        self.generation += 1
        generation = self.generation
        self.report("Connecting securely over SSH…")

        def success(result):
            self.signing_in = None
            connection, roster = result
            if self.generation != generation:
                connection.close()
                self.changed.emit()
                return
            self.connection, self.roster = connection, roster
            self.connected_status()
            self.timer.start()
            self.changed.emit()
            done()
            operation = partial(save_profile, self.profiles, login) if remember else partial(
                update_profiles, self.profiles, ServerProfile(replace(login, secret="")))
            self.jobs.submit("Saving SSH profile", operation)

        def failed(error):
            self.signing_in = None
            if self.generation != generation:
                self.changed.emit()
                return
            if isinstance(error, SSHHostKeyNeeded) and on_verify(error):
                self.authenticate(login, password, on_verify, remember, done, error)
                return
            self.report(str(error))
            self.changed.emit()

        self.signing_in = self.jobs.submit("Connecting to operator Bridge",
                                           partial(connect_ssh, login, password, self.trust, approval), success, failed)

    def disconnect(self):
        self.generation += 1
        self.refreshing = False
        self.timer.stop()
        previous, self.connection = self.connection, None
        self.roster = None
        if previous is not None:
            previous.close()
        self.report("Disconnected")
        self.changed.emit()

    def run(self, label, request, done=lambda _result: None, failed=None):
        connection, generation = self.connection, self.generation
        if connection is None:
            self.report("Connect to your server first.")
            return None

        def finished(value):
            if self.generation == generation:
                done(value)

        def error_report(error):
            if self.generation == generation:
                self.report(str(error))
                if failed:
                    failed(error)

        return self.jobs.submit(label, partial(request, connection), finished, error_report)

    def connected_status(self):
        roster = self.roster
        self.report(f"{roster.server} · Minecraft {roster.minecraft} · {len(roster.players)}/{roster.maximum} online")

    def refresh(self):
        if not self.connection or self.refreshing:
            return
        self.refreshing = True

        def done(roster):
            self.refreshing = False
            changed = self.roster != roster
            self.roster = roster
            self.connected_status()
            if changed:
                self.changed.emit()

        def failed(_error):
            self.refreshing = False
        self.run("Refreshing connected server", fetch_roster, done, failed)


class Connections(QWidget):
    connected = Signal()

    def __init__(self, operator):
        super().__init__()
        self.operator = operator
        self.entries = ()
        outer = QVBoxLayout(self)
        outer.addWidget(heading("Connections"))
        form = QFormLayout()
        outer.addLayout(form)
        self.saved = QComboBox()
        self.saved.currentIndexChanged.connect(self.saved_selected)
        self.host, self.username = QLineEdit(), QLineEdit()
        self.port, self.bridge = QLineEdit("22"), QLineEdit("8765")
        self.method = QComboBox()
        self.method.addItems(AUTH_METHODS)
        self.key = QLineEdit()
        self.secret, self.password = QLineEdit(), QLineEdit()
        for field in (self.secret, self.password):
            field.setEchoMode(QLineEdit.Password)
        self.remember = QCheckBox("Protect SSH credential with Windows DPAPI")
        self.remember.setChecked(True)
        for label, widget in (("Saved profile", self.saved), ("SSH host", self.host), ("Username", self.username),
                              ("SSH port", self.port), ("Bridge port", self.bridge), ("Authentication", self.method),
                              ("Private key", self.key), ("SSH password or key passphrase", self.secret),
                              ("Operator password", self.password)):
            form.addRow(label, widget)
        form.addRow(self.remember)
        row = toolbar(outer)
        self.connect_button = action(row, "Connect", self.connect_now, name="primary")
        action(row, "Disconnect", operator.disconnect)
        action(row, "Choose private key…", self.choose_key)
        action(row, "Forget profile…", self.forget)
        row.addStretch()
        self.state = heading("Disconnected", "muted")
        outer.addWidget(self.state)
        outer.addStretch()
        self.password.returnPressed.connect(self.connect_now)
        self.method.currentTextChanged.connect(self.update_inputs)
        operator.status.connect(self.state.setText)
        operator.changed.connect(self.update_inputs)
        self.load_saved()
        self.update_inputs()

    def load_saved(self):
        try:
            self.entries = load_profiles(self.operator.profiles)
        except (OSError, ValueError) as error:
            self.state.setText(str(error))
        self.saved.blockSignals(True)
        self.saved.clear()
        self.saved.addItem("New connection")
        for entry in self.entries:
            self.saved.addItem(entry.label)
        self.saved.blockSignals(False)

    def selected(self):
        index = self.saved.currentIndex() - 1
        return self.entries[index] if 0 <= index < len(self.entries) else None

    def saved_selected(self):
        if profile := self.selected():
            login = profile.login
            for field, value in ((self.host, login.host), (self.username, login.username),
                                 (self.port, str(login.port)), (self.bridge, str(login.bridge_port)), (self.key, login.key_file)):
                field.setText(value)
            self.method.setCurrentText(login.method)
            self.secret.clear()
            self.secret.setPlaceholderText("Saved credential" if profile.protected else "")
            self.password.clear()
        self.update_inputs()

    def update_inputs(self, *_):
        self.key.setEnabled(self.method.currentText() == PRIVATE_KEY)
        self.secret.setEnabled(self.method.currentText() in (PASSWORD, PRIVATE_KEY))
        self.connect_button.setEnabled(self.operator.signing_in is None and self.operator.connection is None)

    def choose_key(self):
        chosen = QFileDialog.getOpenFileName(self, "Choose SSH private key")[0]
        if chosen:
            self.method.setCurrentText(PRIVATE_KEY)
            self.key.setText(chosen)

    def connect_now(self):
        if self.operator.signing_in or self.operator.connection:
            return
        try:
            login = SSHLogin.parse(self.host.text(), self.port.text(), self.username.text(), self.bridge.text(),
                                   self.method.currentText(), self.key.text(), self.secret.text(), require_secret=False)
            profile = self.selected()
            if not login.secret and profile and profile.protected and profile.matches_ssh(login):
                login = replace(login, secret=profile.recover_ssh())
            if login.method == PASSWORD and not login.secret:
                raise ValueError("Enter the SSH password.")
            password = self.password.text()
            if not password:
                raise ValueError("Enter the Bridge operator password.")
        except (OSError, ValueError) as error:
            self.state.setText(str(error))
            return
        self.operator.authenticate(login, password, self.verify, self.remember.isChecked(), self.done)
        self.update_inputs()

    def verify(self, error):
        if error.previous is not None:
            verified, accepted = QInputDialog.getText(
                self, "SSH host key changed",
                f"{error.host}\nNew key: {error.fingerprint}\n"
                f"Previously saved: {error.fingerprint_for(error.previous)}\n\n"
                "Enter the new SHA-256 fingerprint from your hosting console or trusted SSH client.")
            return accepted and verified.strip() == error.fingerprint
        box = QMessageBox(QMessageBox.Question,
                          "Verify SSH host key", "", QMessageBox.Yes | QMessageBox.No, self)
        box.setTextFormat(Qt.PlainText)
        box.setText(f"{error.host}\n{error.key.get_name()}\n{error.fingerprint}\n\n"
                    "Compare this fingerprint with one from your hosting console or trusted server administrator.")
        box.setDefaultButton(QMessageBox.No)
        return box.exec() == QMessageBox.Yes

    def done(self):
        self.password.clear()
        self.secret.clear()
        self.update_inputs()
        self.connected.emit()

    def forget(self):
        profile = self.selected()
        if profile and QMessageBox.question(self, "Forget SSH profile", f"Forget {profile.label}?") == QMessageBox.Yes:
            self.operator.jobs.submit("Forgetting SSH profile",
                                      partial(update_profiles, self.operator.profiles, profile, forget=True),
                                      lambda _: self.load_saved())


class Players(QWidget):
    inspect = Signal(str, object)
    inventory = Signal(object, bool)
    stats = Signal(object)

    def __init__(self, operator):
        super().__init__()
        self.operator = operator
        self.offset = self.total = self.revision = 0
        self.last_connection = None
        layout = QVBoxLayout(self)
        layout.addWidget(heading("Player management"))
        row = toolbar(layout)
        self.mode = QComboBox()
        self.mode.addItems(("Online", "Offline", "Archived", "Bans"))
        self.mode.currentIndexChanged.connect(self.reset)
        row.addWidget(self.mode)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search player name or UUID")
        self.search.returnPressed.connect(self.reset)
        row.addWidget(self.search, 1)
        action(row, "Search", self.reset)
        action(row, "Refresh", self.refresh)
        self.summary = heading("", "muted")
        layout.addWidget(self.summary)
        self.model = Rows(("Player", "UUID", "Status", "Ping", "Game mode", "Role", "Time left", "Last login", "Playtime"),
                          self.value, parent=self)
        self.table = Table(self.model)
        self.table.selectionModel().selectionChanged.connect(self.selection)
        self.table.doubleClicked.connect(lambda _index: self.open_inventory())
        self.table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self.menu)
        layout.addWidget(self.table)
        row = toolbar(layout)
        action(row, "Previous", lambda: self.step(-1))
        action(row, "Next", lambda: self.step(1))
        row.addStretch()
        action(row, "Inventory", self.open_inventory)
        action(row, "Actions…", lambda: self.menu(self.table.viewport().rect().center()))
        operator.changed.connect(self.changed)

    def changed(self):
        if self.last_connection is not self.operator.connection:
            self.last_connection = self.operator.connection
            self.reset()
        elif self.mode.currentText() == "Online":
            self.online()

    def step(self, direction):
        offset = self.offset + direction * 40
        if self.mode.currentText() in ("Offline", "Archived") and 0 <= offset < self.total:
            self.offset = offset
            self.refresh()

    def reset(self, *_):
        self.offset = 0
        self.refresh()

    def online(self):
        roster = self.operator.roster
        needle = self.search.text().casefold()
        rows = tuple(player for player in (roster.players if roster else ())
                     if needle in player.name.casefold() or needle in player.uuid)
        if self.model.rows != rows:
            self.model.replace(rows)
        self.summary.setText(f"{len(rows)} matching online players")

    def refresh(self):
        self.revision += 1
        stamp, mode, offset = self.revision, self.mode.currentText(), self.offset
        roster = self.operator.roster
        self.model.replace(())
        if mode == "Online":
            self.online()
            self.operator.refresh()
            return
        if not roster or (mode == "Bans" and not roster.moderation) or (mode == "Archived" and not roster.offline_archive):
            self.summary.setText("This player list is unavailable on the connected Bridge.")
            return
        query = self.search.text().strip()

        def show(rows, total):
            if stamp == self.revision:
                self.model.replace(rows)
                self.total = total
                self.summary.setText(f"{len(rows)} displayed · {total} total")

        if mode == "Bans":
            self.operator.run("Reading bans", fetch_bans, lambda bans: show(
                [row for row in bans if query.casefold() in row.name.casefold()], len(bans)))
        else:
            self.operator.run("Reading player directory", lambda c: fetch_offline(c, offset, query, mode == "Archived"),
                              lambda result: show(result.players, result.total))

    def value(self, player, column):
        mode = self.mode.currentText()
        if mode == "Bans":
            return (player.name, player.uuid, "Banned", "", "", "", player.expires, "", player.reason)[column]
        last, role, time = player_details(player)
        ping = getattr(player, "ping_ms", getattr(player, "ping", None))
        return (player.name, player.uuid, mode, f"{ping} ms" if ping is not None else "—",
                getattr(player, "mode", ""), role, remaining_time(player), last, time)[column]

    def selection(self, *_):
        if rows := self.table.selected():
            self.inspect.emit("\n".join(f"{column}  {self.value(rows[0], index)}"
                                       for index, column in enumerate(self.model.fields)), None)

    def open_inventory(self):
        rows, roster = self.table.selected(), self.operator.roster
        mode = self.mode.currentText()
        if len(rows) == 1 and roster and mode != "Bans":
            offline = mode != "Online"
            if (roster.offline_inventory if offline else roster.inventory_read):
                self.inventory.emit(rows[0], offline)

    def menu(self, point):
        players, roster = self.table.selected(), self.operator.roster
        if not players or not roster:
            return
        menu = QMenu(self)
        mode = self.mode.currentText()
        menu.addAction("Copy UUIDs", lambda: QApplication.clipboard().setText("\n".join(p.uuid for p in players)))
        if mode == "Bans":
            if roster.moderation:
                menu.addAction("Unban…", partial(self.moderation, "unban", players))
        elif mode == "Online":
            if len(players) == 1 and roster.inventory_read:
                menu.addAction("Inventory", self.open_inventory)
            if len(players) == 1 and roster.player_status:
                menu.addAction("PlayerStatus", lambda: self.stats.emit(players[0]))
            if roster.moderation:
                for name in ("kick", "ban"):
                    menu.addAction(name.title() + "…", partial(self.moderation, name, players))
            if roster.player_management:
                for text, name, options in (("Heal and feed", "heal", {}), ("Freeze", "freeze", {"value": True}),
                                             ("Unfreeze", "freeze", {"value": False}), ("Kill…", "kill", {})):
                    menu.addAction(text, partial(self.management, name, options, players))
                modes = menu.addMenu("Game mode")
                for name in ("Survival", "Creative", "Adventure", "Spectator"):
                    modes.addAction(name, partial(self.management, "gamemode", {"mode": name.upper()}, players))
        else:
            if len(players) == 1 and roster.offline_inventory:
                menu.addAction("Saved inventory", self.open_inventory)
            if len(players) == 1 and roster.player_status:
                menu.addAction("PlayerStatus", lambda: self.stats.emit(players[0]))
            if roster.offline_archive:
                menu.addAction("Restore to Offline…" if mode == "Archived" else "Archive profiles…",
                               partial(self.archive, players, mode != "Archived"))
        menu.exec(self.table.viewport().mapToGlobal(point))

    def batch(self, title, players, operation, ask=True):
        if ask and QMessageBox.question(self, title, f"Apply to {len(players)} selected player(s)?") != QMessageBox.Yes:
            return

        def call(connection):
            failed = []
            for player in players:
                try:
                    operation(connection, player)
                except (OSError, ValueError) as error:
                    failed.append(f"{player.name}: {error}")
            return failed

        def done(failed):
            self.operator.report(f"{title} · {len(players) - len(failed)} applied · {len(failed)} failed")
            if failed:
                QMessageBox.warning(self, title, "\n".join(failed))
            self.refresh()
        self.operator.run(title, call, done)

    def moderation(self, name, players):
        reason = ""
        minutes = None
        if name != "unban":
            dialog = QDialog(self)
            dialog.setWindowTitle(name.title())
            form = QFormLayout(dialog)
            field = QLineEdit()
            form.addRow("Reason", field)
            duration = QSpinBox()
            duration.setRange(0, 525600)
            duration.setSpecialValueText("Permanent")
            if name == "ban" and self.operator.roster.extended_actions:
                form.addRow("Minutes", duration)
            if not confirm_fields(dialog, form):
                return
            reason, minutes = field.text(), duration.value() or None
        self.batch(name.title(), players, lambda c, player: moderate_player(c, name, player.uuid, reason, minutes))

    def management(self, name, options, players):
        self.batch(name.title(), players, lambda c, player: manage_player(c, name, player.uuid, options),
                   ask=len(players) > 1 or name == "kill")

    def archive(self, players, archived):
        self.batch("Change archive status", players, lambda c, player: archive_profile(c, player, archived))
