"""Unified Modern Desktop main window."""

import os
from pathlib import Path
from functools import partial
import sys

from PySide6.QtCore import QSettings, Qt, QTimer, QUrl
from PySide6.QtGui import QAction, QColor, QDesktopServices, QIcon, QKeySequence, QPalette
from PySide6.QtWidgets import (
    QApplication, QComboBox, QDialog, QDockWidget, QLabel, QLineEdit, QListWidget,
    QMainWindow, QMessageBox, QPlainTextEdit, QScrollArea, QTabWidget, QToolBar,
    QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget,
)
from finder.updates import APPLY_UPDATE, acknowledge_restart, apply_update_command
from . import VERSION
from .discovery import Discovery, History, SavedServers
from .map_view import WorldMap
from .operator import Connections, Operator, Players
from .server_tools import Health, Inventory, Monitoring, Settings, Statistics
from .updates import Updates
from .widgets import Jobs, Rows, Table, action, heading, toolbar
from .world_edit import Edit
from .world_tools import Mobs, Regions


CLASSIC = "https://github.com/lvlahti/Minecraft_server_finder/releases/tag/classic-v1.26.0"
BRIDGE = "https://github.com/lvlahti/Minecraft_server_finder/releases/tag/bridge-v1.19.0"


class Overview(QWidget):
    def __init__(self, operator, open_page):
        super().__init__()
        self.operator = operator
        root = QVBoxLayout(self)
        root.addWidget(heading("Server overview"))
        self.description = heading("", "reading")
        root.addWidget(self.description)
        row = toolbar(root)
        for label in ("Connections", "Players", "Live map", "Server health", "Server settings"):
            action(row, label, partial(open_page, label))
        row.addStretch()
        root.addWidget(heading("Detected plugins", "section"))
        self.model = Rows(("Plugin", "Version"), lambda item, i: item[i], parent=self)
        root.addWidget(Table(self.model), 1)
        self.operator.changed.connect(self.update_roster)
        self.update_roster()

    def update_roster(self):
        roster = self.operator.roster
        if roster:
            self.description.setText(f"{roster.server}\nMinecraft {roster.minecraft}\n"
                                     f"{len(roster.players)} / {roster.maximum} players online\n"
                                     f"{len(roster.worlds)} loaded worlds available to the panel")
            rows = roster.plugins
        else:
            self.description.setText("Connect to an authorized Minecraft server over SSH to open the Operator workspace.")
            rows = ()
        self.model.replace(rows)


