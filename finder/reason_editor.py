"""Compact color and formatting controls for an operator's reason field."""

import tkinter as tk
from tkinter import font, ttk

from .moderation_text import COLORS, DEFAULT_REASON, STYLES, active_style, normalized_reason, reason_runs


class ReasonEditor:
    def __init__(self, parent: ttk.Frame) -> None:
        self.value = tk.StringVar(parent)
        ttk.Label(parent, text="Reason").pack(anchor="w")
        self.entry = ttk.Entry(parent, textvariable=self.value, width=46, exportselection=False)
        self.entry.pack(fill="x")
        options = ttk.Frame(parent)
        options.pack(fill="x", pady=(5, 5))
        self.add_menu(options, "Color", {code: name for code, (name, _) in COLORS.items()})
        self.add_menu(options, "Style", STYLES)
        ttk.Label(options, text="Use & codes or select text to format.").pack(side="left", padx=(3, 0))
        self.preview = tk.Text(parent, width=44, height=3, wrap="word", relief="sunken", borderwidth=2,
                               highlightthickness=0, padx=5, pady=4, takefocus=False,
                               background="#252525", foreground="#ffffff")
        self.preview.pack(fill="x")
        self.fonts: dict[str, font.Font] = {}
        self.value.trace_add("write", self.show_preview)
        self.show_preview()

    def add_menu(self, parent: ttk.Frame, label: str, options: dict[str, str]) -> None:
        button = ttk.Menubutton(parent, text=label)
        menu = tk.Menu(button, tearoff=False)
        for code, text in options.items():
            menu.add_command(label=f"{text}  &{code}", command=lambda chosen=code: self.insert(chosen))
        button.configure(menu=menu)
        button.pack(side="left", padx=(0, 4))

    def insert(self, code: str) -> None:
        if self.entry.selection_present():
            first, last = self.entry.index("sel.first"), self.entry.index("sel.last")
            if last < self.entry.index("end"):
                prefix = self.entry.tk.call("string", "range", self.value.get(), 0, last - 1)
                resume = "r" + active_style(prefix)
                self.entry.insert(last, "".join("&" + part for part in resume))
            self.entry.insert(first, "&" + code)
            self.entry.selection_range(first + 2, last + 2)
            self.entry.icursor(last + 2)
        else:
            self.entry.insert("insert", "&" + code)
        self.entry.focus_set()

    def show_preview(self, *_args) -> None:
        spans = list(reason_runs(normalized_reason(self.value.get())))
        if not any(segment.strip() for segment, _ in spans):
            spans = [(DEFAULT_REASON, "")]
        self.preview.configure(state="normal")
        self.preview.delete("1.0", "end")
        for text, style in spans:
            if style not in self.fonts:
                code = style[:1]
                face = font.nametofont("TkDefaultFont", root=self.preview).copy()
                face.configure(weight="bold" if "l" in style else "normal",
                               slant="italic" if "o" in style else "roman", underline="n" in style,
                               overstrike="m" in style)
                self.fonts[style] = face
                self.preview.tag_configure(style or "default", font=face,
                                           foreground=COLORS[code][1] if code in COLORS else "#ffffff")
            if "k" in style:
                text = "".join("▒" if not char.isspace() else char for char in text)
            self.preview.insert("end", text, style or "default")
        self.preview.configure(state="disabled")
