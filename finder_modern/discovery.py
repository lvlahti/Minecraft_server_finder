"""Paged discovery and Java saved servers built on the shared Finder models."""

from dataclasses import replace
from datetime import datetime
from functools import partial
from pathlib import Path
from threading import Event
from time import monotonic

from PySide6.QtCore import QItemSelectionModel, Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout,
    QGridLayout, QGroupBox, QInputDialog, QLabel, QLineEdit, QMenu, QMessageBox,
    QProgressBar, QSpinBox, QPlainTextEdit, QVBoxLayout, QWidget,
)

from finder.library import ServerLibrary, ServerNotes
from finder.minecraft import (add_java_servers, default_game_directory, edit_java_server,
                               load_java_servers, open_bedrock, remove_java_servers)
from finder.models import DEFAULT_BEDROCK_PORT, DEFAULT_JAVA_PORT, DEFAULT_TIMEOUT_MS, DEFAULT_WORKERS, ScanOptions
from finder.results import ResultFilters, ResultStore
from finder.scanner import ScanSession
from finder.snapshots import load_scan, save_scan
from finder.storage import ScanRecord, export_csv, load_records, save_record
from finder.usage import format_bytes, working_set_bytes

from .widgets import Rows, Table, action, heading, picture, toolbar


SORT_FIELDS = ("address", "edition", "version", "players", "ping", "motd")


