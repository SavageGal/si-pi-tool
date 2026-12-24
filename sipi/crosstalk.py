"""Crosstalk from the nearest neighbour on each side of a signal.

A 2D field solution gives the coupling per millimetre where tracks run side by
side, and weak-coupling theory adds it up along the way. The neighbour is taken
to switch as fast as the fastest signal, with the same voltage, and both ends
of every track are taken to be terminated.
"""

from collections import defaultdict
from functools import lru_cache

import numpy as np

from .fieldsolver import C0, Conductors
from .geometry import crossings

REACH = 1.0  # mm of clear space beyond which a neighbour is ignored
PARALLEL = 0.26  # sine of 15 degrees; steeper tracks only cross
DETAIL = 4  # grid cells across the smallest feature; 10 moves the results by about 1%


@lru_cache(maxsize=None)
def coupling(section, distance, width, second_gap=None, second_width=None):
    """(near, far) coupling into the section from a track beside it.

    Near is the share of the neighbour's voltage step that returns to the near
    end once the run is long. Far is in picoseconds per millimetre: multiply by
    length and divide by rise time.
    """
    tracks = [(0.0, section.width)]
    if section.gap is not None:
        tracks.append((section.width + section.gap, section.width + section.gap + (section.second_width or section.width)))
    victims = len(tracks)
    tracks.append((tracks[-1][1] + distance, tracks[-1][1] + distance + width))
    if second_gap is not None:
        tracks.append((tracks[-1][1] + second_gap, tracks[-1][1] + second_gap + second_width))
    capacitance, inductance = matrices(section, tuple(tracks))

    v, a = slice(0, victims), slice(victims, len(tracks))
    # Each side on its own is solved exactly, and only the coupling between them is taken as weak.
    impedance, delays = _line(capacitance[v, v], inductance[v, v])
    other, other_delays = _line(capacitance[a, a], inductance[a, a])
    electric = -impedance @ capacitance[v, a]
    magnetic = inductance[v, a] @ np.linalg.inv(other)
    drive = np.array([0.5, -0.5]) if other.shape[0] == 2 else np.ones(1)
    seen = np.array([1.0, -1.0]) if victims == 2 else np.ones(1)
    delay = (np.mean(delays) + np.mean(other_delays)) / 2
    near = seen @ (electric + magnetic) @ drive / 2 / (2 * delay)
    far = seen @ (electric - magnetic) @ drive / 2
    return float(abs(near)), float(abs(far)) * 1e9


def _line(capacitance, inductance):
    """Characteristic impedance matrix and the delay of each mode in seconds per metre."""
    values, vectors = np.linalg.eig(capacitance @ inductance)
    delays = np.sqrt(values.real)
    root = vectors.real @ np.diag(delays) @ np.linalg.inv(vectors.real)
    return np.linalg.inv(capacitance) @ root, delays


def matrices(section, tracks, detail=DETAIL):
    """Capacitance (F/m) and inductance (H/m) matrices of tracks over the section's planes."""
    problem = Conductors(section, detail, tracks)
    filled = problem.charges(problem.er)
    air = problem.charges(np.ones_like(problem.er))
    return filled, np.linalg.inv(air) / C0**2


def run_neighbours(chord, positions, spans, tracks, nets, own, partner_of, ground_left, ground_right):
    """What runs beside a chord: for each position, up to two (net, side, distance, width, gap, width).

    spans holds the sideways extent of the signal itself at each position.
    """
    found = [[] for _ in positions]
    if not len(tracks):
        return found
    across, index = crossings(chord, positions, tracks[:, :4], 2 * REACH + 1.0)
    if not len(index):
        return found
    direction = chord[2:4] - chord[:2]
    other = tracks[index, 2:4] - tracks[index, :2]
    sine = np.abs(direction[0] * other[:, 1] - direction[1] * other[:, 0]) / (np.hypot(*direction) * np.hypot(*other.T))
    use = (sine <= PARALLEL) & ~np.isin(nets[index], list(own))
    across, index = across[:, use], index[use]
    for i, (low, high) in enumerate(spans):
        for side, limit in ((-1, ground_left[i]), (1, ground_right[i])):
            edge = high if side > 0 else -low
            clear = side * across[i] - tracks[index, 4] / 2 - edge  # nan where nothing is crossed
            order = [k for k in np.argsort(clear) if 0.02 <= clear[k] <= REACH]
            if not order or clear[order[0]] > limit:
                continue  # nothing there, or copper in between
            first = order[0]
            net, width = nets[index[first]], tracks[index[first], 4]
            gap = second = None
            for k in order[1:]:
                if nets[index[k]] == partner_of.get(net):
                    gap, second = clear[k] - clear[first] - width, tracks[index[k], 4]
                    break
            if gap is not None and not 0.02 <= gap <= REACH:
                gap = second = None
            found[i].append((net, float(clear[first]), float(width), gap, second))
    return found


def rounded(distance):
    if distance is None:
        return None
    step = 0.02 if distance < 0.3 else 0.05 if distance < 0.6 else 0.1
    return round(max(round(distance / step) * step, 0.02), 3)


class Noise:
    """Adds up what each neighbour couples in along a signal."""

    def __init__(self):
        self.pieces = defaultdict(list)  # by neighbour: (near, far, length)

    def add(self, name, length, near, far):
        self.pieces[name].append((near, far, length))

    def worst(self, rise, delay):
        """(share of the neighbour's voltage, name, length alongside), strongest first.

        The near end sees at any moment what a run half a rise time long sends
        back, so the most strongly coupled millimetres that fit are counted.
        """
        window = rise / (2 * delay)
        found = []
        for name, pieces in self.pieces.items():
            near, left = 0.0, window
            for strength, _, length in sorted(pieces, reverse=True):
                near += strength * min(length, left) / window
                left -= min(length, left)
            far = sum(f * length for _, f, length in pieces) / rise
            found.append((float(max(near, far)), name, float(sum(p[2] for p in pieces))))
        return sorted(found, reverse=True)
