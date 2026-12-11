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
from finder.theme import FACE, GOLD, TEXT, apply_minecraft_theme, load_minecraft_font, make_tiled_dirt
from finder.update_window import show_updates
from finder.updates import APPLY_UPDATE, acknowledge_restart, apply_update_command
from finder.window import FinderWindow


def show_startup(root: tk.Tk, history_path: Path) -> None:
    root.title("Minecraft Server Finder")
    root.configure(background=FACE)
    x = max(0, (root.winfo_screenwidth() - 540) // 2)
    y = max(0, (root.winfo_screenheight() - 260) // 2)
    root.geometry(f"540x260+{x}+{y}")
    root.minsize(480, 228)
    font_family = apply_minecraft_theme(root, root.winfo_screenheight() < 780)

    selector = tk.Canvas(root, background=FACE, highlightthickness=0)
    selector.pack(fill="both", expand=True)
    bg_state: dict[str, ImageTk.PhotoImage] = {}

    def finder_mode() -> None:
        selector.destroy()
        FinderWindow(root, history_path)

    def operator_mode() -> None:
        selector.destroy()
        OperatorDialog(root, history_path.with_name("operator-known-hosts"), SSHLogin(), standalone=True)

    buttons = ttk.Frame(selector)
    buttons.columnconfigure((0, 1), weight=1, uniform="mode")
    finder = ttk.Button(buttons, text="Minecraft Server Finder", command=finder_mode)
    finder.grid(row=0, column=0, sticky="ew", padx=(0, 6), ipady=6)
    ttk.Button(buttons, text="Operator Panel", command=operator_mode).grid(
        row=0, column=1, sticky="ew", padx=(6, 0), ipady=6
    )
    update_btn = ttk.Button(selector, text="Automatic Update…", command=lambda: show_updates(root, root.destroy))

    buttons_win = selector.create_window(270, 148, window=buttons, width=468)
    update_win = selector.create_window(504, 224, anchor="se", window=update_btn)

    def redraw(_event: tk.Event | None = None) -> None:
        width = max(480, selector.winfo_width())
        height = max(228, selector.winfo_height())
        bg_state["dirt"] = ImageTk.PhotoImage(make_tiled_dirt(width, height), master=selector)
        selector.delete("backdrop")
        selector.create_image(0, 0, anchor="nw", image=bg_state["dirt"], tags="backdrop")
        cx = width // 2
        selector.create_text(
            cx + 2, 46 + 2, text="MINECRAFT SERVER FINDER",
            font=(font_family, 18, "bold"), fill="#1A1A1A", tags="backdrop",
        )
        selector.create_text(
            cx, 46, text="MINECRAFT SERVER FINDER",
            font=(font_family, 18, "bold"), fill=TEXT, tags="backdrop",
        )
        selector.create_text(
            cx + 2, 84 + 2, text="Choose how to open the app",
            font=(font_family, 10, "bold"), fill="#262608", tags="backdrop",
        )
        selector.create_text(
            cx, 84, text="Choose how to open the app",
            font=(font_family, 10, "bold"), fill=GOLD, tags="backdrop",
        )
        selector.tag_lower("backdrop")
        panel_w = min(490, width - 36)
        selector.coords(buttons_win, cx, min(height - 78, max(138, height // 2 + 14)))
        selector.itemconfigure(buttons_win, width=panel_w)
        selector.coords(update_win, cx + panel_w // 2, height - 18)

    selector.bind("<Configure>", redraw)
    selector.after_idle(redraw)
    finder.focus_set()


def main() -> None:
    data_home = Path(os.getenv("LOCALAPPDATA") or Path.home() / ".local" / "share")
    directory = data_home / "Minecraft Server Finder"
    start_diagnostics(directory)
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
