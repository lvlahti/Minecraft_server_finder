import os
from pathlib import Path
import sys
import tkinter as tk
from tkinter import ttk

from finder.clipboard import install_clipboard_shortcuts
from finder.diagnostics import record, record_callback_error, start_diagnostics
from finder.operator_ssh import SSHLogin
from finder.operator_window import OperatorDialog
from finder.update_window import show_updates
from finder.updates import APPLY_UPDATE, acknowledge_restart, apply_update_command
from finder.window import FACE, FinderWindow


def show_startup(root: tk.Tk, history_path: Path) -> None:
    root.title("Minecraft Server Finder")
    root.configure(background=FACE)
    x = max(0, (root.winfo_screenwidth() - 442) // 2)
    y = max(0, (root.winfo_screenheight() - 178) // 2)
    root.geometry(f"442x178+{x}+{y}")
    root.minsize(390, 165)
    FinderWindow.configure_styles(root, root.winfo_screenheight() < 780)
    selector = ttk.Frame(root, padding=16)
    selector.pack(fill="both", expand=True)
    ttk.Label(selector, text="Choose how to open the app", style="Section.TLabel").pack(anchor="w")
    choices = ttk.Frame(selector)
    choices.pack(fill="x", pady=(12, 0))
    choices.columnconfigure((0, 1), weight=1, uniform="mode")

    def finder_mode() -> None:
        selector.destroy()
        FinderWindow(root, history_path)

    def operator_mode() -> None:
        selector.destroy()
        OperatorDialog(root, history_path.with_name("operator-known-hosts"), SSHLogin(), standalone=True)

    finder = ttk.Button(choices, text="Minecraft Server Finder", command=finder_mode)
    finder.grid(row=0, column=0, sticky="ew", padx=(0, 5), ipady=8)
    ttk.Button(choices, text="Operator Panel", command=operator_mode).grid(row=0, column=1, sticky="ew", padx=(5, 0), ipady=8)
    ttk.Button(selector, text="Automatic Update…", command=lambda: show_updates(root, root.destroy)).pack(
        anchor="e", pady=(10, 0))
    finder.focus_set()


def main() -> None:
    data_home = Path(os.getenv("LOCALAPPDATA") or Path.home() / ".local" / "share")
    directory = data_home / "Minecraft Server Finder"
    start_diagnostics(directory)
    root = tk.Tk()
    root.report_callback_exception = record_callback_error
    assets = Path(__file__).resolve().parent / "assets"
    icon = assets / "finder.ico"
    if icon.is_file() and os.name == "nt":
        root.iconbitmap(default=str(icon))
    install_clipboard_shortcuts(root)
    show_startup(root, directory / "history.sqlite3")
    root.after_idle(acknowledge_restart)
    root.mainloop()
    record("Window closed")


if __name__ == "__main__":
    if sys.argv[1:2] == [APPLY_UPDATE]:
        raise SystemExit(apply_update_command(sys.argv[2:]))
    main()
