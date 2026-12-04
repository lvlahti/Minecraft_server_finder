"""Minecraft Java's legacy color codes for operator disconnect reasons."""

from collections.abc import Iterator
from dataclasses import dataclass
import re
import unicodedata

DEFAULT_REASON = "Removed by a server operator"
REASON_LIMIT = 200

COLORS = {
    "0": ("Black", "#000000"),
    "1": ("Dark Blue", "#0000aa"),
    "2": ("Dark Green", "#00aa00"),
    "3": ("Dark Aqua", "#00aaaa"),
    "4": ("Dark Red", "#aa0000"),
    "5": ("Dark Purple", "#aa00aa"),
    "6": ("Gold", "#ffaa00"),
    "7": ("Gray", "#aaaaaa"),
    "8": ("Dark Gray", "#555555"),
    "9": ("Blue", "#5555ff"),
    "a": ("Green", "#55ff55"),
    "b": ("Aqua", "#55ffff"),
    "c": ("Red", "#ff5555"),
    "d": ("Light Purple", "#ff55ff"),
    "e": ("Yellow", "#ffff55"),
    "f": ("White", "#ffffff"),
}
STYLES = {"l": "Bold", "o": "Italic", "n": "Underline", "m": "Strikethrough", "k": "Obfuscated", "r": "Reset"}
FORMAT_CODE = re.compile(r"[&§]([0-9a-fk-or])", re.IGNORECASE | re.ASCII)


@dataclass(frozen=True, slots=True)
class FormattedReason:
    text: str


def normalized_reason(value: object, *, interpret_ampersand: bool = True) -> str:
    # Keep the reason on one line while preserving Minecraft formatting.
    if not isinstance(value, str):
        return ""
    value = " ".join(value.split())
    value = "".join(char for char in value if char in "\u200c\u200d"
                    or unicodedata.category(char) not in {"Cc", "Cf", "Cs"})
    if interpret_ampersand:
        value = FORMAT_CODE.sub(lambda match: "§" + match[1].lower(), value)
    # Bridge validates Java String length, measured in UTF-16 code units.
    shortened = value.encode("utf-16-le")[:2 * REASON_LIMIT].decode("utf-16-le", errors="ignore")
    return shortened.removesuffix("§") if len(shortened) < len(value) else shortened


def encode_reason(spans: Iterator[tuple[str, str]]) -> FormattedReason:
    result = []
    active = ""
    for text, style in spans:
        if style != active:
            if active and style[:1] not in COLORS:
                result.append("§r")
            result.extend(f"§{code}" for code in style)
            active = style
        result.append(text)
    return FormattedReason("".join(result))


def apply_style(active: str, code: str) -> str:
    if code == "r":
        return ""
    if code in COLORS:
        return code
    return active if code in active else active + code


def active_style(value: str) -> str:
    active = ""
    for match in FORMAT_CODE.finditer(value):
        active = apply_style(active, match[1].lower())
    return active


def reason_runs(value: str) -> Iterator[tuple[str, str]]:
    active = ""
    offset = 0
    for match in FORMAT_CODE.finditer(value):
        if match.start() > offset:
            yield value[offset:match.start()], active
        active = apply_style(active, match[1].lower())
        offset = match.end()
    if offset < len(value):
        yield value[offset:], active