class Discovery(QWidget):
    inspect = Signal(str, object)
    monitor = Signal(object)
    active = Signal(str)

    def __init__(self, directory, jobs, settings):
        super().__init__()
        self.jobs = jobs
        self.history_path = directory / "history.sqlite3"
        self.library = ServerLibrary(directory / "server-notes.sqlite3")
        self.settings = settings
        self.store = None
        self.session = None
        self.options = None
        self.started = None
        self.clock = 0
        self.paused = False
        self.seen = 0
        self.total = 0
        self.sort_field = None
        self.descending = False
        self.cursors = [None]
        self.generation = 0
        self.page_job = None
        self.file_job = None
        self.cancel_io = Event()
        self.icons = {}
        self.filters = ResultFilters()
        self.setup()

    def setup(self):
        root = QVBoxLayout(self)
        root.addWidget(heading("Server Finder"))
        form = QGroupBox("Scan configuration")
        root.addWidget(form)
        grid = QGridLayout(form)
        self.first = QLineEdit("127.0.0.1")
        self.last = QLineEdit("127.0.0.1")
        self.java, self.bedrock, self.custom = QCheckBox("Java"), QCheckBox("Bedrock"), QCheckBox("Custom port")
        self.java.setChecked(True)
        self.bedrock.setChecked(True)
        self.java_port = QLineEdit(str(DEFAULT_JAVA_PORT))
        self.bedrock_port = QLineEdit(str(DEFAULT_BEDROCK_PORT))
        self.custom_port = QLineEdit()
        self.timeout = QLineEdit(str(DEFAULT_TIMEOUT_MS))
        self.workers = QLineEdit(str(DEFAULT_WORKERS))
        for row, col, label, widget in (
            (0, 0, "Start IP or CIDR", self.first), (0, 2, "End IPv4", self.last),
            (2, 0, "Timeout (ms)", self.timeout), (2, 2, "Parallel IPs", self.workers),
        ):
            item = QLabel(label)
            item.setBuddy(widget)
            grid.addWidget(item, row, col)
            grid.addWidget(widget, row, col + 1)
        ports = toolbar_proxy(grid, 1)
        for toggle, field in ((self.java, self.java_port), (self.bedrock, self.bedrock_port),
                              (self.custom, self.custom_port)):
            ports.addWidget(toggle)
            field.setMaximumWidth(78)
            field.setAccessibleName(toggle.text() + " port")
            ports.addWidget(field)
            toggle.toggled.connect(self.controls)

        buttons = toolbar(root)
        self.start_button = action(buttons, "Start scan", self.start, name="primary")
        self.pause_button = action(buttons, "Pause", self.pause)
        self.stop_button = action(buttons, "Stop", self.stop)
        self.refresh_button = action(buttons, "Refresh", self.refresh)
        buttons.addStretch()
        self.open_button = action(buttons, "Open scan…", self.open_scan)
        self.save_button = action(buttons, "Save scan…", self.save)
        self.export_button = action(buttons, "Export CSV…", self.export)
        self.progress = QProgressBar()
        self.progress.setRange(0, 1000)
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(5)
        root.addWidget(self.progress)
        self.metrics = heading("Ready", "muted")
        root.addWidget(self.metrics)

        search = toolbar(root)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search address, version, MOTD, notes")
        self.search.setAccessibleName("Search scan results")
        search.addWidget(self.search, 1)
        action(search, "Filters…", self.edit_filters)
        action(search, "Clear", self.clear_filters)
        self.search.textChanged.connect(self.search_changed)
        self.first.textChanged.connect(self.controls)
        self.model = Rows(("Address", "Edition", "Version", "Players", "Ping", "Server message"), self.value, self.icon, self)
        self.table = Table(self.model)
        self.table.horizontalHeader().setSortIndicatorShown(False)
        self.table.horizontalHeader().sectionClicked.connect(self.sort)
        self.table.selectionModel().selectionChanged.connect(self.selection_changed)
        self.table.doubleClicked.connect(lambda _index: self.show_players())
        self.table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self.menu)
        state = self.settings.value("finder/header")
        if state is not None:
            self.table.horizontalHeader().restoreState(state)
        root.addWidget(self.table, 1)
        paging = toolbar(root)
        self.previous = action(paging, "Previous", self.back)
        self.next = action(paging, "Next", self.forward)
        self.live = action(paging, "Live results", self.reset_page)
        self.page_label = heading("", "muted")
        paging.addWidget(self.page_label)
        paging.addStretch()
        self.timer = QTimer(self, interval=250)
        self.timer.timeout.connect(self.poll)
        self.timer.start()
        self.debounce = QTimer(self, singleShot=True, interval=250)
        self.debounce.timeout.connect(self.reset_page)
        self.controls()

    def controls(self):
        busy = self.session is not None
        reading = self.file_job is not None or self.page_job is not None
        self.start_button.setEnabled(not busy and not reading)
        self.pause_button.setEnabled(busy)
        self.pause_button.setText("Resume" if self.paused else "Pause")
        self.stop_button.setEnabled(busy)
        self.refresh_button.setEnabled(not busy and not reading and self.seen > 0)
        self.open_button.setEnabled(not busy and not reading)
        self.save_button.setEnabled(not busy and not reading and self.options is not None)
        self.export_button.setEnabled(not reading and self.seen > 0)
        for control in (self.first, self.java, self.bedrock, self.custom, self.timeout, self.workers):
            control.setEnabled(not busy)
        self.last.setEnabled(not busy and "/" not in self.first.text())
        self.java_port.setEnabled(not busy and self.java.isChecked() and not self.custom.isChecked())
        self.bedrock_port.setEnabled(not busy and self.bedrock.isChecked() and not self.custom.isChecked())
        self.custom_port.setEnabled(not busy and self.custom.isChecked())
        self.previous.setEnabled(len(self.cursors) > 1 and self.page_job is None)
        self.next.setEnabled(len(self.cursors) * page_size() < self.total and self.page_job is None)

    def start(self):
        if self.session or self.file_job or self.page_job:
            return
        try:
            options = ScanOptions.parse(
                self.first.text(), self.last.text(), self.java_port.text() if self.java.isChecked() else None,
                self.bedrock_port.text() if self.bedrock.isChecked() else None, self.timeout.text(),
                self.workers.text(), custom_port=self.custom_port.text() if self.custom.isChecked() else None,
            )
        except ValueError as error:
            QMessageBox.warning(self, "Scan configuration", str(error))
            return
        self.replace_store(ResultStore(self.library), options, 0)
        self.begin(ScanSession(options, self.store))

    def begin(self, session):
        self.session = session
        self.started, self.clock, self.paused = datetime.now().isoformat(timespec="seconds"), monotonic(), False
        self.session.start()
        self.controls()

    def refresh(self, selected=False):
        if not self.seen or self.session or not self.store:
            return
        rows = tuple(row.id for row in self.table.selected()) if selected else ()
        if selected and not rows:
            return
        try:
            timeout = int(self.timeout.text())
            workers = int(self.workers.text())
            from finder.models import MAX_TIMEOUT_MS, MAX_WORKERS, bounded_int
            timeout = bounded_int(str(timeout), "Timeout", 1, MAX_TIMEOUT_MS)
            workers = bounded_int(str(workers), "Parallel IPs", 1, MAX_WORKERS)
        except ValueError as error:
            QMessageBox.warning(self, "Refresh", str(error))
            return
        config = replace(self.options, timeout_ms=timeout, workers=workers)
        self.begin(ScanSession(config, self.store, refresh_count=self.seen, refresh_rows=rows))

    def pause(self):
        if self.session:
            self.paused = not self.paused
            self.session.pause(self.paused)
            self.controls()

    def stop(self):
        if self.session:
            self.session.stop()

    def poll(self):
        if not self.session:
            return
        session = self.session
        progress = session.progress()
        refresh = session.refresh_count is not None
        target = (len(session.refresh_rows) or session.refresh_count) if refresh else session.options.size
        elapsed = int(monotonic() - self.clock)
        state = progress.outcome or ("Paused" if self.paused else "Refreshing" if refresh else "Scanning")
        memory = working_set_bytes()
        memory_label = format_bytes(memory) if memory is not None else "N/A"
        message = (f"{state}  ·  {progress.checked:,}/{target:,} checked  ·  {progress.found:,} found  ·  "
                   f"{elapsed}s  ·  {format_bytes(progress.sent + progress.received)} traffic  ·  "
                   f"{memory_label} RAM")
        self.metrics.setText(message)
        self.progress.setValue(min(1000, int(progress.checked * 1000 / target)))
        if not refresh and progress.found != self.seen:
            self.seen = progress.found
            if len(self.cursors) == 1:
                self.read()
        if progress.outcome is not None:
            self.session = None
            if not refresh:
                record = ScanRecord(self.started, session.options, progress.checked, progress.found, elapsed, state)
                self.jobs.submit("Saving scan history", partial(save_record, self.history_path, record))
            self.read()
            self.active.emit(progress.error or message)
            self.controls()

    def replace_store(self, store, options, found):
        if self.store:
            self.store.close()
        self.store, self.options, self.seen = store, options, found
        self.icons.clear()
        self.model.replace([])
        self.reset_page()

    def set_options(self, options):
        self.first.setText(str(options.first))
        self.last.setText(str(options.last))
        self.java.setChecked(options.java_port is not None)
        self.bedrock.setChecked(options.bedrock_port is not None)
        self.java_port.setText(str(options.java_port or DEFAULT_JAVA_PORT))
        self.bedrock_port.setText(str(options.bedrock_port or DEFAULT_BEDROCK_PORT))
        self.custom.setChecked(False)
        self.timeout.setText(str(options.timeout_ms))
        self.workers.setText(str(options.workers))

    def read(self):
        if self.store is None or self.page_job is not None:
            return
        stamp, through_id = self.generation, self.seen
        wanted = tuple(row.id for row in self.table.selected())
        filters = replace(self.filters, text=self.search.text().strip())

        def done(result):
            self.page_job = None
            if stamp == self.generation:
                rows, self.total = result
                self.model.replace(rows)
                if wanted:
                    self.table.clearSelection()
                    for index, row in enumerate(rows):
                        if row.id in wanted:
                            model_index = self.model.index(index, 0)
                            self.table.selectionModel().select(model_index, QItemSelectionModel.Select | QItemSelectionModel.Rows)
                self.page_label.setText(f"Page {len(self.cursors)} · {self.total:,} results")
            self.controls()
            if stamp != self.generation or len(self.cursors) == 1 and through_id != self.seen:
                self.read()

        def failed(error):
            self.page_job = None
            self.active.emit(str(error))
            self.controls()

        self.page_job = self.jobs.submit("Reading scan results", partial(
            self.store.read_page, through_id, sort=self.sort_field, reverse=self.descending,
            after=self.cursors[-1], filters=filters), done, failed)
        self.controls()

    def reset_page(self):
        self.cursors = [None]
        self.generation += 1
        self.read()
        self.controls()

    def search_changed(self):
        self.debounce.start()

    def sort(self, column):
        field = SORT_FIELDS[column]
        self.descending = not self.descending if self.sort_field == field else False
        self.sort_field = field
        self.table.horizontalHeader().setSortIndicatorShown(True)
        self.table.horizontalHeader().setSortIndicator(column, Qt.DescendingOrder if self.descending else Qt.AscendingOrder)
        self.reset_page()

    def forward(self):
        if self.model.rows and self.page_job is None:
            self.cursors.append(self.model.rows[-1].key)
            self.generation += 1
            self.read()

    def back(self):
        if len(self.cursors) > 1 and self.page_job is None:
            self.cursors.pop()
            self.generation += 1
            self.read()

    def file_task(self, label, operation, done=lambda _result: None):
        def completed(result):
            self.file_job = None
            done(result)
            self.controls()

        def failed(error):
            self.file_job = None
            self.active.emit(str(error))
            self.controls()
        self.file_job = self.jobs.submit(label, operation, completed, failed)
        self.controls()

    def open_scan(self):
        if self.session or self.page_job or self.file_job:
            return
        path = QFileDialog.getOpenFileName(self, "Open saved scan", "", "Finder scan (*.mcsf *.jsonl);;All files (*)")[0]
        if path:
            def opened(result):
                self.set_options(result.options)
                self.replace_store(result.store, result.options, result.found)
                self.metrics.setText(f"Saved scan · {result.found:,} results")
            self.file_task("Opening scan", partial(load_scan, Path(path), self.library, self.cancel_io), opened)

    def save(self):
        if not self.store or self.session or self.file_job:
            return
        path = QFileDialog.getSaveFileName(self, "Save scan", "scan.mcsf", "Finder scan (*.mcsf)")[0]
        if path:
            self.file_task("Saving scan", partial(save_scan, Path(path), self.store, self.seen, self.options, self.cancel_io),
                           lambda _: self.active.emit("Scan saved."))

    def export(self):
        if not self.store or self.file_job:
            return
        path = QFileDialog.getSaveFileName(self, "Export scan results", "servers.csv", "CSV (*.csv)")[0]
        if path:
            def write():
                export_csv(Path(path), self.store.servers(self.seen, self.sort_field, self.descending, self.cancel_io),
                           self.cancel_io)
            self.file_task("Exporting results", write, lambda _: self.active.emit("CSV exported."))

    def edit_filters(self):
        dialog = QDialog(self)
        dialog.setWindowTitle("Server filters")
        form = QFormLayout(dialog)
        edition = QComboBox()
        edition.addItems(("", "Java", "Bedrock"))
        edition.setCurrentText(self.filters.edition)
        version = QLineEdit(self.filters.version)
        ping = QSpinBox()
        ping.setRange(0, 120_000)
        ping.setSpecialValueText("Any")
        ping.setValue(self.filters.max_ping or 0)
        players = QSpinBox()
        players.setRange(0, 1_000_000)
        players.setSpecialValueText("Any")
        players.setValue(self.filters.min_players or 0)
        free, favorite = QCheckBox(), QCheckBox()
        free.setChecked(self.filters.free_slots)
        favorite.setChecked(self.filters.favorites)
        tag = QLineEdit(self.filters.tag)
        for label, field in (("Edition", edition), ("Version contains", version), ("Max ping", ping),
                             ("Min players", players), ("Free slots", free), ("Favorites only", favorite), ("Tag", tag)):
            form.addRow(label, field)
        if confirm_fields(dialog, form):
            self.filters = ResultFilters(edition=edition.currentText(), version=version.text(),
                                         max_ping=ping.value() or None, min_players=players.value() or None,
                                         free_slots=free.isChecked(), favorites=favorite.isChecked(), tag=tag.text())
            self.reset_page()

    def clear_filters(self):
        self.search.clear()
        self.filters = ResultFilters()
        self.reset_page()

    def selection_changed(self, *_):
        selected = self.table.selected()
        if not selected:
            return
        row = selected[0]
        status = row.server
        info = (f"{status.address}\n{status.edition} · {status.version or 'Unknown version'}\n"
                f"{self.value(row, 3)} players · {self.value(row, 4)}\n\n{status.motd}\n\n{row.notes.note}")
        self.inspect.emit(info.strip(), picture(status.icon_png, 64))

    def icon(self, row):
        raw = row.server.icon_png
        if raw and raw not in self.icons:
            if len(self.icons) >= 120:
                self.icons.pop(next(iter(self.icons)))
            self.icons[raw] = picture(raw, 24)
        return self.icons.get(raw)

    @staticmethod
    def value(row, column):
        status = row.server
        players = f"{status.players_online}/{status.players_max}" if status.players_online is not None else "—"
        return (status.address, status.edition, status.version, players,
                f"{status.ping_ms} ms" if status.ping_ms is not None and status.responding else "—",
                status.motd)[column]

    def menu(self, point):
        if not self.table.selected():
            return
        menu = QMenu(self)
        for label, slot in (("Copy addresses", self.copy), ("Published player names", self.show_players),
                            ("Refresh selected", lambda: self.refresh(True)), ("Edit notes and tags…", self.notes),
                            ("Add to Minecraft…", self.add_to_game),
                            ("Monitor server…", lambda: self.monitor.emit(self.table.selected()[0].server))):
            item = menu.addAction(label)
            item.triggered.connect(slot)
        menu.exec(self.table.viewport().mapToGlobal(point))

    def copy(self):
        QApplication.clipboard().setText("\n".join(row.server.address for row in self.table.selected()))

    def show_players(self):
        selected = self.table.selected()
        if not selected:
            return
        status = selected[0].server
        players = status.player_list
        names = [f"{person.name}  {person.uuid or ''}".strip() for person in players.players]
        QMessageBox.information(self, "Published player names",
                                f"{len(names)} names / {status.players_online if status.players_online is not None else 'unknown'} online\n\n"
                                + ("\n".join(names) if names else "Player list unavailable."))

    def notes(self):
        row = self.table.selected()[0]
        dialog = QDialog(self)
        dialog.setWindowTitle(row.server.address)
        form = QFormLayout(dialog)
        favorite = QCheckBox()
        favorite.setChecked(row.notes.favorite)
        tags = QLineEdit(row.notes.tags)
        note = QPlainTextEdit(row.notes.note)
        form.addRow("Favorite", favorite)
        form.addRow("Tags", tags)
        form.addRow("Note", note)
        if confirm_fields(dialog, form):
            record = ServerNotes(favorite.isChecked(), tags.text()[:300], note.toPlainText()[:4000])
            self.jobs.submit("Saving notes", partial(self.library.save, row.server.endpoint, record),
                             lambda _: self.reset_page())

    def add_to_game(self):
        servers = tuple(row.server for row in self.table.selected())
        java = tuple(row for row in servers if row.edition == "Java")
        bedrock = tuple(row for row in servers if row.edition == "Bedrock")
        if java:
            path = self.settings.value("java/directory", str(default_game_directory()))
            directory = QFileDialog.getExistingDirectory(self, "Choose the Minecraft Java game directory", path)
            if directory:
                self.settings.setValue("java/directory", directory)
                self.jobs.submit("Adding Java servers", partial(add_java_servers, Path(directory), java),
                                 lambda count: self.active.emit(f"{count} Java servers added. Refresh Multiplayer."))
        if bedrock:
            if len(bedrock) > 1:
                self.active.emit("Select a single Bedrock server to open in Minecraft.")
            else:
                try:
                    open_bedrock(bedrock[0])
                except (OSError, ValueError) as error:
                    self.active.emit(str(error))

    def close_data(self):
        self.cancel_io.set()
        if self.session:
            self.session.stop()
        elif self.store and self.page_job is None and self.file_job is None:
            self.store.close()
        self.settings.setValue("finder/header", self.table.horizontalHeader().saveState())


