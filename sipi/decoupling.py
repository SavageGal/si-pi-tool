"""How well a supply holds still when a chip's current changes suddenly.

The supply is a small circuit seen from the chip's pins: capacitors with their
own inductance and the way to them, the capacitance between planes, the
regulator, and what lies behind beads and links. All of it is worked out over
frequency. Values that a board file cannot give are typical ones.
"""

import math
import re
from collections import defaultdict

import numpy as np

from .analysis import is_ground
from .dcsolver import layer_depths
from .geometry import CopperAreas

RIPPLE = 0.05  # allowed share of the supply voltage
STEP = 0.5  # share of the current that can switch suddenly
BAND = (1e6, 20e6)  # Hz; regulators work below this and chips' own capacitors above
SPAN = (1e4, 1e8)  # Hz, shown in the report
FAR = 5.0  # mm from a supply pin to its nearest capacitor
KEPT = 0.7  # share of a ceramic capacitor's marked value left in use
ESR = 0.01  # ohm
# Typical inductance of the capacitor itself, in nH, by imperial package size.
ESL = {"0201": 0.3, "0402": 0.45, "0603": 0.6, "0805": 0.75, "1206": 1.0, "1210": 1.0}
BULK = re.compile(r"CP_|Elec|Tant|Polymer", re.I)  # not ceramic: more resistance, but it keeps its value
BULK_ESR, BULK_ESL = 0.1, 2.0  # ohm, nH
TRACK_NH = 0.6  # nH per mm between a capacitor and the pin
VIA_RADIUS = 0.15  # mm
REGULATOR = 0.01, 16e-9  # ohm and henry: 10 milliohm that rises above 100 kHz
CONNECTOR = 0.02, 100e-9  # the wires and the supply behind them
BEAD = 1e-6, 600.0  # henry beside ohms, for the usual "600 ohm at 100 MHz"
EPS0 = 8.854e-15  # farads per mm
SAMPLE = 0.5  # mm between looks for planes on top of each other
_PREFIX = {"p": 1e-12, "n": 1e-9, "u": 1e-6, "µ": 1e-6, "m": 1e-3, "": 1.0, "r": 1.0, "k": 1e3, "M": 1e6}


def quantity(text):
    """The first electrical value in a part's value text: "4u7" is 4.7e-6."""
    for word in re.split(r"[\s_/,;]+", text):
        m = re.fullmatch(r"(\d+(?:\.\d+)?)([pnuµmkMR]?)(\d*)(?:F|H|R|Ohms?|Ω)?", word)
        if m and (m[2] or m[0][-1] in "FHΩms"):
            number = float(f"{m[1]}.{m[3]}") if m[3] else float(m[1])
            return number * _PREFIX[m[2] if m[2] != "R" else "r"]
    return None


def check_capacitors(board, setup, results):
    supply = _Supply(board, setup)
    for r in results:
        pins = [p for p in board.pads if p.footprint == r.part and p.net == r.net]
        found, unknown = supply.capacitors[r.net], supply.unknown[r.net]
        r.capacitors = [c.part for c in found]
        if unknown:
            r.capacitor_note = f"the value of {', '.join(unknown)} could not be read"
        if not found:
            r.capacitor_note = r.capacitor_note or "no capacitor to ground on this net"
            if not unknown:
                r.capacitor_status = "fail"
            continue
        r.farthest_pin = max(min(math.dist(p.at, c.at) for c in found) for p in pins)
        frequency = np.unique(np.concatenate([np.geomspace(*SPAN, 161), np.geomspace(*BAND, 60)]))
        ohms = np.abs(1 / supply.admittance(r.net, [p.at for p in pins], 2 * math.pi * frequency))
        checked = (frequency >= BAND[0] * 0.999) & (frequency <= BAND[1] * 1.001)
        worst = np.flatnonzero(checked)[np.argmax(ohms[checked])]
        r.impedance, r.worst_hertz = float(ohms[worst]), float(frequency[worst])
        r.curve = [(float(f), float(z)) for f, z in zip(frequency, ohms)]
        if not r.amps or not r.supply:
            r.capacitor_note = r.capacitor_note or "no target without the current and the supply voltage"
            continue
        r.target = RIPPLE * r.supply / (STEP * r.amps)
        r.capacitor_status = "pass" if r.impedance <= r.target and r.farthest_pin <= FAR else "fail"
        below = frequency < BAND[0] * 0.999
        if (ohms[below] > r.target).any():
            peak = np.flatnonzero(below)[np.argmax(ohms[below])]
            r.capacitor_note = r.capacitor_note or (
                f"the supply reaches {ohms[peak]:.2g} ohm at {frequency[peak] / 1e3:.0f} kHz, over the limit of {r.target:.2g} ohm. "
                "That depends on the regulator, which is only a typical one here, so look at its datasheet")


class _Capacitor:
    def __init__(self, part, pad, farads, package):
        self.part, self.at, self.side = part, pad.at, pad.layers[0]
        if BULK.search(package):
            self.farads, self.ohms, self.nanohenries = farads, BULK_ESR, BULK_ESL
        else:
            self.farads, self.ohms = farads * KEPT, ESR
            self.nanohenries = ESL[next((s for s in ESL if s in package), "0402")]


