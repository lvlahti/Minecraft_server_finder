import ctypes
import os
from pathlib import Path
import sys
import tkinter as tk
from tkinter import ttk

from PIL import Image, ImageDraw, ImageFilter, ImageTk

from finder.clipboard import install_clipboard_shortcuts
from finder.diagnostics import record, record_callback_error, start_diagnostics
from finder.operator_ssh import SSHLogin
from finder.operator_window import OperatorDialog
from finder.theme import (FACE, TEXT, TEXT_MUTED, apply_minecraft_theme,
                          launcher_background, load_launcher_background, load_launcher_tile, load_minecraft_font, pixel_size,
                          refresh_mc_button)
from finder.ui_icons import pixel_icon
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
    glass: ImageTk.PhotoImage | None = None
    repaint: str | None = None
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

    background_id = selector.create_image(0, 0, anchor="nw")
    glass_id = selector.create_image(0, 0, anchor="nw")
    title = selector.create_text(0, 0, text="Server Finder", fill=TEXT, anchor="nw")
    subtitle = selector.create_text(0, 0, text="Find servers or open the operator workspace.",
                                    fill=TEXT_MUTED, font=(font_family, 10), anchor="nw")
    divider = selector.create_line(0, 0, 0, 0, fill="#74685d")
    cards = []
    for headline, caption, action, icon in (
        ("Find servers", "Java & Bedrock server list", finder_mode, "finder"),
        ("Operator Panel", "Manage your server over SSH", operator_mode, "operator"),
    ):
        button = ttk.Button(selector, text=headline, style="Launcher.TButton", command=action,
                            image=pixel_icon(selector, icon, large=True), compound="left")
        button_id = selector.create_window(0, 0, window=button, anchor="nw")
        caption_id = selector.create_text(0, 0, text=caption, fill=TEXT_MUTED,
                                          font=(font_family, 10), anchor="nw")
        cards.append((button, button_id, caption_id))
    update = ttk.Button(selector, text="Automatic Update…", image=pixel_icon(selector, "refresh"), compound="left",
                        command=lambda: show_updates(root, root.destroy))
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

    def redraw() -> None:
        nonlocal backdrop, glass, repaint
        repaint = None
        width, height = max(1, selector.winfo_width()), max(1, selector.winfo_height())
        background = launcher_background(local_background, (width, height), tile=dirt_tile)
        backdrop = ImageTk.PhotoImage(background, master=selector)
        selector.itemconfigure(background_id, image=backdrop)

        def px(value: int) -> int:
            return pixel_size(root, value)

        horizontal = width >= px(650)
        margin = px(20)
        panel_width = max(1, min(px(800), width - 2 * margin))
        panel_height = px(228 if horizontal else 316)
        left, top = (width - panel_width) // 2, (height - panel_height) // 2
        right, bottom = left + panel_width, top + panel_height
        blurred = background.crop((left, top, right, bottom)).convert("RGB").filter(ImageFilter.GaussianBlur(px(3)))
        tint = Image.new("RGB", blurred.size, "#141316")
        pane = Image.blend(blurred, tint, 0.63)
        ImageDraw.Draw(pane).rectangle((0, 0, panel_width - 1, panel_height - 1), outline="#80776e")
        glass = ImageTk.PhotoImage(pane, master=selector)
        selector.coords(glass_id, left, top)
        selector.itemconfigure(glass_id, image=glass)

        inset = px(26)
        content_x, content_width = left + inset, max(1, panel_width - 2 * inset)
        selector.itemconfigure(title, font=(font_family, 31 if horizontal else 23, "bold"))
        selector.coords(title, content_x, top + px(22))
        selector.itemconfigure(subtitle, width=content_width)
        selector.coords(subtitle, content_x, top + px(78 if horizontal else 68))
        line_y = top + px(110)
        selector.coords(divider, content_x, line_y, right - inset, line_y)
        gap = px(10)
        button_width = (content_width - gap) // 2 if horizontal else content_width
        for index, (_, button_id, caption_id) in enumerate(cards):
            x = content_x + index * (button_width + gap) if horizontal else content_x
            y = top + px(127 if horizontal else 127 + index * 88)
            selector.coords(button_id, x, y)
            selector.itemconfigure(button_id, width=max(1, button_width), height=px(52))
            selector.coords(caption_id, x + px(4), y + px(57))

        selector.coords(screen_win, width - margin, margin)
        selector.coords(update_win, width - margin, height - margin)

    def schedule_redraw(_event: tk.Event | None = None) -> None:
        nonlocal repaint
        if repaint is not None:
            selector.after_cancel(repaint)
        repaint = selector.after(25, redraw)

    selector.bind("<Configure>", schedule_redraw)
    schedule_redraw()
    cards[0][0].focus_set()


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