def toolbar_proxy(grid, row):
    from PySide6.QtWidgets import QHBoxLayout
    layout = QHBoxLayout()
    grid.addLayout(layout, row, 0, 1, 4)
    return layout


def page_size():
    from finder.results import PAGE_SIZE
    return PAGE_SIZE


def confirm_fields(dialog, layout):
    buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    layout.addRow(buttons)
    return dialog.exec() == QDialog.Accepted


class History(QWidget):
    reuse = Signal(object)

    def __init__(self, path, jobs):
        super().__init__()
        self.path, self.jobs = path, jobs
        layout = QVBoxLayout(self)
        layout.addWidget(heading("Scan history"))
        row = toolbar(layout)
        action(row, "Refresh", self.refresh)
        action(row, "Use scan settings", self.use)
        row.addStretch()
        self.model = Rows(("Started", "First IP", "Last IP", "Checked", "Found", "Outcome"),
                          lambda record, column: (record.started_at, str(record.options.first),
                                                 str(record.options.last), record.checked, record.found,
                                                 record.outcome)[column], parent=self)
        self.table = Table(self.model)
        self.table.doubleClicked.connect(lambda _index: self.use())
        layout.addWidget(self.table)

    def refresh(self):
        self.jobs.submit("Reading scan history", partial(load_records, self.path), self.model.replace)

    def use(self):
        if selected := self.table.selected():
            self.reuse.emit(selected[0].options)


