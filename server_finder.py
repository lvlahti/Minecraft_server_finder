import ctypes
import os
from pathlib import Path
import sys
import tkinter as tk
from tkinter import ttk

from PIL import ImageTk

from finder.clipboard import install_clipboard_shortcuts
from finder.diagnostics import record, record_callback_error, start_diagnostics
from finder.operator_ssh import SSHLogin
from finder.operator_window import OperatorDialog
from finder.theme import FACE, TEXT, apply_minecraft_theme, load_minecraft_font, make_tiled_dirt, pixel_size
from finder.update_window import show_updates
from finder.updates import APPLY_UPDATE, acknowledge_restart, apply_update_command
from finder.window import FinderWindow


def show_startup(root: tk.Tk, history_path: Path) -> None:
    root.title("Minecraft Server Finder")
    root.configure(background=FACE)
    width = min(pixel_size(root, 670), root.winfo_screenwidth() - 30)
    height = min(pixel_size(root, 350), root.winfo_screenheight() - 60)
    x = max(0, (root.winfo_screenwidth() - width) // 2)
    y = max(0, (root.winfo_screenheight() - height) // 2)
    root.geometry(f"{width}x{height}+{x}+{y}")
    root.minsize(min(width, pixel_size(root, 475)), min(height, pixel_size(root, 300)))
    font_family = apply_minecraft_theme(root, root.winfo_screenheight() < 780)
    record(f"Theme font selected: {font_family}")

    selector = tk.Canvas(root, background=FACE, highlightthickness=0)
    selector.pack(fill="both", expand=True)
    backdrop: ImageTk.PhotoImage | None = None
    repaint: str | None = None

    def leave_startup() -> None:
        if repaint is not None:
            selector.after_cancel(repaint)
        selector.destroy()

    def finder_mode() -> None:
        leave_startup()
        FinderWindow(root, history_path)

    def operator_mode() -> None:
        leave_startup()
        OperatorDialog(root, history_path.with_name("operator-known-hosts"), SSHLogin(), standalone=True)

    buttons = ttk.Frame(selector, padding=(18, 15))
    buttons.columnconfigure(0, weight=1)
    finder = ttk.Button(buttons, text="Find Minecraft Servers", command=finder_mode)
    finder.grid(row=0, column=0, sticky="ew", ipady=4)
    ttk.Button(buttons, text="Open Operator Panel", command=operator_mode).grid(
        row=1, column=0, sticky="ew", pady=(6, 0), ipady=4
    )
    ttk.Button(buttons, text="Automatic Update…", command=lambda: show_updates(root, root.destroy)).grid(
        row=2, column=0, pady=(10, 0)
    )
    buttons_win = selector.create_window(width // 2, height // 2, window=buttons, anchor="n")

    def redraw() -> None:
        nonlocal backdrop, repaint
        repaint = None
        width, height = selector.winfo_width(), selector.winfo_height()
        backdrop = ImageTk.PhotoImage(make_tiled_dirt(width, height), master=selector)
        selector.delete("backdrop")
        selector.create_image(0, 0, anchor="nw", image=backdrop, tags="backdrop")
        cx = width // 2
        body_y = max(pixel_size(root, 72), (height - buttons.winfo_reqheight()) // 2 + pixel_size(root, 25))
        title_y = body_y - pixel_size(root, 38)
        title_font = (font_family, 21 if width >= pixel_size(root, 525) else 17, "bold")
        for offset, color in ((2, "#161b16"), (0, TEXT)):
            selector.create_text(cx + offset, title_y + offset, text="MINECRAFT SERVER FINDER",
                                 font=title_font, fill=color, tags="backdrop")
        selector.tag_lower("backdrop")
        selector.coords(buttons_win, cx, body_y)
        selector.itemconfigure(buttons_win, width=max(1, min(pixel_size(root, 390), width - 32)))

    def schedule_redraw(_event: tk.Event | None = None) -> None:
        nonlocal repaint
        if repaint is not None:
            selector.after_cancel(repaint)
        repaint = selector.after(25, redraw)

    selector.bind("<Configure>", schedule_redraw)
    schedule_redraw()
    finder.focus_set()


def main() -> None:
    data_home = Path(os.getenv("LOCALAPPDATA") or Path.home() / ".local" / "share")
    directory = data_home / "Minecraft Server Finder"
    start_diagnostics(directory)
    if os.name == "nt":
        ctypes.windll.user32.SetProcessDPIAware()
    load_minecraft_font()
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
