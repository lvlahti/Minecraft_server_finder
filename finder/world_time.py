"""Conversions between the Minecraft world clock and 12-hour time."""


def clock_to_ticks(hour: int, minute: int, period: str) -> int:
    if not 1 <= hour <= 12 or not 0 <= minute <= 59 or period not in ("AM", "PM"):
        raise ValueError("Enter an hour from 1 to 12 and minutes from 00 to 59.")
    hours = hour % 12 + (12 if period == "PM" else 0)
    elapsed = (hours * 60 + minute - 360) % 1440
    return (elapsed * 50 + 1) // 3


def world_clock(ticks: int) -> tuple[int, int]:
    return divmod(((ticks % 24000 * 3 + 25) // 50 + 360) % 1440, 60)