class _Supply:
    def __init__(self, board, setup):
        self.board, self.heights = board, layer_depths(board)
        parts = {p.reference: p for p in board.parts}
        by_part = defaultdict(list)
        for p in board.pads:
            by_part[p.footprint].append(p)
        self.capacitors, self.unknown = defaultdict(list), defaultdict(list)
        for part, pads in by_part.items():
            if not re.match(r"C\d", part) or not any(is_ground(p.net) for p in pads):
                continue
            farads = quantity(parts[part].value) if part in parts else None
            for net in sorted({p.net for p in pads if p.net and not is_ground(p.net)}):
                if farads:
                    pad = next(p for p in pads if p.net == net)
                    self.capacitors[net].append(_Capacitor(part, pad, farads, parts[part].package))
                else:
                    self.unknown[net].append(part)
        self.feeds = defaultdict(list)  # by net: (ohm, henry, place) of what holds it
        for entries, field, (ohms, henries) in ((setup.regulators, "output", REGULATOR), (setup.sources, "net", CONNECTOR)):
            for e in entries:
                pad = next(p for p in by_part[e["part"]] if p.net == e[field])
                self.feeds[e[field]].append((ohms, henries, pad.at))
        self.links = defaultdict(list)  # by net: (resistance, henry, damping, pad here, pad there)
        for s in setup.series:
            nets = sorted({p.net for p in by_part[s["part"]] if p.net})
            if len(nets) != 2:
                continue
            value = quantity(parts[s["part"]].value) if s["part"] in parts else None
            kind = s["part"][0]
            henries, damping = {"L": (value or BEAD[0], 1e5), "F": BEAD}.get(kind, (1e-9, 1e5))
            for here, there in (nets, nets[::-1]):
                pads = [next(p for p in by_part[s["part"]] if p.net == n) for n in (here, there)]
                self.links[here].append((s["ohms"], henries, damping, *pads))
        self._pairs = {}

    def admittance(self, net, places, w, came_from=None):
        """Siemens to ground at the places on the net, over angular frequency."""
        farads, apart = self.planes(net)
        total = np.full(len(w), 1e-9, dtype=complex)

        def way(at):
            """Henries of the copper from the nearest place."""
            distance = min(math.dist(at, p) for p in places)
            track = TRACK_NH * distance
            if apart:
                track = min(track, 0.4 * apart * math.log(max(distance / VIA_RADIUS, 1.0)))
            return track * 1e-9

        for c in self.capacitors[net]:
            henries = (c.nanohenries + 0.8 * self._depth(c.side)) * 1e-9 + way(c.at)
            total += 1 / (c.ohms + 1j * (w * henries - 1 / (w * c.farads)))
        if farads:
            # The material's losses and the way across the planes keep this from ringing without end.
            spread = 0.4e-9 * apart * math.log(FAR / VIA_RADIUS)
            total += 1 / (0.002 + 1j * w * spread + 1 / (w * farads * (1j + 0.02)))
        for ohms, henries, at in self.feeds[net]:
            total += 1 / (ohms + 1j * w * (henries + way(at)))
        for ohms, henries, damping, here, there in self.links[net]:
            if there.net == came_from:
                continue
            part = ohms + 1 / (1 / damping + 1 / (1j * w * henries)) + 1j * w * way(here.at)
            total += 1 / (part + 1 / self.admittance(there.net, [there.at], w, net))
        return total

    def _depth(self, side):
        """From a part's layer to the next one, where its vias go."""
        layers = self.board.copper_layers
        if len(layers) < 2:
            return 0.0
        return abs(self.heights[side] - self.heights[layers[1] if side == layers[0] else layers[-2]])

    def planes(self, net):
        """(farads, mm apart) of the net's copper areas over ground on the next layer."""
        if net not in self._pairs:
            self._pairs[net] = self._find_planes(net)
        return self._pairs[net]

    def _find_planes(self, net):
        board, layers = self.board, self.board.copper_layers
        farads, best, closest = 0.0, 0.0, None
        for i, layer in enumerate(layers):
            own = [f for f in board.fills if f.net == net and f.layer == layer]
            if not own:
                continue
            points = np.concatenate([np.asarray(f.points) for f in own])
            low, high = points.min(axis=0), points.max(axis=0)
            grid = np.stack(np.meshgrid(*(np.arange(a + SAMPLE / 2, b, SAMPLE) for a, b in zip(low, high))), -1).reshape(-1, 2)
            if not len(grid):
                continue
            grid = grid[CopperAreas(own).covering(grid) >= 0]
            for other in layers[max(i - 1, 0):i + 2]:
                ground = [f for f in board.fills if f.layer == other and is_ground(f.net)]
                if other == layer or not ground or not len(grid):
                    continue
                area = float((CopperAreas(ground).covering(grid) >= 0).sum()) * SAMPLE ** 2
                gap, constant = self._between(layer, other)
                farads += EPS0 * constant * area / gap
                if area > best:
                    best, closest = area, gap
        # A small patch does not guide the current as a plane does.
        return (farads, closest) if best >= 50 else (0.0, None)

    def _between(self, one, other):
        """Thickness and dielectric constant of what separates two neighbouring layers."""
        names = [s.name for s in self.board.stackup]
        if one in names and other in names:
            a, b = sorted((names.index(one), names.index(other)))
            sheets = [s for s in self.board.stackup[a + 1:b] if s.thickness]
            if sheets:
                thickness = sum(s.thickness for s in sheets)
                return thickness, thickness / sum(s.thickness / (s.epsilon_r or 4.2) for s in sheets)
        return max(abs(self.heights[one] - self.heights[other]), 0.05), 4.2
