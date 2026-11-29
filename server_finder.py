from pathlib import Path
import os
import tkinter as tk

from finder.window import FinderWindow


def main() -> None:
    root = tk.Tk()
    assets = Path(__file__).resolve().parent / "assets"
    icon = assets / "finder.ico"
    if icon.is_file() and os.name == "nt":
        root.iconbitmap(default=str(icon))
    data_home = Path(os.getenv("LOCALAPPDATA") or Path.home() / ".local" / "share")
    FinderWindow(root, data_home / "Minecraft Server Finder" / "history.sqlite3",
                 client_id_path=assets / "microsoft-client-id.txt")
    root.mainloop()


if __name__ == "__main__":
    main()
