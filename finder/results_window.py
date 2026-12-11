"""Classic desktop controls for live filters and server notes."""

from collections.abc import Callable
import tkinter as tk
from tkinter import ttk

from .library import ServerNotes
from .models import bounded_int
from .results import ResultFilters
from .theme import INPUT_BG, SELECTED, TEXT


def show_filters(parent: tk.Tk, filters: ResultFilters, apply: Callable[[ResultFilters], None]) -> None:
    window = tk.Toplevel(parent)
    window.title("Result Filters")
    window.transient(parent)
    window.resizable(False, False)
    panel = ttk.Frame(window, padding=12)
    panel.pack(fill="both", expand=True)
    panel.columnconfigure(1, weight=1)

    edition = tk.StringVar(master=window, value=filters.edition or "All")
    version = tk.StringVar(master=window, value=filters.version)
    max_ping = tk.StringVar(master=window, value="" if filters.max_ping is None else str(filters.max_ping))
    min_players = tk.StringVar(master=window, value="" if filters.min_players is None else str(filters.min_players))
    tag = tk.StringVar(master=window, value=filters.tag)
    free_slots = tk.BooleanVar(master=window, value=filters.free_slots)
    favorites = tk.BooleanVar(master=window, value=filters.favorites)
    notice = tk.StringVar(master=window)

    ttk.Label(panel, text="Edition").grid(row=0, column=0, padx=(0, 10), sticky="w")
    ttk.Combobox(panel, textvariable=edition, values=("All", "Java", "Bedrock"), state="readonly").grid(
        row=0, column=1, sticky="ew"
    )
    for row, (label, variable) in enumerate((
        ("Version contains", version), ("Maximum ping (ms)", max_ping),
        ("Minimum players", min_players), ("Tag contains", tag),
    ), 1):
        ttk.Label(panel, text=label).grid(row=row, column=0, padx=(0, 10), pady=(4, 0), sticky="w")
        ttk.Entry(panel, textvariable=variable).grid(row=row, column=1, pady=(4, 0), sticky="ew")
    ttk.Checkbutton(panel, text="Has room for players", variable=free_slots).grid(
        row=5, column=0, columnspan=2, sticky="w", pady=(6, 0)
    )
    ttk.Checkbutton(panel, text="Favorites only", variable=favorites).grid(row=6, column=0, columnspan=2, sticky="w")
    ttk.Label(panel, textvariable=notice, wraplength=342).grid(row=7, column=0, columnspan=2, sticky="ew", pady=(4, 0))

    def update(*_args) -> None:
        try:
            ping = bounded_int(max_ping.get(), "Maximum ping", 0, 2**31 - 1) if max_ping.get().strip() else None
            players = bounded_int(min_players.get(), "Minimum players", 0, 2**31 - 1) if min_players.get().strip() else None
        except ValueError as error:
            notice.set(str(error))
            return
        notice.set("")
        apply(ResultFilters(edition="" if edition.get() == "All" else edition.get(),
                            version=version.get().strip(), max_ping=ping, min_players=players,
                            free_slots=free_slots.get(), favorites=favorites.get(), tag=tag.get().strip()))

    for variable in (edition, version, max_ping, min_players, tag, free_slots, favorites):
        variable.trace_add("write", update)
    ttk.Button(panel, text="Close", command=window.destroy).grid(row=8, column=1, pady=(7, 0), sticky="e")
    window.grab_set()


def show_notes(parent: tk.Tk, address: str, notes: ServerNotes, save: Callable[[ServerNotes], bool]) -> None:
    window = tk.Toplevel(parent)
    window.title("Server Notes")
    window.transient(parent)
    window.minsize(360, 242)
    panel = ttk.Frame(window, padding=10)
    panel.pack(fill="both", expand=True)
    panel.columnconfigure(0, weight=1)
    panel.rowconfigure(5, weight=1)
    favorite = tk.BooleanVar(master=window, value=notes.favorite)
    tags = tk.StringVar(master=window, value=notes.tags)
    ttk.Label(panel, text=address).grid(row=0, column=0, sticky="w")
    ttk.Checkbutton(panel, text="Favorite", variable=favorite).grid(row=1, column=0, sticky="w", pady=(5, 0))
    ttk.Label(panel, text="Tags (comma-separated)").grid(row=2, column=0, sticky="w", pady=(6, 2))
    ttk.Entry(panel, textvariable=tags).grid(row=3, column=0, sticky="ew")
    ttk.Label(panel, text="Note").grid(row=4, column=0, sticky="w", pady=(6, 2))
    note = tk.Text(panel, width=47, height=5, wrap="word", relief="sunken", borderwidth=2, font="TkTextFont",
                   background=INPUT_BG, foreground=TEXT, insertbackground=TEXT, selectbackground=SELECTED)
    note.grid(row=5, column=0, sticky="nsew")
    note.insert("1.0", notes.note)

    def commit() -> None:
        labels = ", ".join(dict.fromkeys(label.strip() for label in tags.get().split(",") if label.strip()))
        if save(ServerNotes(favorite.get(), labels, note.get("1.0", "end-1c").strip())):
            window.destroy()

    buttons = ttk.Frame(panel)
    buttons.grid(row=6, column=0, sticky="ew", pady=(8, 0))
    ttk.Button(buttons, text="Save", command=commit).pack(side="left")
    ttk.Button(buttons, text="Cancel", command=window.destroy).pack(side="right")
    window.grab_set()
