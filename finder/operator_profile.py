"""Minecraft server-list profile and live connection status in the Operator Panel."""

import base64
from concurrent.futures import Future
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, font, ttk

from PIL import Image, ImageTk

from .images import default_icon
from .item_icons import ItemIcons
from .minecraft_window import when_finished
from .moderation_text import COLORS, reason_runs
from .operator_bridge import BridgeError, request_json
from .operator_ssh import SSHError
from .reason_editor import ReasonEditor


@dataclass(frozen=True)
class Profile:
    motd: str
    png: bytes
    revision: str


def profile_request(connection, change=None):
    reply = request_json(connection, "/v1/server-profile", 96 * 1024, change or {"action": "profile-read"})
    if "error" in reply:
        raise BridgeError(str(reply["error"]))
    try:
        motd, icon, revision = (reply[key] for key in ("motd", "icon", "revision"))
        if not isinstance(motd, str) or not isinstance(icon, str) or not isinstance(revision, str):
            raise ValueError
    except (ValueError, KeyError) as error:
        raise BridgeError("The bridge returned an invalid server profile.") from error
    try:
        png = base64.b64decode(icon, validate=True)
        if png:
            png_image(png)
    except (OSError, ValueError, Image.DecompressionBombError):
        png = b""
    return Profile(motd, png, revision)


def png_image(raw):
    if len(raw) > 65536:
        raise ValueError("The server icon must be under 64 KiB.")
    with Image.open(BytesIO(raw), formats=("PNG",)) as image:
        if image.size != (64, 64):
            raise ValueError("Choose a PNG exactly 64 × 64 pixels.")
        return image.convert("RGBA")


class ProfileEditor:
    def __init__(self, card, profile):
        self.card, self.profile = card, profile
        self.window = tk.Toplevel(card.frame)
        self.window.title("Edit server profile")
        self.window.transient(card.frame.winfo_toplevel())
        self.window.resizable(False, False)
        panel = ttk.Frame(self.window, padding=9)
        panel.pack(fill="both", expand=True)
        self.editor = ReasonEditor(panel, title="Server description (MOTD)", limit=512)
        self.editor.set(profile.motd)
        self.png = profile.png
        self.icon = ttk.Label(panel)
        self.photo = None
        row = ttk.Frame(panel)
        row.pack(fill="x", pady=6)
        self.icon.pack(in_=row, side="left", padx=(0, 7))
        ttk.Button(row, text="Choose 64 × 64 PNG…", command=self.choose).pack(side="left")
        ttk.Button(row, text="Remove icon", command=self.remove).pack(side="left", padx=5)
        self.status = tk.StringVar(self.window)
        ttk.Label(panel, textvariable=self.status, wraplength=480).pack(anchor="w")
        buttons = ttk.Frame(panel)
        buttons.pack(fill="x")
        ttk.Button(buttons, text="Cancel", command=self.window.destroy).pack(side="right")
        self.save = ttk.Button(buttons, text="Save & Apply", command=self.submit)
        self.save.pack(side="right", padx=5)
        self.show_icon()

    def show_icon(self):
        self.photo = ImageTk.PhotoImage(png_image(self.png) if self.png else self.card.placeholder, master=self.window)
        self.icon.configure(image=self.photo)

    def choose(self):
        path = filedialog.askopenfilename(parent=self.window, filetypes=(("PNG image", "*.png"),))
        if not path:
            return
        try:
            with Path(path).open("rb") as stream:
                raw = stream.read(65537)
            image = png_image(raw)
            output = BytesIO()
            image.save(output, format="PNG")
            self.png = output.getvalue()
            self.show_icon()
            self.status.set("")
        except (OSError, ValueError) as error:
            self.status.set(str(error))

    def remove(self):
        self.png = b""
        self.show_icon()

    def submit(self):
        try:
            motd = self.editor.get().text.replace("\r", "")
            if motd.count("\n") > 1:
                raise ValueError("Use up to two lines for the description.")
        except ValueError as error:
            self.status.set(str(error))
            return
        self.save.state(["disabled"])
        self.status.set("Saving server profile…")
        self.card.submit({"action": "profile-save", "revision": self.profile.revision,
                          "motd": motd, "icon": base64.b64encode(self.png).decode("ascii")}, self.finished)

    def finished(self, error):
        if not self.window.winfo_exists():
            return
        if error:
            self.save.state(["!disabled"])
            self.status.set(error)
        else:
            self.window.destroy()


