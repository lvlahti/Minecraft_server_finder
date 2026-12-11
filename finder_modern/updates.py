"""Qt update panel backed by the shared verified Windows installer."""

from functools import partial
from threading import Event

from PySide6.QtCore import QTimer, Signal
from PySide6.QtWidgets import QCheckBox, QProgressBar, QVBoxLayout, QWidget

from finder.usage import format_bytes
from finder.updates import (UpdateCancelled, UpdateError, check_for_update, discard_stage, portable_executable,
                            prepare_update, start_installation)
from . import EDITION, VERSION
from .widgets import action, heading, toolbar


class Updates(QWidget):
    progress = Signal(int)

    def __init__(self, jobs, settings, on_restart, blocker):
        super().__init__()
        self.jobs, self.settings, self.restart, self.blocker = jobs, settings, on_restart, blocker
        self.release = self.task = None
        self.cancelled = Event()
        root = QVBoxLayout(self)
        root.addWidget(heading("Automatic Update"))
        root.addWidget(heading(f"Modern Desktop {VERSION} · Preview channel", "muted"))
        self.status = heading("Check GitHub for a Modern release.", "reading")
        root.addWidget(self.status)
        self.bar = QProgressBar()
        self.bar.setRange(0, 1000)
        root.addWidget(self.bar)
        self.progress.connect(self.bar.setValue)
        self.preference = QCheckBox("Check on startup")
        self.preference.setChecked(self.settings.value("updates/startup", False, type=bool))
        self.preference.toggled.connect(lambda checked: self.settings.setValue("updates/startup", checked))
        root.addWidget(self.preference)
        row = toolbar(root)
        self.check_button = action(row, "Check for updates", self.check)
        self.install_button = action(row, "Download and restart", self.install, name="primary")
        self.cancel_button = action(row, "Cancel download", self.cancelled.set)
        row.addStretch()
        root.addStretch()
        self.sync()
        if self.preference.isChecked():
            QTimer.singleShot(1200, self.check)

    def sync(self):
        self.check_button.setEnabled(self.task is None)
        self.install_button.setEnabled(self.task is None and self.release is not None and portable_executable() is not None)
        self.cancel_button.setEnabled(self.task is not None and self.release is not None)

    def check(self):
        if self.task:
            return
        self.release = None
        self.status.setText("Checking Modern releases…")
        self.task = self.jobs.submit("Checking Modern releases", partial(check_for_update, VERSION, edition=EDITION),
                                     self.checked, self.failed)
        self.sync()

    def checked(self, release):
        self.task, self.release = None, release
        if release:
            self.status.setText(f"{release.tag} is available · {format_bytes(release.size)}")
        else:
            self.status.setText("This is the latest compatible Modern version.")
        self.sync()

    def failed(self, error):
        self.task = None
        self.status.setText("Download cancelled." if isinstance(error, UpdateCancelled) else str(error))
        self.sync()

    def install(self):
        release, target = self.release, portable_executable()
        if not release or not target or self.task:
            return
        if reason := self.blocker():
            self.status.setText(reason)
            return
        self.cancelled.clear()
        self.bar.setValue(0)
        self.status.setText("Downloading and verifying SHA-256…")

        def work():
            return prepare_update(release, target, lambda total: self.progress.emit(total * 1000 // release.size), self.cancelled)

        def prepared(stage):
            self.task = None
            if self.cancelled.is_set() or self.blocker():
                discard_stage(stage)
                self.status.setText("Update paused. Finish the current operation and try again.")
                self.sync()
                return
            try:
                start_installation(stage, target, release)
            except (OSError, ValueError, UpdateError) as error:
                discard_stage(stage)
                self.failed(error)
                return
            self.status.setText("Verified. Restarting Modern Desktop…")
            self.restart()

        self.task = self.jobs.submit("Downloading Modern update", work, prepared, self.failed)
        self.sync()
