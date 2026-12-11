"""The Windows app's update dialog."""

from collections.abc import Callable
from concurrent.futures import Future
from pathlib import Path
from queue import SimpleQueue
from threading import Event, Thread
import tkinter as tk
from tkinter import ttk
import webbrowser

from . import __version__
from .diagnostics import record
from .theme import refresh_mc_button
from .updates import (
    RELEASES_PAGE,
    UpdateCancelled,
    UpdateError,
    UpdateRelease,
    check_for_update,
    discard_stage,
    portable_executable,
    prepare_update,
    start_installation,
)


class UpdateDialog:
    def __init__(self, parent: tk.Misc, close_app: Callable[[], None],
                 restart_blocker: Callable[[], str] | None) -> None:
        self.window = tk.Toplevel(parent, name="finder_updates")
        self.window.title("Automatic Update")
        self.window.transient(parent)
        self.window.resizable(False, False)
        self.window.protocol("WM_DELETE_WINDOW", self.close)
        self.window.bind("<Escape>", lambda _event: self.close())
        self.close_app = close_app
        self.restart_blocker = restart_blocker
        self.target = portable_executable()
        self.release: UpdateRelease | None = None
        self.cancelled = Event()
        self.progress: SimpleQueue[int] = SimpleQueue()
        self.task: Future | None = None
        self.poll_id: str | None = None
        self.closed = False
        self.downloading = False
        self.window.bind("<Destroy>", self.destroyed)

        panel = ttk.Frame(self.window, padding=12)
        panel.pack(fill="both", expand=True)
        ttk.Label(panel, text=f"Installed version  {__version__}", style="Section.TLabel").pack(anchor="w")
        self.status = tk.StringVar(self.window)
        ttk.Label(panel, textvariable=self.status, justify="left", wraplength=402, width=61).pack(
            anchor="w", pady=(7, 10))
        self.bar = ttk.Progressbar(panel, mode="determinate")
        self.bar.pack(fill="x", pady=(0, 10))
        buttons = ttk.Frame(panel)
        buttons.pack(fill="x")
        self.releases = ttk.Button(buttons, text="GitHub Releases", command=lambda: webbrowser.open(RELEASES_PAGE))
        self.releases.pack(side="left")
        self.close_button = ttk.Button(buttons, text="Close", command=self.close)
        self.close_button.pack(side="right")
        self.install_button = ttk.Button(buttons, text="Update and Restart", command=self.install)
        self.install_button.pack(side="right", padx=5)
        self.check_button = ttk.Button(buttons, text="Check Again", command=self.check)
        self.check_button.pack(side="right")
        self.window.grab_set()
        self.check()

    def check(self) -> None:
        self.release = None
        self.status.set("Checking GitHub for a newer Windows version…")
        self.bar.configure(mode="indeterminate", value=0)
        self.bar.start(15)
        self.run(lambda: check_for_update(edition="minecraft-theme"), self.checked)

    def checked(self, release: UpdateRelease | None) -> None:
        self.release = release
        if release is None:
            self.status.set("No newer Minecraft Theme build is available.")
        elif self.target is None:
            self.status.set(f"{release.tag} is available. Open GitHub Releases or run the portable Windows EXE.")
        else:
            self.status.set(f"{release.tag} is available ({release.size / (1024 * 1024):.1f} MiB). "
                            "Save any scan you want to keep before restarting.")

    def install(self) -> None:
        if self.target is None or self.release is None or self.task is not None:
            return
        if self.restart_blocker and (reason := self.restart_blocker()):
            self.status.set(reason)
            return
        release, target = self.release, self.target
        self.downloading = True
        self.cancelled.clear()
        self.status.set(f"Downloading {release.tag} from GitHub…")
        self.bar.configure(mode="determinate", maximum=release.size, value=0)
        self.run(lambda: prepare_update(release, target, self.progress.put, self.cancelled),
                 lambda stage: self.prepared(stage, target, release))

    def prepared(self, stage: Path, target: Path, release: UpdateRelease) -> None:
        if self.cancelled.is_set():
            discard_stage(stage)
            return
        if self.restart_blocker and (reason := self.restart_blocker()):
            discard_stage(stage)
            self.status.set(reason)
            return
        try:
            start_installation(stage, target, release)
        except OSError:
            discard_stage(stage)
            self.status.set("Windows couldn't start the updater. Open GitHub Releases to update manually.")
            return
        record(f"Installing Windows update {release.tag}")
        self.window.destroy()
        self.close_app()

    def controls(self) -> None:
        busy = self.task is not None
        self.check_button.configure(state="disabled" if busy else "normal")
        self.install_button.configure(state="normal" if not busy and self.release and self.target else "disabled")
        self.close_button.configure(text="Cancel Download" if self.downloading else "Close")
        refresh_mc_button(self.close_button)

    def run(self, operation: Callable, complete: Callable) -> None:
        future = self.task = Future()
        self.controls()

        def work() -> None:
            try:
                future.set_result(operation())
            except Exception as error:
                future.set_exception(error)

        Thread(target=work, name="finder-update", daemon=True).start()
        self.poll_id = self.window.after(70, self.poll, future, complete)

    def poll(self, future: Future, complete: Callable) -> None:
        self.poll_id = None
        while not self.progress.empty():
            self.bar.configure(value=self.progress.get_nowait())
        if not future.done():
            self.poll_id = self.window.after(70, self.poll, future, complete)
            return
        self.task = None
        self.bar.stop()
        self.downloading = False
        try:
            result = future.result()
        except UpdateCancelled:
            pass
        except UpdateError as error:
            self.status.set(str(error))
        except OSError:
            self.status.set("Couldn't write the download next to the EXE. Check the folder and available space.")
        except Exception as error:
            record(f"Windows update check failed ({type(error).__name__})")
            self.status.set("The update could not be completed. Try again or open GitHub Releases.")
        else:
            complete(result)
        if not self.closed:
            if self.cancelled.is_set():
                self.window.destroy()
            else:
                self.controls()

    def destroyed(self, event: tk.Event) -> None:
        if event.widget is self.window:
            self.closed = True
            self.cancelled.set()
            if self.poll_id is not None:
                self.window.after_cancel(self.poll_id)

    def close(self) -> None:
        if self.downloading:
            self.cancelled.set()
            self.close_button.configure(state="disabled")
            self.status.set("Cancelling the download…")
        else:
            self.window.destroy()


def show_updates(parent: tk.Misc, close_app: Callable[[], None],
                 restart_blocker: Callable[[], str] | None = None) -> None:
    if existing := parent.children.get("finder_updates"):
        existing.lift()
    else:
        UpdateDialog(parent, close_app, restart_blocker)
