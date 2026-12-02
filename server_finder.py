from pathlib import Path
import os
import tkinter as tk
from tkinter import ttk

from finder.clipboard import install_clipboard_shortcuts
from finder.operator_ssh import SSHLogin
from finder.operator_window import OperatorDialog
from finder.window import FACE, FinderWindow


def show_startup(root: tk.Tk, history_path: Path) -> None:
    root.title("Minecraft Server Finder")
    root.configure(background=FACE)
    x = max(0, (root.winfo_screenwidth() - 442) // 2)
    y = max(0, (root.winfo_screenheight() - 145) // 2)
    root.geometry(f"442x145+{x}+{y}")
    root.minsize(390, 132)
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
    finder.focus_set()


def main() -> None:
    root = tk.Tk()
    assets = Path(__file__).resolve().parent / "assets"
    icon = assets / "finder.ico"
    if icon.is_file() and os.name == "nt":
        root.iconbitmap(default=str(icon))
    data_home = Path(os.getenv("LOCALAPPDATA") or Path.home() / ".local" / "share")
    install_clipboard_shortcuts(root)
    show_startup(root, data_home / "Minecraft Server Finder" / "history.sqlite3")
    root.mainloop()


if __name__ == "__main__":
    main()
