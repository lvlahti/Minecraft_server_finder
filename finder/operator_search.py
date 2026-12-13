"""Keyboard navigation to common Operator Panel tools."""

import tkinter as tk
from tkinter import ttk


def open_search(parent, destinations):
    dialog = tk.Toplevel(parent)
    dialog.title("Go to Tool")
    dialog.transient(parent)
    dialog.geometry("580x390")
    panel = ttk.Frame(dialog, padding=10)
    panel.pack(fill="both", expand=True)
    query = tk.StringVar(dialog)
    entry = ttk.Entry(panel, textvariable=query)
    entry.pack(fill="x")
    results = ttk.Treeview(panel, show="tree", selectmode="browse")
    results.pack(fill="both", expand=True, pady=6)
    note = tk.StringVar(dialog)
    ttk.Label(panel, textvariable=note, wraplength=510).pack(side="left", fill="x", expand=True)
    ttk.Button(panel, text="Open", command=lambda: launch()).pack(side="right")

    def update(*_):
        results.delete(*results.get_children())
        terms = query.get().casefold().replace("ي", "ی").replace("ك", "ک").replace("\u200c", " ").split()
        for index, (label, aliases, _action, reason) in enumerate(destinations):
            haystack = f"{label} {aliases}".casefold()
            if all(term in haystack for term in terms):
                results.insert("", "end", iid=str(index), text=label + (" · Unavailable" if reason else ""))
        if rows := results.get_children():
            results.selection_set(rows[0])
            results.focus(rows[0])
        show_note()

    def show_note(_event=None):
        selected = results.selection()
        note.set((destinations[int(selected[0])][3] or "Enter to open") if selected else "No matching tools.")

    def launch(_event=None):
        selected = results.selection()
        if selected:
            _, _, action, reason = destinations[int(selected[0])]
            if not reason:
                dialog.destroy()
                action()
        return "break"

    def move(event):
        if selected := results.selection():
            current = selected[0]
            target = results.next(current) if event.keysym == "Down" else results.prev(current)
            if target:
                results.selection_set(target)
                results.focus(target)
                results.see(target)
        return "break"

    query.trace_add("write", update)
    results.bind("<<TreeviewSelect>>", show_note)
    results.bind("<Double-1>", launch)
    dialog.bind("<Return>", launch)
    dialog.bind("<Escape>", lambda _event: dialog.destroy())
    entry.bind("<Up>", move)
    entry.bind("<Down>", move)
    update()
    entry.focus_set()
    return dialog