class ModernWindow(QMainWindow):
    def __init__(self, directory, settings=None):
        super().__init__()
        self.directory = directory
        self.settings = settings or QSettings("lvlahti", "Minecraft Server Finder Modern")
        self.setWindowTitle(f"Minecraft Server Finder Modern · {VERSION}")
        self.setMinimumSize(860, 575)
        self.resize(1320, 820)
        self.jobs = Jobs(self)
        self.operator = Operator(directory, self.jobs)
        self.pages = {}
        self.opened_inventory = {}
        self.closing = False
        self.restarting = False
        self._shell()
        self._pages()
        self.operator_context = self.operator.connection
        self.operator.changed.connect(self.clear_operator_context)
        self._menus()
        self._restore()
        self.jobs.status.connect(self.activity)
        self.jobs.changed.connect(lambda count: self.task_count.setText(f"Tasks {count}"))
        self.operator.status.connect(self.connection_status.setText)

    def _shell(self):
        self.tabs = QTabWidget()
        self.tabs.setMovable(True)
        self.tabs.setTabsClosable(True)
        self.tabs.setDocumentMode(True)
        self.tabs.tabCloseRequested.connect(self.close_tab)
        self.tabs.currentChanged.connect(self.activate_tab)
        self.setCentralWidget(self.tabs)

        self.navigation = QTreeWidget()
        self.navigation.setHeaderHidden(True)
        self.navigation.setIndentation(17)
        self.navigation.setAccessibleName("Workspace navigation")
        self.navigation.itemClicked.connect(self.navigate)
        self.navigation.itemActivated.connect(self.navigate)
        self.navigation_dock = self.dock("Workspaces", "navigation", self.navigation, Qt.LeftDockWidgetArea)
        self.navigation_dock.setMinimumWidth(168)

        self.inspect_page = QWidget()
        inspector = QVBoxLayout(self.inspect_page)
        self.inspect_icon = QLabel()
        self.inspect_icon.setAlignment(Qt.AlignLeft)
        self.inspect_icon.hide()
        self.inspect_text = heading("Select a result, player, or map marker.", "reading")
        self.inspect_text.setTextInteractionFlags(Qt.TextSelectableByMouse | Qt.TextSelectableByKeyboard)
        inspector.addWidget(self.inspect_icon)
        inspector.addWidget(self.inspect_text)
        inspector.addStretch()
        self.inspector_dock = self.dock("Details", "inspector", self.inspect_page, Qt.RightDockWidgetArea)

        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.document().setMaximumBlockCount(160)
        self.log.setAccessibleName("Activity log")
        self.activity_dock = self.dock("Activity", "activity", self.log, Qt.BottomDockWidgetArea)
        self.activity_dock.hide()
        self.statusBar().setSizeGripEnabled(True)
        self.connection_status = QLabel("Disconnected")
        self.task_count = QLabel("Tasks 0")
        version = QLabel(f"Modern {VERSION}")
        self.statusBar().addWidget(self.connection_status, 1)
        self.statusBar().addPermanentWidget(self.task_count)
        self.statusBar().addPermanentWidget(version)

        commands = QToolBar("Commands")
        commands.setObjectName("commands")
        commands.setMovable(False)
        self.addToolBar(commands)
        commands.addAction("Connections", lambda: self.open("Connections"))
        commands.addAction("Server Finder", lambda: self.open("Server Finder"))
        commands.addSeparator()
        commands.addAction("Command palette…", self.palette)
        commands.addAction("Updates", lambda: self.open("Updates"))

    def dock(self, title, name, widget, area):
        dock = QDockWidget(title, self)
        dock.setObjectName(name)
        dock.setWidget(widget)
        self.addDockWidget(area, dock)
        return dock

    def _pages(self):
        self.finder = Discovery(self.directory, self.jobs, self.settings)
        self.monitor = Monitoring(self.directory)
        self.players = Players(self.operator)
        self.map = WorldMap(self.operator, self.directory)
        edit = Edit(self.operator)
        guard = Regions(self.operator)
        mobs = Mobs(self.operator)
        self.stats = Statistics(self.operator)
        self.connections = Connections(self.operator)
        self.connections.connected.connect(lambda: self.open("Overview"))
        self.finder.inspect.connect(self.inspect)
        self.finder.active.connect(self.activity)
        self.finder.monitor.connect(self.monitor_server)
        self.players.inspect.connect(self.inspect)
        self.players.inventory.connect(self.show_inventory)
        self.players.stats.connect(self.show_statistics)
        self.map.inspect.connect(self.inspect)
        self.map.destination.connect(lambda world, x, z: (self.open("WorldEdit"), edit.set_destination(world, x, z)))
        self.map.area.connect(lambda world, points: (self.open("WorldEdit"), edit.use_area(world, points)))
        for source in (guard, edit):
            source.show_map.connect(lambda world, points: (self.open("Live map"), self.map.show_area(world, points)))

        history = History(self.finder.history_path, self.jobs)
        history.reuse.connect(self.reuse_history)
        self.health = Health(self.operator)
        self.server_settings = Settings(self.operator)
        self.updates = Updates(self.jobs, self.settings, self.restart, self.update_blocker)
        for group, workspaces in (
            ("Workspace", (("Server Finder", self.finder), ("Scan history", history),
                           ("Saved Java servers", SavedServers(self.jobs, self.settings)), ("Monitoring", self.monitor))),
            ("Operator", (("Overview", Overview(self.operator, self.open)), ("Connections", self.connections),
                          ("Players", self.players), ("PlayerStatus", self.stats), ("Live map", self.map),
                          ("Server health", self.health), ("Server settings", self.server_settings))),
            ("World tools", (("WorldGuard", guard), ("WorldEdit", self.scrolling(edit)), ("Mobs", mobs))),
            ("Application", (("Preferences", self.preferences()), ("Updates", self.updates), ("Diagnostics", self.diagnostics()))),
        ):
            node = QTreeWidgetItem(self.navigation, [group])
            node.setFlags(node.flags() & ~Qt.ItemIsSelectable)
            node.setExpanded(True)
            for name, page in workspaces:
                self.add_page(node, name, page)

    def add_page(self, node, name, page):
        self.pages[name] = page
        item = QTreeWidgetItem(node, [name])
        item.setData(0, Qt.UserRole, name)

    @staticmethod
    def scrolling(content):
        area = QScrollArea()
        area.setWidgetResizable(True)
        area.setWidget(content)
        return area

    def preferences(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.addWidget(heading("Preferences"))
        row = toolbar(layout)
        theme = QComboBox()
        theme.addItems(("Dark", "Light"))
        theme.setCurrentText(self.settings.value("appearance", "Dark"))
        theme.setAccessibleName("Color theme")
        theme.currentTextChanged.connect(self.theme)
        row.addWidget(QLabel("Appearance"), 0)
        row.addWidget(theme)
        action(row, "Restore default layout", self.reset_layout)
        row.addStretch()
        layout.addStretch()
        return page

    def diagnostics(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.addWidget(heading("Diagnostics"))
        layout.addWidget(heading(f"Modern Desktop {VERSION}\nPython {sys.version.split()[0]}\nQt desktop frontend", "reading"))
        row = toolbar(layout)
        action(row, "Show activity log", self.activity_dock.show)
        action(row, "Open application data folder", lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.directory))))
        row.addStretch()
        layout.addStretch()
        return page

    def _menus(self):
        app = self.menuBar().addMenu("&File")
        self.command(app, "Open scan…", "Ctrl+O", lambda: (self.open("Server Finder"), self.finder.open_scan()))
        self.command(app, "Save scan…", "Ctrl+S", self.finder.save)
        self.command(app, "Quit", "Ctrl+Q", self.close)
        view = self.menuBar().addMenu("&View")
        for dock in (self.navigation_dock, self.inspector_dock, self.activity_dock):
            view.addAction(dock.toggleViewAction())
        self.command(view, "Command palette…", "Ctrl+Shift+P", self.palette)
        self.command(view, "Focus workspace", "Ctrl+Shift+F", self.focus_workspace)
        view.addAction("Reset layout", self.reset_layout)
        help_menu = self.menuBar().addMenu("&Help")
        help_menu.addAction("Automatic Update", lambda: self.open("Updates"))
        help_menu.addAction("Classic Edition and full operator tools", lambda: QDesktopServices.openUrl(QUrl(CLASSIC)))
        help_menu.addAction("Compatible Bridge 1.19.0", lambda: QDesktopServices.openUrl(QUrl(BRIDGE)))
        help_menu.addAction("About Modern", lambda: QMessageBox.about(
            self, "Minecraft Server Finder Modern", f"Modern Desktop {VERSION}\nIndependent Windows preview track."))

    def command(self, menu, name, shortcut, callback):
        command = QAction(name, self)
        command.setShortcut(QKeySequence(shortcut))
        command.triggered.connect(callback)
        menu.addAction(command)

    def navigate(self, item, column):
        if name := item.data(column, Qt.UserRole):
            self.open(name)

    def open(self, name):
        page = self.pages[name]
        index = self.tabs.indexOf(page)
        if index < 0:
            index = self.tabs.addTab(page, name)
        self.tabs.setCurrentIndex(index)

    def activate_tab(self, index):
        page = self.tabs.widget(index)
        if page is not None:
            self.settings.setValue("page", self.tabs.tabText(index))
            if isinstance(page, QScrollArea):
                page = page.widget()
            if page not in (self.finder, self.players) and hasattr(page, "refresh"):
                QTimer.singleShot(0, page.refresh)

    def clear_operator_context(self):
        if self.operator_context is self.operator.connection:
            return
        self.operator_context = self.operator.connection
        for index in reversed(range(self.tabs.count())):
            if isinstance(self.tabs.widget(index), Inventory):
                self.close_tab(index)
        self.inspect("Select a result, player, or map marker.", None)

    def close_tab(self, index):
        page = self.tabs.widget(index)
        self.tabs.removeTab(index)
        if isinstance(page, Inventory):
            key = next((key for key, item in self.opened_inventory.items() if item is page), None)
            if key is not None:
                self.opened_inventory.pop(key, None)
            page.deleteLater()
        if self.tabs.count() == 0:
            self.open("Server Finder")

    def show_inventory(self, player, offline):
        wanted = (self.operator.generation, player.uuid, offline)
        if wanted not in self.opened_inventory:
            self.opened_inventory[wanted] = Inventory(self.operator, player, offline)
        page = self.opened_inventory[wanted]
        index = self.tabs.indexOf(page)
        if index < 0:
            index = self.tabs.addTab(page, f"Inventory · {player.name}")
        self.tabs.setCurrentIndex(index)

    def show_statistics(self, player):
        self.open("PlayerStatus")
        self.stats.choose(player)

    def monitor_server(self, server):
        self.open("Monitoring")
        self.monitor.watch(server)

    def reuse_history(self, options):
        self.open("Server Finder")
        self.finder.set_options(options)

    def inspect(self, text, icon):
        self.inspect_text.setText(text)
        if icon:
            self.inspect_icon.setPixmap(icon)
            self.inspect_icon.show()
        else:
            self.inspect_icon.hide()

    def activity(self, text):
        self.log.appendPlainText(text)
        self.statusBar().showMessage(text, 4000)

    def palette(self):
        dialog = QDialog(self)
        dialog.setWindowTitle("Open workspace")
        dialog.resize(430, 360)
        layout = QVBoxLayout(dialog)
        query = QLineEdit()
        query.setPlaceholderText("Search workspaces")
        layout.addWidget(query)
        results = QListWidget()
        layout.addWidget(results)

        def search(value):
            results.clear()
            results.addItems([name for name in self.pages if value.casefold() in name.casefold()])
            if results.count():
                results.setCurrentRow(0)

        def choose():
            if item := results.currentItem():
                self.open(item.text())
                dialog.accept()

        query.textChanged.connect(search)
        query.returnPressed.connect(choose)
        results.itemActivated.connect(lambda _item: choose())
        search("")
        query.setFocus()
        dialog.exec()

    def theme(self, name):
        self.settings.setValue("appearance", name)
        colors = ("#202622", "#18201c", "#e0eae3", "#33423a", "#91d2a8") if name == "Dark" else (
            "#f4f6f3", "#ffffff", "#203328", "#d1dad3", "#28634a")
        window, base, text, edges, green = colors
        palette = QPalette()
        for role, value in ((QPalette.Window, window), (QPalette.Base, base), (QPalette.AlternateBase, window),
                            (QPalette.WindowText, text), (QPalette.Text, text), (QPalette.Button, base),
                            (QPalette.ButtonText, text), (QPalette.Highlight, green),
                            (QPalette.HighlightedText, "#0f251a" if name == "Dark" else "#ffffff"),
                            (QPalette.ToolTipBase, base), (QPalette.ToolTipText, text)):
            palette.setColor(role, QColor(value))
        for role in (QPalette.WindowText, QPalette.Text, QPalette.ButtonText):
            palette.setColor(QPalette.Disabled, role, QColor("#87948c"))
        QApplication.instance().setPalette(palette)
        self.setStyleSheet(f"""
            QMainWindow, QWidget {{ font-size: 13px; }}
            QLabel#title {{ font-size: 24px; font-weight: 650; padding-bottom: 5px; }}
            QLabel#section {{ font-size: 15px; font-weight: 650; }}
            QLabel#muted {{ color: palette(midlight); }}
            QLabel#reading {{ line-height: 150%; }}
            QPushButton {{ padding: 6px 10px; border: 1px solid {edges}; border-radius: 4px; }}
            QPushButton:hover {{ border-color: {green}; }}
            QPushButton#primary {{ background: {green}; color: {'#123020' if name == 'Dark' else '#ffffff'}; font-weight: 600; }}
            QPushButton:disabled {{ color: #87948c; }}
            QLineEdit, QComboBox, QSpinBox {{ padding: 5px; }}
            QTreeView::item {{ height: 27px; }}
            QDockWidget::title {{ padding: 7px; background: {base}; }}
            QTabBar::tab {{ padding: 6px 10px; margin-right: 2px; }}
            QTabBar::tab:selected {{ border-bottom: 2px solid {green}; }}
            QHeaderView::section {{ background: {window}; padding: 6px; border-bottom: 1px solid {edges}; }}
        """)

    def focus_workspace(self):
        visible = self.navigation_dock.isVisible() or self.inspector_dock.isVisible() or self.activity_dock.isVisible()
        self.navigation_dock.setVisible(not visible)
        self.inspector_dock.setVisible(not visible)
        self.activity_dock.hide()

    def reset_layout(self):
        self.settings.remove("geometry")
        self.settings.remove("layout")
        self.navigation_dock.show()
        self.inspector_dock.show()
        self.activity_dock.hide()
        self.resizeDocks([self.navigation_dock, self.inspector_dock], [180, 240], Qt.Horizontal)
        self.resize(1320, 820)

    def _restore(self):
        for key, restore in (("geometry", self.restoreGeometry), ("layout", self.restoreState)):
            if state := self.settings.value(key):
                restore(state)
        self.theme(self.settings.value("appearance", "Dark"))
        last = self.settings.value("page", "Server Finder")
        self.open(last if last in self.pages else "Server Finder")

    def update_blocker(self):
        if self.finder.session or self.finder.file_job or self.operator.signing_in or self.jobs.pending:
            return "Finish active scans, file operations, and connection tasks before restarting."
        return ""

    def restart(self):
        self.restarting = True
        self.close()

    def closeEvent(self, event):
        if self.finder.session:
            if not self.closing and QMessageBox.question(self, "Quit while scanning", "Stop the current scan and quit?") != QMessageBox.Yes:
                event.ignore()
                return
            self.finder.stop()
        if not self.closing:
            self.closing = True
            for page in (self.health, self.map, self.monitor):
                page.timer.stop()
            self.updates.cancelled.set()
            self.operator.disconnect()
        if self.finder.session:
            QTimer.singleShot(150, self.close)
            event.ignore()
            return
        if self.jobs.pending and not self.restarting:
            QTimer.singleShot(150, self.close)
            event.ignore()
            return
        self.settings.setValue("geometry", self.saveGeometry())
        self.settings.setValue("layout", self.saveState())
        self.finder.close_data()
        self.operator.disconnect()
        self.monitor.monitor.close()
        self.jobs.close()
        event.accept()


def run():
    if sys.argv[1:2] == [APPLY_UPDATE]:
        return apply_update_command(sys.argv[2:])
    path = Path(os.getenv("LOCALAPPDATA") or Path.home() / ".local" / "share") / "Minecraft Server Finder"
    path.mkdir(parents=True, exist_ok=True)
    app = QApplication(sys.argv)
    app.setApplicationName("Minecraft Server Finder Modern")
    app.setApplicationVersion(VERSION)
    app.setStyle("Fusion")
    icon = Path(__file__).resolve().parents[1] / "assets" / "finder.ico"
    if icon.is_file():
        app.setWindowIcon(QIcon(str(icon)))
    window = ModernWindow(path)
    window.show()
    QTimer.singleShot(0, acknowledge_restart)
    return app.exec()
