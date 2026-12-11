"""Apply Minecraft formatting to selected text without showing control codes."""

from collections.abc import Iterator
import tkinter as tk
from tkinter import font, ttk

from .moderation_text import COLORS, REASON_LIMIT, STYLES, FormattedReason, encode_reason, reason_runs


class ReasonEditor:
    def __init__(self, parent: ttk.Frame, *, title="Reason", limit=REASON_LIMIT) -> None:
        self.limit = limit
        ttk.Label(parent, text=title).pack(anchor="w")
        self.entry = tk.Text(parent, width=48, height=4, wrap="word", relief="sunken", borderwidth=2,
                             highlightthickness=1, highlightbackground="#A0A0A0", padx=6, pady=5, undo=True,
                             exportselection=False, background="#000000", foreground="#ffffff",
                             insertbackground="#ffffff", selectbackground="#2B3E66", selectforeground="",
                             font="TkDefaultFont")
        self.entry.pack(fill="x")
        self.tags: dict[str, str] = {}
        self.fonts: dict[str, font.Font] = {}

        colors = ttk.Frame(parent)
        colors.pack(anchor="w", pady=(6, 3))
        for index, (code, (_, rgb)) in enumerate(COLORS.items()):
            chip = tk.Button(colors, text=" ", background=rgb, activebackground=rgb, relief="raised",
                             borderwidth=1, highlightthickness=1, highlightbackground="#697578",
                             width=2, height=1, padx=0, pady=0, takefocus=True,
                             command=lambda chosen=code: self.format_selection(chosen))
            chip.grid(row=0, column=index, padx=(0, 2))
        styles = ttk.Frame(parent)
        styles.pack(anchor="w")
        for code, label in STYLES.items():
            ttk.Button(styles, text=label, width=0, command=lambda chosen=code: self.format_selection(chosen)).pack(
                side="left", padx=(0, 3))
        self.hint = tk.StringVar(parent, value="Select words to change their color or style.")
        ttk.Label(parent, textvariable=self.hint).pack(anchor="w", pady=(4, 0))

    def ranges(self, first: str, last: str) -> Iterator[tuple[str, str, str]]:
        first, last = self.entry.index(first), self.entry.index(last)
        boundaries = {first, last}
        for tag in self.tags:
            for point in self.entry.tag_ranges(tag):
                if self.entry.compare(first, "<", point) and self.entry.compare(point, "<", last):
                    boundaries.add(str(point))
        ordered = sorted(boundaries, key=lambda point: tuple(map(int, point.split("."))))
        for start, end in zip(ordered, ordered[1:]):
            style = next((self.tags[tag] for tag in self.entry.tag_names(start) if tag in self.tags), "")
            yield start, end, style

    def tag_for(self, style: str) -> str:
        tag = "minecraft_" + style
        if tag not in self.tags:
            self.tags[tag] = style
            code = style[:1]
            face = font.nametofont("TkDefaultFont", root=self.entry).copy()
            face.configure(weight="bold" if "l" in style else "normal", slant="italic" if "o" in style else "roman",
                           underline="n" in style, overstrike="m" in style)
            self.fonts[tag] = face
            self.entry.tag_configure(tag, font=face, foreground=COLORS[code][1] if code in COLORS else "#ffffff")
            self.entry.tag_raise("sel")
        return tag

    def format_selection(self, code: str) -> None:
        selection = self.entry.tag_ranges("sel")
        if not selection:
            self.hint.set("Select words to change their color or style.")
            self.entry.focus_set()
            return
        first, last = map(str, selection)
        runs = tuple(self.ranges(first, last))
        toggle_off = code in STYLES and all(code in style for _, _, style in runs)
        for tag in self.tags:
            self.entry.tag_remove(tag, first, last)
        for start, end, previous in runs:
            color = previous[:1] if previous[:1] in COLORS else ""
            styles = previous.removeprefix(color)
            if code in COLORS:
                color = code
            elif code == "r":
                color, styles = "", ""
            elif toggle_off:
                styles = styles.replace(code, "")
            elif code not in styles:
                styles += code
            style = color + "".join(option for option in STYLES if option in styles)
            if style:
                self.entry.tag_add(self.tag_for(style), start, end)
        self.hint.set("Obfuscated text appears scrambled in Minecraft." if code == "k" and not toggle_off else "")
        self.entry.mark_set("insert", last)
        self.entry.focus_set()

    def set(self, value: str) -> None:
        self.entry.delete("1.0", "end")
        for text, style in reason_runs(value):
            self.entry.insert("end", text, (self.tag_for(style),) if style else ())
        self.entry.edit_reset()

    def get(self) -> FormattedReason:
        reason = encode_reason((self.entry.get(start, end), style)
                               for start, end, style in self.ranges("1.0", "end-1c"))
        if len(reason.text.encode("utf-16-le")) > self.limit * 2:
            raise ValueError("Shorten the text or use fewer color and style changes.")
        return reason
