"""Common table, action, and background-task controls for Modern Desktop."""

from concurrent.futures import ThreadPoolExecutor
from PySide6.QtCore import QAbstractTableModel, QModelIndex, QObject, Qt, QTimer, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QAbstractItemView, QHBoxLayout, QLabel, QPushButton, QTableView


class Jobs(QObject):
    status = Signal(str)
    changed = Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.pool = ThreadPoolExecutor(max_workers=5, thread_name_prefix="finder-modern")
        self.pending = {}
        self.timer = QTimer(self, interval=60)
        self.timer.timeout.connect(self.collect)
        self.closed = False

    def submit(self, label, operation, complete=lambda _result: None, failed=None):
        if self.closed:
            return
        future = self.pool.submit(operation)
        self.pending[future] = (label, complete, failed)
        self.status.emit(label)
        self.changed.emit(len(self.pending))
        self.timer.start()
        return future

    def collect(self):
        for future, (label, complete, failed) in tuple(self.pending.items()):
            if not future.done():
                continue
            self.pending.pop(future)
            try:
                result = future.result()
            except Exception as error:
                if failed:
                    failed(error)
                else:
                    self.status.emit(f"{label} failed. {error}")
            else:
                complete(result)
        self.changed.emit(len(self.pending))
        if not self.pending:
            self.timer.stop()

    def close(self):
        self.closed = True
        self.timer.stop()
        self.pool.shutdown(wait=False, cancel_futures=True)


class Rows(QAbstractTableModel):
    def __init__(self, headings, values, icon=None, parent=None):
        super().__init__(parent)
        self.fields = headings
        self.values = values
        self.icon = icon
        self.rows = ()

    def replace(self, rows):
        self.beginResetModel()
        self.rows = tuple(rows)
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.fields)

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if orientation == Qt.Horizontal and role == Qt.DisplayRole and 0 <= section < len(self.fields):
            return self.fields[section]
        return None

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid() or not 0 <= index.row() < len(self.rows):
            return None
        row = self.rows[index.row()]
        if role in (Qt.DisplayRole, Qt.ToolTipRole, Qt.AccessibleTextRole):
            return self.values(row, index.column())
        if role == Qt.DecorationRole and self.icon and index.column() == 0:
            return self.icon(row)
        return None


class Table(QTableView):
    def __init__(self, model, parent=None):
        super().__init__(parent)
        self.setModel(model)
        self.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.setAlternatingRowColors(True)
        self.setShowGrid(False)
        self.verticalHeader().hide()
        self.verticalHeader().setDefaultSectionSize(34)
        self.horizontalHeader().setSectionsMovable(True)
        self.horizontalHeader().setStretchLastSection(True)
        self.setEditTriggers(QAbstractItemView.NoEditTriggers)

    def selected(self):
        return [self.model().rows[index.row()] for index in self.selectionModel().selectedRows()]


def action(row, label, handler, *, name=None):
    button = QPushButton(label)
    button.setObjectName(name or "")
    button.clicked.connect(handler)
    row.addWidget(button)
    return button


def toolbar(layout):
    row = QHBoxLayout()
    row.setSpacing(7)
    layout.addLayout(row)
    return row


def heading(text, level="title"):
    label = QLabel(text)
    label.setObjectName(level)
    label.setWordWrap(True)
    label.setTextFormat(Qt.PlainText)
    return label


def picture(data, size):
    if not data:
        return None
    pixmap = QPixmap()
    if not pixmap.loadFromData(data, "PNG"):
        return None
    return pixmap.scaled(size, size, Qt.KeepAspectRatio, Qt.FastTransformation)
