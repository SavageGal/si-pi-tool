"""Track sizes and spacings that would meet a limit, and what the factory's own variation does."""

import math
from dataclasses import dataclass, replace
from functools import lru_cache
from typing import Optional

from scipy.optimize import brentq

from .crosstalk import coupling
from .fieldsolver import solve

FINEST = 0.1  # mm; narrower tracks and gaps cost more or cannot be made at many factories
WIDEST = 1.0
USUAL_GAP = 0.15  # mm; suggested for a pair whose own gap needs an extreme width
STEP = 0.005  # mm; suggestions are rounded to this
CLOSE = 0.02  # how far a rounded suggestion may be from the impedance asked for


@dataclass(frozen=True)
class Fix:
    """One way to reach an impedance on one layer."""

    layer: str
    width: float  # now, mm
    gap: Optional[float]
    new_width: Optional[float]  # None where it stays
    new_gap: Optional[float]
    impedance: float  # with the change
    allowed: bool = True  # by the board's own rules

    @property
    def text(self):
        if self.new_width and self.new_gap:
            change = f"{self.new_width:g} mm wide tracks {self.new_gap:g} mm apart"
        elif self.new_width:
            kept = "" if self.gap is None else f", moved apart to keep the {self.gap:g} mm gap"
            change = f"{self.new_width:g} mm wide tracks instead of {self.width:g} mm{kept}"
        else:
            change = f"a {self.new_gap:g} mm gap instead of {self.gap:g} mm"
        rule = "" if self.allowed else " (outside the board's own rules, so change those too)"
        return f"{change}{rule}"


@lru_cache(maxsize=None)
def resize(section, ohms, change):
    """(size, impedance) with the width or the gap changed to reach the impedance, or None."""
    def with_size(size):
        if change == "gap":
            return replace(section, gap=size)
        return replace(section, width=size, second_width=None if section.second_width is None else size)

    def error(size):
        return solve(with_size(size), 6).impedance - ohms

    if error(FINEST) * error(WIDEST) > 0:
        return None
    size = round(round(brentq(error, FINEST, WIDEST, xtol=STEP / 4) / STEP) * STEP, 3)
    reached = solve(with_size(size)).impedance
    return (size, reached) if abs(reached / ohms - 1) <= CLOSE else None


def impedance_fixes(layer, section, ohms, apart, rules=None):
    """Ways to bring a cross-section to the impedance. rules are (least, most) for width and gap."""
    def allowed(change, size):
        least, most = (rules or {}).get(change, (0, math.inf))
        return least - 1e-3 <= size <= most + 1e-3

    width, gap = float(section.width), None if section.gap is None else float(section.gap)
    found = []
    for change in ("width", "gap") if gap is not None else ("width",):
        answer = resize(section, ohms / 2 if apart else ohms, change)
        if not answer or answer[0] == getattr(section, change):
            continue
        size, reached = answer
        if change == "width" and (apart or gap is not None) and size > 2 * width:
            continue  # the pair is too far apart to be put right by width alone
        found.append(Fix(layer, width, gap, size if change == "width" else None, size if change == "gap" else None,
                         reached * (2 if apart else 1), allowed(change, size)))
    if not found and (apart or gap is not None):
        answer = resize(replace(section, gap=USUAL_GAP, second_width=section.width), ohms, "width")
        if answer:
            found.append(Fix(layer, width, gap, answer[0], USUAL_GAP, answer[1],
                             allowed("width", answer[0]) and allowed("gap", USUAL_GAP)))
    return found


@lru_cache(maxsize=None)
def factory_range(section, width_percent, height_percent):
    """Lowest and highest impedance when the track width and the insulation vary in the factory.

    The edges of a pair move but its middle lines stay, so wider tracks also
    sit closer. The two causes are independent, so their squares are added.
    """
    middle = solve(section).impedance
    low = high = 0.0
    for changes in ((_wider(section, 1 + s * width_percent / 100) for s in (-1, 1)),
                    (_thicker(section, 1 + s * height_percent / 100) for s in (-1, 1))):
        moved = [solve(c).impedance - middle for c in changes]
        low += min(*moved, 0) ** 2
        high += max(*moved, 0) ** 2
    return middle - math.sqrt(low), middle + math.sqrt(high)


def _wider(section, factor):
    width = section.width * factor
    if section.gap is None:
        return replace(section, width=width)
    second = (section.second_width or section.width) * factor
    grown = (width - section.width + second - (section.second_width or section.width)) / 2
    return replace(section, width=width, second_width=second, gap=max(section.gap - grown, 0.02))


def _thicker(section, factor):
    return replace(section, below=tuple((t * factor, er) for t, er in section.below),
                   above=tuple((t * factor, er) for t, er in section.above))


def clear_space(section, neighbour, length, share, rise, delay):
    """The space in mm that keeps one neighbour's crosstalk under a share of its voltage, or None.

    neighbour is its (width, gap, second width).
    """
    window = min(1.0, 2 * delay * length / rise)
    for step in range(2, 21):
        near, far = coupling(section, step / 20, *neighbour)
        if max(near * window, far * length / rise) <= share:
            return step / 20
    return None