class SavedServers(QWidget):
    def __init__(self, jobs, settings):
        super().__init__()
        self.jobs, self.settings, self.servers, self.task = jobs, settings, None, None
        layout = QVBoxLayout(self)
        layout.addWidget(heading("Saved Java servers"))
        self.path = heading("", "muted")
        layout.addWidget(self.path)
        row = toolbar(layout)
        action(row, "Choose game directory…", self.choose)
        action(row, "Refresh", self.refresh)
        action(row, "Edit…", self.edit)
        action(row, "Remove selected…", self.remove)
        row.addStretch()
        self.model = Rows(("Name", "Address", "Resource packs"), lambda item, col:
                          (item.name, item.address, item.packs)[col], parent=self)
        self.table = Table(self.model)
        self.table.doubleClicked.connect(lambda _index: self.edit())
        layout.addWidget(self.table)

    def refreshed(self, result):
        self.servers = result
        self.model.replace(result.servers)

    def run(self, label, work):
        if self.task:
            return
        def done(result):
            self.task = None
            self.refreshed(result)
        def failed(error):
            self.task = None
            self.jobs.status.emit(str(error))
        self.task = self.jobs.submit(label, work, done, failed)

    def refresh(self):
        path = self.settings.value("java/directory", str(default_game_directory()))
        self.path.setText(path)
        self.run("Reading saved servers", partial(load_java_servers, Path(path)))

    def choose(self):
        path = QFileDialog.getExistingDirectory(self, "Choose Minecraft Java game directory",
                                                self.settings.value("java/directory", str(default_game_directory())))
        if path:
            self.settings.setValue("java/directory", path)
            self.refresh()

    def edit(self):
        selected = self.table.selected()
        if len(selected) != 1 or self.task or self.servers is None:
            return
        item = selected[0]
        dialog = QDialog(self)
        dialog.setWindowTitle("Edit saved server")
        form = QFormLayout(dialog)
        name, address = QLineEdit(item.name), QLineEdit(item.address)
        form.addRow("Name", name)
        form.addRow("Address", address)
        if confirm_fields(dialog, form):
            self.run("Saving server", partial(edit_java_server, self.servers, item.index, name.text(), address.text()))

    def remove(self):
        selected = self.table.selected()
        if not selected or self.task or self.servers is None:
            return
        if QMessageBox.question(self, "Remove saved servers", f"Remove {len(selected)} saved Java servers?") == QMessageBox.Yes:
            self.run("Removing saved servers", partial(remove_java_servers, self.servers,
                                                      tuple(item.index for item in selected)))