class ServerProfileCard:
    def __init__(self, parent, io, game_directory):
        self.io = io
        self.game_directory = game_directory
        self.connection = self.editor = self.profile = self.photo = None
        self.pending = False
        self.supported = self.healthy = False
        self.error = ""
        self.placeholder = default_icon()
        self.fonts = {}
        self.frame = ttk.Frame(parent, padding=5, relief="groove", borderwidth=2)
        self.frame.columnconfigure(1, weight=1)
        self.icon = ttk.Label(self.frame, anchor="center", text="—", width=8)
        self.icon.grid(row=0, column=0, rowspan=2, sticky="ns", padx=(0, 6))
        self.motd = tk.Text(self.frame, width=31, height=2, wrap="word", borderwidth=0,
                            highlightthickness=1, highlightbackground="#555555",
                            background="#0E0E0E", foreground="white", padx=4, pady=2, state="disabled")
        self.motd.grid(row=0, column=1, columnspan=2, sticky="ew")
        self.status = ttk.Label(self.frame, text="Disconnected")
        self.status.grid(row=1, column=1, sticky="w", padx=(0, 6))
        self.edit = ttk.Button(self.frame, text="Edit Profile…", command=self.open, state="disabled")
        self.edit.grid(row=1, column=2, sticky="e", pady=(3, 0))

    def connected(self, connection, supported, version):
        self.connection = connection
        self.profile = None
        self.error = ""
        self.supported = supported
        self.healthy = True
        self.placeholder = ItemIcons(self.game_directory, version).server_placeholder() or default_icon()
        self.render()
        if supported:
            self.submit(None)
        else:
            self.status.configure(text="Profile editing needs a compatible Bridge with server-settings enabled.")

    def disconnected(self):
        if self.editor is not None and self.editor.window.winfo_exists():
            self.editor.window.destroy()
        self.editor = self.connection = self.profile = None
        self.pending = False
        self.supported = self.healthy = False
        self.error = ""
        self.status.configure(text="Disconnected")
        self.render()

    def live(self, healthy, players, maximum):
        if self.connection is not None:
            self.healthy = healthy
            state = "Connected" if healthy else "Connection interrupted"
            hint = self.error or ("" if self.supported else "Profile unavailable · Check Bridge and server-settings")
            self.status.configure(text=hint or f"{state}   {players}/{maximum}")
            self.update_edit()

    def update_edit(self):
        self.edit.configure(state="normal" if self.supported and self.healthy and not self.pending else "disabled")

    def render(self):
        image = png_image(self.profile.png) if self.profile and self.profile.png else self.placeholder
        self.photo = ImageTk.PhotoImage(image, master=self.frame)
        self.icon.configure(image=self.photo)
        self.motd.configure(state="normal")
        self.motd.delete("1.0", "end")
        for text, style in reason_runs(self.profile.motd if self.profile else ""):
            if style and style not in self.fonts:
                face = font.nametofont("TkDefaultFont", root=self.frame).copy()
                face.configure(weight="bold" if "l" in style else "normal",
                               slant="italic" if "o" in style else "roman", underline="n" in style,
                               overstrike="m" in style)
                self.fonts[style] = face
                self.motd.tag_configure(style, font=face, foreground=COLORS.get(style[:1], ("", "white"))[1])
            self.motd.insert("end", text, (style,) if style else ())
        self.motd.configure(state="disabled")
        self.update_edit()

    def open(self):
        if self.editor and self.editor.window.winfo_exists():
            self.editor.window.lift()
        elif self.connection and self.supported and not self.pending:
            self.submit(None, self.open_loaded)

    def open_loaded(self, error):
        if error:
            self.status.configure(text=error)
        else:
            self.editor = ProfileEditor(self, self.profile)

    def submit(self, change, receive=None):
        connection = self.connection
        if connection is None or self.pending:
            if receive:
                receive("Reconnect to the server and try again.")
            return
        self.pending = True
        self.edit.configure(state="disabled")
        future = self.io.submit(profile_request, connection, change)
        when_finished(self.frame, future, lambda task: self.finish(connection, task, receive))

    def finish(self, connection, task: Future, receive):
        if connection is not self.connection:
            return
        self.pending = False
        error = None
        try:
            self.profile = task.result()
            self.error = ""
        except (BridgeError, SSHError) as failure:
            error = self.error = str(failure)
            if receive is None:
                self.status.configure(text=error)
        self.render()
        if receive:
            receive(error)
