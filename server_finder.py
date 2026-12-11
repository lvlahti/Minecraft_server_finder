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
from finder.theme import (BORDER, FACE, PANEL_BG, TEXT, TEXT_MUTED, apply_minecraft_theme,
                          launcher_background, load_launcher_background, load_launcher_tile, load_minecraft_font, pixel_size,
                          refresh_mc_button)
from finder.update_window import show_updates
from finder.updates import APPLY_UPDATE, acknowledge_restart, apply_update_command
from finder.window import FinderWindow


def show_startup(root: tk.Tk, history_path: Path) -> None:
    root.title("Minecraft Server Finder")
    root.configure(background=FACE)
    width = min(pixel_size(root, 1000), root.winfo_screenwidth() - 30)
    height = min(pixel_size(root, 610), root.winfo_screenheight() - 80)
    x = max(0, (root.winfo_screenwidth() - width) // 2)
    y = max(0, (root.winfo_screenheight() - height) // 2)
    root.geometry(f"{width}x{height}+{x}+{y}")
    root.minsize(min(width, pixel_size(root, 460)), min(height, pixel_size(root, 440)))
    font_family = apply_minecraft_theme(root, root.winfo_screenheight() < 780)
    record(f"Theme font selected: {font_family}")

    selector = tk.Canvas(root, background=FACE, highlightthickness=0)
    selector.pack(fill="both", expand=True)
    backdrop: ImageTk.PhotoImage | None = None
    repaint: str | None = None
    direction: bool | None = None
    origin = Path(sys.executable if getattr(sys, "frozen", False) else __file__).resolve().parent
    local_background = load_launcher_background(origin)
    dirt_tile = load_launcher_tile(pixel_size(root, 3))
    record(f"Launcher background: {'local WebP' if local_background is not None else 'pixel tile'}")

    def leave_startup() -> None:
        if repaint is not None:
            selector.after_cancel(repaint)
        root.unbind("<F11>", fullscreen_binding)
        root.attributes("-fullscreen", False)
        selector.destroy()

    def finder_mode() -> None:
        leave_startup()
        FinderWindow(root, history_path)

    def operator_mode() -> None:
        leave_startup()
        OperatorDialog(root, history_path.with_name("operator-known-hosts"), SSHLogin(), standalone=True)

    panel = tk.Frame(selector, background=PANEL_BG, highlightbackground=BORDER, highlightthickness=2,
                     padx=pixel_size(root, 24), pady=pixel_size(root, 22))
    title = tk.Label(panel, text="Server Finder", background=PANEL_BG, foreground=TEXT,
                     font=(font_family, 31, "bold"), anchor="w")
    title.pack(fill="x")
    tk.Label(panel, text="Find servers or open the operator workspace.", background=PANEL_BG,
             foreground=TEXT_MUTED, font=(font_family, 10), anchor="w", justify="left").pack(fill="x", pady=(4, 16))
    ttk.Separator(panel).pack(fill="x")
    buttons = ttk.Frame(panel)
    buttons.pack(fill="x", pady=(15, 0))
    buttons.columnconfigure(0, weight=1)
    buttons.columnconfigure(1, weight=1)
    cards = []
    for headline, caption, action in (
        ("Find servers", "Java & Bedrock server list", finder_mode),
        ("Operator Panel", "Manage your server over SSH", operator_mode),
    ):
        card = ttk.Frame(buttons, padding=(4, 4))
        button = ttk.Button(card, text=headline, style="Launcher.TButton", command=action)
        button.pack(fill="x", ipady=pixel_size(root, 7))
        ttk.Label(card, text=caption, style="Muted.TLabel").pack(anchor="w", padx=4, pady=(5, 0))
        cards.append((card, button))
    panel_win = selector.create_window(width // 2, height // 2, window=panel)
    update = ttk.Button(selector, text="Automatic Update…", command=lambda: show_updates(root, root.destroy))
    update_win = selector.create_window(0, 0, window=update, anchor="se")

    def toggle_fullscreen(_event=None) -> str:
        full = not bool(root.attributes("-fullscreen"))
        root.attributes("-fullscreen", full)
        screen_button.configure(text="Exit full screen" if full else "Full screen")
        refresh_mc_button(screen_button)
        return "break"

    screen_button = ttk.Button(selector, text="Full screen", command=toggle_fullscreen)
    screen_win = selector.create_window(0, 0, window=screen_button, anchor="ne")
    fullscreen_binding = root.bind("<F11>", toggle_fullscreen, add="+")
    background_id = selector.create_image(0, 0, anchor="nw")
    selector.tag_lower(background_id)

    def redraw() -> None:
        nonlocal backdrop, repaint, direction
        repaint = None
        width, height = max(1, selector.winfo_width()), max(1, selector.winfo_height())
        backdrop = ImageTk.PhotoImage(launcher_background(local_background, (width, height), tile=dirt_tile),
                                     master=selector)
        selector.itemconfigure(background_id, image=backdrop)
        horizontal = width >= pixel_size(root, 650)
        if direction != horizontal:
            direction = horizontal
            title.configure(font=(font_family, 31 if horizontal else 23, "bold"))
            for index, (card, _) in enumerate(cards):
                card.grid(row=0 if horizontal else index, column=index if horizontal else 0,
                          columnspan=1 if horizontal else 2, sticky="ew", pady=(0, 5))
        margin = pixel_size(root, 20)
        selector.coords(panel_win, width // 2, height // 2)
        selector.itemconfigure(panel_win, width=max(1, min(pixel_size(root, 800), width - 2 * margin)))
        selector.coords(screen_win, width - margin, margin)
        selector.coords(update_win, width - margin, height - margin)

    def schedule_redraw(_event: tk.Event | None = None) -> None:
        nonlocal repaint
        if repaint is not None:
            selector.after_cancel(repaint)
        repaint = selector.after(25, redraw)

    selector.bind("<Configure>", schedule_redraw)
    schedule_redraw()
    cards[0][1].focus_set()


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
