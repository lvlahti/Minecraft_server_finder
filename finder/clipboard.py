"""Keep Windows editing shortcuts independent of the active keyboard layout."""

import sys
import tkinter as tk

TAG = "FinderClipboardShortcuts"
EDITORS = {"Entry", "TEntry", "Text", "Spinbox", "TSpinbox", "TCombobox"}
VIRTUAL_KEYS = {0x43: "<<Copy>>", 0x56: "<<Paste>>", 0x58: "<<Cut>>"}
PERSIAN_KEYS = {
    "ز": "<<Copy>>", "ر": "<<Paste>>", "ط": "<<Cut>>",
    "Arabic_zain": "<<Copy>>", "Arabic_ra": "<<Paste>>", "Arabic_tah": "<<Cut>>",
}


def clipboard_key(event: tk.Event) -> str | None:
    if event.state & 0x0009:  # Shift and Alt have their own bindings.
        return None
    action = VIRTUAL_KEYS.get(event.keycode) or PERSIAN_KEYS.get(event.char) or PERSIAN_KEYS.get(event.keysym)
    if action is None:
        return None
    widget = event.widget
    if widget.winfo_class() in EDITORS or (action == "<<Copy>>" and widget.bind(action)):
        widget.event_generate(action)
        return "break"
    return None


def install_clipboard_shortcuts(root: tk.Tk) -> None:
    if sys.platform != "win32":
        return

    def mapped(event: tk.Event) -> None:
        widget = event.widget
        if isinstance(widget, tk.Misc) and (widget.winfo_class() in EDITORS or widget.winfo_class() == "Treeview"):
            tags = widget.bindtags()
            if TAG not in tags:
                widget.bindtags((TAG, *tags))

    root.bind_class(TAG, "<Control-KeyPress>", clipboard_key)
    root.bind_all("<Map>", mapped, add="+")
