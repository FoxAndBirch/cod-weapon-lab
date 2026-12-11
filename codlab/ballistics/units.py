"""Unit conversions, kept in one place so no chart quietly disagrees with another.

Call of Duty measures distance in game units, and one unit is one inch. Every
range field in a weapon file -- ``maxDamageRange``, ``aimAssistRange`` -- is in
those units, so ``maxDamageRange 1500`` is 1500 inches, a little over 38 metres.
"""

from __future__ import annotations

# 1 game unit == 1 inch.
UNITS_PER_INCH = 1.0
INCHES_PER_METRE = 39.3700787
UNITS_PER_METRE = UNITS_PER_INCH * INCHES_PER_METRE

# A standing player is about 72 units tall and 30 wide in these games; used as
# the size reference on the crosshair picture so a cone has something to be big
# or small *relative to*.
PLAYER_HEIGHT_UNITS = 72.0
PLAYER_WIDTH_UNITS = 30.0


def units_to_metres(u: float) -> float:
    return u / UNITS_PER_METRE


def metres_to_units(m: float) -> float:
    return m * UNITS_PER_METRE


def convert(value: float, to: str) -> float:
    """``to`` is ``'m'`` or ``'in'`` (game units)."""
    return units_to_metres(value) if to == "m" else value


def from_display(value: float, frm: str) -> float:
    """Inverse of :func:`convert`: display units back to game units."""
    return metres_to_units(value) if frm == "m" else value


def rpm(fire_time: float) -> float:
    """Rounds per minute from the weapon file's seconds-between-shots."""
    return 60.0 / fire_time if fire_time > 0 else 0.0


def fire_time(rounds_per_minute: float) -> float:
    return 60.0 / rounds_per_minute if rounds_per_minute > 0 else 0.0
