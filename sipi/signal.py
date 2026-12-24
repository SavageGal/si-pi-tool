"""Signal checks: impedance, length mismatch and breaks in the return plane.

They run on differential pairs, and on single nets whose net class names an
impedance, such as "50ohm".
"""

import math
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from fnmatch import fnmatchcase
from typing import Dict, List, Optional, Tuple

import numpy as np
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components
from scipy.spatial import cKDTree

from .analysis import find_pairs, is_ground, quiet_nets
from .crosstalk import Noise, coupling, rounded, run_neighbours
from .fieldsolver import CrossSection, solve
from .fixes import Fix, clear_space, factory_range, impedance_fixes
from .geometry import CopperAreas, chords, crossings
from .interfaces import interface_of
from .vias import ViaProblem, check_vias

PROFILE_STEP = 0.25  # mm between impedance samples
CROSSTALK_STEP = 0.5  # mm between looks for a neighbour
PLANE_STEP = 0.05  # mm between plane samples
COUPLED = 1.0  # mm; tracks further apart are treated as separate
BESIDE = 1.0  # mm; copper further away on the same layer is ignored
VIA_MARGIN = 0.5  # mm around a signal's own holes, where planes must be open
CLUSTER = 0.3  # mm; missing plane samples closer than this are one break
MASK_ER = 3.3  # used when the board does not give the solder mask's constant
_OHMS = re.compile(r"(\d+(?:\.\d+)?)[ _-]*(?:ohm|Ω)", re.I)


@dataclass(frozen=True)
class Limits:
    tolerance: float = 10.0  # percent either side of the target impedance
    skew: float = 2.0  # picoseconds between the two sides of a pair
    plane_gap: float = 0.5  # millimetres of track without a plane
    typical_targets: bool = True  # assume the usual impedance where no target is given
    board_rules: bool = True  # let the board's own length rules replace skew
    crosstalk: float = 5.0  # percent of the neighbour's voltage
    data_rate: float = 5.0  # gigabits per second, the fastest signal on the board
    return_via: float = 5.0  # millimetres from a signal's via to one for its return current
    width_variation: float = 20.0  # percent either way, from the factory
    height_variation: float = 10.0  # percent either way, for the insulation between copper

    @property
    def rise(self):
        """Picoseconds that a step is taken to need, a third of one bit."""
        return 1000 / self.data_rate / 3

    @property
    def stub(self):
        """Millimetres of unused via allowed: 0.3 inch divided by the data rate."""
        return 7.62 / self.data_rate


@dataclass
class PlaneBreak:
    at: Tuple[float, float]
    layer: str
    length: float
    nets: List[str]  # reference nets on either side of the break
    shown: Tuple[float, float]  # the same place as the user's program gives it

    @property
    def text(self):
        where = f"{self.layer} at ({self.shown[0]:.2f}, {self.shown[1]:.2f})"
        if len(self.nets) > 1:
            return f"{where}: crosses a split between {' and '.join(self.nets)}"
        return f"{where}: no plane next to the track for {self.length:.2f} mm"


@dataclass
class SignalResult:
    name: str
    nets: List[str]
    net_class: str
    target: Optional[float]
    target_high: Optional[float] = None  # when any target from one to the other is usual
    interface: str = ""  # what an assumed target is typical for
    routed: bool = True
    impedance: Optional[float] = None  # length-weighted median
    low: Optional[float] = None
    high: Optional[float] = None
    within: Optional[float] = None  # share of the length inside the tolerance
    impedance_note: str = ""
    width: Optional[float] = None  # where the impedance is the median, mm
    gap: Optional[float] = None
    fixes: List[Fix] = field(default_factory=list)
    factory_low: Optional[float] = None  # impedance at the ends of the factory's variation
    factory_high: Optional[float] = None
    mismatch: Optional[float] = None  # mm
    shorter: str = ""  # the net to lengthen
    skew: Optional[float] = None  # ps
    skew_note: str = ""
    length_limit: Optional[float] = None  # mm, when the board has its own rule
    breaks: List[PlaneBreak] = field(default_factory=list)
    power_reference: Dict[str, float] = field(default_factory=dict)  # net: mm
    crosstalk: Optional[float] = None  # percent of a neighbour's voltage, from the strongest two together
    crosstalk_from: List[Tuple[str, float]] = field(default_factory=list)  # neighbour, mm alongside
    clear_space: Optional[float] = None  # mm to neighbours that would meet the crosstalk limit
    layer_changes: int = 0
    stub: Optional[float] = None  # mm, the longest unused via
    via_problems: List[ViaProblem] = field(default_factory=list)
    impedance_status: str = "not checked"
    skew_status: str = "not checked"
    plane_status: str = "not checked"
    crosstalk_status: str = "not checked"
    via_status: str = "not checked"

    @property
    def target_text(self):
        if self.target is None:
            return "-"
        return f"{self.target:g}" + (f" to {self.target_high:g}" if self.target_high else "")

    @property
    def status(self):
        found = {self.impedance_status, self.plane_status, self.crosstalk_status, self.via_status}
        if len(self.nets) > 1:
            found.add(self.skew_status)
        if "fail" in found:
            return "fail"
        if "accepted" in found:
            return "accepted"
        return found.pop() if len(found) == 1 else "part checked"


def check_signals(board, limits=Limits(), targets=()):
    """Check every pair and controlled net.

    targets are (pattern, ohms) for signals or nets, and win over net classes.
    A pair with neither gets the typical value of its interface, if its name tells.
    """
    checker = _Checker(board, limits)
    results = []

    def given(*names):
        return next((ohms for pattern, ohms in targets if any(fnmatchcase(n, pattern) for n in names)), None)

    pairs = find_pairs(board)
    for p in pairs:
        checker.partner[p.positive.net], checker.partner[p.negative.net] = p.negative.net, p.positive.net
        checker.names[p.positive.net] = checker.names[p.negative.net] = p.name
    paired = {n.net for p in pairs for n in (p.positive, p.negative)}
    # A class with pairs in it names their differential impedance, which says
    # nothing about the slow single nets that often share the class.
    pair_classes = {p.net_class for p in pairs}
    for pair in pairs:
        nets = [pair.positive.net, pair.negative.net]
        target = given(pair.name, *nets) or target_impedance(pair.net_class)
        interface = None if target or not limits.typical_targets else interface_of(pair.name, *nets)
        results.append(checker.check(pair.name, nets, pair.net_class, target, pair, interface))
    for net in board.nets:
        net_class = board.net_classes.get(net, "")
        if net in paired:
            continue
        target = given(net) or (None if net_class in pair_classes else target_impedance(net_class))
        if target:
            results.append(checker.check(net, [net], net_class, target, None))
    return results


def target_impedance(net_class):
    match = _OHMS.search(net_class)
    return float(match[1]) if match else None


class _Checker:
    def __init__(self, board, limits):
        self.board, self.limits = board, limits
        self.areas = {c: CopperAreas([f for f in board.fills if f.layer == c]) for c in board.copper_layers}
        self.tracks = defaultdict(list)
        for t in board.tracks:
            self.tracks[t.net, t.layer].append(t)
        self.holes = defaultdict(list)
        for v in board.vias:
            self.holes[v.net].append((*v.at, v.size / 2))
        for p in board.pads:
            if len(p.layers) > 1:
                self.holes[p.net].append((*p.at, max(p.size) / 2))
        self.pad_count = Counter(p.net for p in board.pads)
        self.stack = _Stack(board)
        self.partner, self.names = {}, {}  # by net: the other half of its pair, and the pair's name
        self.vias = defaultdict(list)
        self.joints = defaultdict(list)  # by net: places that join layers
        for v in board.vias:
            self.vias[v.net].append(v)
            through = board.copper_layers
            if v.layers:
                span = sorted(through.index(c) for c in v.layers)
                through = through[span[0]:span[-1] + 1]
            self.joints[v.net].append((v.at, set(through)))
        for p in board.pads:
            if len(p.layers) > 1:
                self.joints[p.net].append((p.at, set(board.copper_layers)))
        parts = defaultdict(list)
        for p in board.pads:
            parts[p.footprint].append(p)
        self.capacitors = defaultdict(list)  # by the two nets joined
        for name, pads in parts.items():
            nets = frozenset(p.net for p in pads)
            if re.match(r"C\d", name) and len(nets) == 2:
                self.capacitors[nets].append(tuple(np.mean([p.at for p in pads], axis=0)))
        quiet = quiet_nets(board)
        self.others = {}  # by layer: tracks that can disturb a signal, and their nets
        for layer in board.copper_layers:
            rows, nets = [], []
            for (net, c), tracks in self.tracks.items():
                if c == layer and net and net not in quiet:
                    pieces = chords(tracks)
                    rows.append(pieces)
                    nets += [net] * len(pieces)
            self.others[layer] = (np.concatenate(rows) if rows else np.empty((0, 5)), np.array(nets, dtype=object))

    def check(self, name, nets, net_class, target, pair, interface=None):
        result = SignalResult(name, nets, net_class, target)
        if interface:
            result.target, result.interface = interface.low, interface.name
            result.target_high = interface.high if interface.high > interface.low else None
        if not all(any(self.tracks[n, c] for c in self.board.copper_layers) for n in nets):
            result.routed = False
            return result
        delay = self._impedance(result, nets)
        if pair:
            result.mismatch = pair.mismatch
            result.shorter = min((pair.positive, pair.negative), key=lambda n: n.length).net
            if delay:
                result.skew = pair.mismatch * delay
            if self.limits.board_rules:
                given = [self.board.length_limits[n] for n in nets if n in self.board.length_limits]
                result.length_limit = min(given, default=None)
            if delay or result.length_limit is not None:
                if result.length_limit is not None:
                    matched = pair.mismatch <= result.length_limit
                else:
                    matched = result.skew <= self.limits.skew
                if matched:
                    result.skew_status = "pass"
                elif any(self.pad_count[n] > 2 for n in nets):
                    # The extra track may be a branch to a third pad.
                    result.skew_note = "the net joins more than two pads, so measure its branches by hand"
                else:
                    result.skew_status = "fail"
        if any(a.fills for a in self.areas.values()):
            self._plane(result, nets)
            result.plane_status = "fail" if result.breaks else "pass"
            result.layer_changes, result.stub, result.via_problems = check_vias(self, nets)
            result.via_status = "fail" if result.via_problems else "pass"
        if delay:
            self._crosstalk(result, nets, delay)
        return result

    def _impedance(self, result, nets):
        """Fill in the impedance fields and return the mean delay in ps/mm."""
        if self.stack.problem:
            result.impedance_note = self.stack.problem
            return None
        values, lengths, delays, shapes, unreferenced = [], [], [], [], 0.0
        sections = self._sections(nets)
        for (layer, section), length in sections.items():
            try:
                line = solve(section)
            except ValueError:
                unreferenced += length
                continue
            # Where a pair runs apart, the pair sees both tracks in series.
            apart = len(nets) == 2 and section.gap is None
            values.append(line.impedance * (2 if apart else 1))
            lengths.append(length)
            delays.append(line.delay)
            shapes.append((layer, section))
        if not values:
            result.impedance_note = "no plane or ground copper near the track"
            return None
        order = np.argsort(values)
        z, w = np.array(values)[order], np.array(lengths)[order]
        cumulative = np.cumsum(w) / w.sum()

        low, middle, high = (min(np.searchsorted(cumulative, s), len(z) - 1) for s in (0.05, 0.5, 0.95))
        result.impedance, result.low, result.high = float(z[middle]), float(z[low]), float(z[high])
        _, typical = shapes[order[middle]]
        apart = len(nets) == 2 and typical.gap is None
        ends = factory_range(typical, self.limits.width_variation, self.limits.height_variation)
        result.factory_low, result.factory_high = (e * (2 if apart else 1) for e in ends)
        result.width, result.gap = typical.width, typical.gap
        if result.target:
            share = self.limits.tolerance / 100
            least, most = result.target * (1 - share), (result.target_high or result.target) * (1 + share)
            inside = (z >= least) & (z <= most)
            result.within = float(w[inside].sum() / (w.sum() + unreferenced))
            result.impedance_status = "pass" if least <= result.impedance <= most else "fail"
            if result.impedance_status == "fail":
                self._fix_impedance(result, nets, list(zip(shapes, values, lengths)), least, most)
        else:
            result.impedance_note = "no target was given"
        return float(np.average(delays, weights=lengths))

    def _fix_impedance(self, result, nets, pieces, least, most):
        """Suggest a size for each layer whose middle impedance misses the target."""
        for layer in self.board.copper_layers:
            here = sorted(((value, length, section) for (c, section), value, length in pieces if c == layer),
                          key=lambda h: h[0])
            total = sum(h[1] for h in here)
            if total < 0.1 * sum(p[2] for p in pieces):
                continue
            middle = np.searchsorted(np.cumsum([h[1] for h in here]), total / 2)
            value, _, section = here[min(middle, len(here) - 1)]
            if least <= value <= most:
                continue
            ohms = result.target if value < least else result.target_high or result.target
            result.fixes += impedance_fixes(layer, section, ohms, len(nets) == 2 and section.gap is None,
                                            self.board.size_limits.get((nets[0], layer)))

    def _sections(self, nets):
        """Length of the first net's track on each layer with each distinct cross-section."""
        sections = defaultdict(float)
        for layer in self.board.copper_layers:
            own = chords(self.tracks[nets[0], layer])
            if not len(own):
                continue
            partner = chords(self.tracks[nets[1], layer]) if len(nets) > 1 else np.empty((0, 5))
            samples, weights, _ = _sample(own, PROFILE_STEP)
            planes = self._planes(layer, samples)
            beside = self.areas[layer].edges
            done = 0
            for chord in own:
                length = math.dist(chord[:2], chord[2:4])
                count = max(1, math.ceil(length / PROFILE_STEP))
                positions = (np.arange(count) + 0.5) * length / count
                gaps = self._gaps(chord, positions, partner, beside)
                for i in range(count):
                    key = self.stack.section(layer, chord[4], *gaps[i][:4], *(p[done + i] for p in planes))
                    sections[layer, key] += weights[done + i]
                done += count
        return sections

    def _crosstalk(self, result, nets, delay):
        noise = Noise()
        beside_what = defaultdict(float)  # by neighbour and shape: mm
        for layer in self.board.copper_layers:
            own = chords(self.tracks[nets[0], layer])
            if not len(own):
                continue
            partner = chords(self.tracks[nets[1], layer]) if len(nets) > 1 else np.empty((0, 5))
            samples, weights, piece = _sample(own, CROSSTALK_STEP)
            planes = self._planes(layer, samples)
            for number, chord in enumerate(own):
                mine = np.flatnonzero(piece == number)
                length = math.dist(chord[:2], chord[2:4])
                positions = (np.arange(len(mine)) + 0.5) * length / len(mine)
                gaps = self._gaps(chord, positions, partner, self.areas[layer].edges)
                beside = run_neighbours(chord, positions, [g[4:] for g in gaps], *self.others[layer], nets, self.partner,
                                        [g[2] for g in gaps], [g[3] for g in gaps])
                for i, sample in enumerate(mine):
                    if not beside[i]:
                        continue
                    gap, second = gaps[i][:2]
                    section = self.stack.section(layer, chord[4], gap, second, math.inf, math.inf,
                                                 *(p[sample] for p in planes))
                    if not section.plane_below and not section.plane_above:
                        continue  # reported as a missing plane
                    for net, distance, width, between, other in beside[i]:
                        shape = round(width, 3), rounded(between), None if other is None else round(float(other), 3)
                        beside_what[self.names.get(net, net), section, shape] += weights[sample]
                        near, far = coupling(section, rounded(distance), *shape)
                        noise.add(self.names.get(net, net), weights[sample], near, far)
        strongest = noise.worst(self.limits.rise, delay)[:2]
        result.crosstalk = 100 * sum(share for share, _, _ in strongest)
        result.crosstalk_from = [(name, length) for _, name, length in strongest]
        result.crosstalk_status = "pass" if round(result.crosstalk, 1) <= self.limits.crosstalk else "fail"
        if result.crosstalk_status == "fail":
            # Half of the limit for each of the two, in the shape that most of each run has.
            needed = []
            for _, name, length in strongest:
                _, section, shape = max((k for k in beside_what if k[0] == name), key=beside_what.get)
                needed.append(clear_space(section, shape, length, self.limits.crosstalk / 200, self.limits.rise, delay))
            result.clear_space = None if None in needed else max(needed)

    @staticmethod
    def _gaps(chord, positions, partner, beside):
        """(gap to partner, partner width, copper left, copper right, own left, own right) at each position."""
        half = chord[4] / 2
        reach = 2 * COUPLED + BESIDE
        across, index = crossings(chord, positions, partner[:, :4], reach)
        if len(index):
            direction = chord[2:4] - chord[:2]
            other = partner[index, 2:4] - partner[index, :2]
            sine = np.abs(direction[0] * other[:, 1] - direction[1] * other[:, 0]) / (
                np.hypot(*direction) * np.hypot(*other.T))
            across[:, sine > 0.26] = np.nan  # more than 15 degrees apart
        copper, _ = crossings(chord, positions, beside, reach)
        result = []
        for i in range(len(positions)):
            low, high, gap, width = -half, half, None, None
            sideways = np.abs(across[i])
            if len(index) and not np.isnan(sideways).all():
                nearest = np.nanargmin(sideways)
                other_half = partner[index[nearest], 4] / 2
                space = sideways[nearest] - half - other_half
                if 0.02 <= space <= COUPLED:
                    gap, width = space, 2 * other_half
                    centre = across[i, nearest]
                    low, high = min(low, centre - other_half), max(high, centre + other_half)
            row = copper[i][~np.isnan(copper[i])]
            left = low - row[row < low].max(initial=-math.inf)
            right = row[row > high].min(initial=math.inf) - high
            result.append((gap, width, left, right, low, high))
        return result

    def _planes(self, layer, points):
        """For each point, the nearest layer below and above with copper there."""
        layers = self.board.copper_layers
        here = layers.index(layer)
        found = []
        for others in (layers[here + 1:], layers[:here][::-1]):
            nearest = np.full(len(points), None, dtype=object)
            for other in others:
                missing = np.flatnonzero(np.equal(nearest, None))
                if len(missing):
                    covered = self.areas[other].covering(points[missing]) >= 0
                    nearest[missing[covered]] = other
            found.append(nearest)
        return found

    def _plane(self, result, nets):
        holes = np.array([h for n in nets for h in self.holes[n]]).reshape(-1, 3)
        layers = self.board.copper_layers
        for layer in layers:
            parts = [_sample(chords(self.tracks[n, layer]), PLANE_STEP) for n in nets]
            points = np.concatenate([p[0] for p in parts])
            if not len(points):
                continue
            weights = np.concatenate([p[1] for p in parts])
            side = np.concatenate([np.full(len(p[0]), i) for i, p in enumerate(parts)])
            here = layers.index(layer)
            near = [c for c in layers[max(here - 1, 0):here + 2] if c != layer]
            near.sort(key=lambda c: self.stack.distance(layer, c))
            reference = np.full(len(points), "", dtype=object)
            for other in near:
                area = self.areas[other]
                index = area.covering(points)
                use = (index >= 0) & (reference == "")
                reference[use] = [area.fills[i].net or "unnamed copper" for i in index[use]]
            if len(holes):
                clear = np.hypot(points[:, None, 0] - holes[:, 0], points[:, None, 1] - holes[:, 1])
                skip = (clear < holes[:, 2] + VIA_MARGIN).any(axis=1)
            else:
                skip = np.zeros(len(points), dtype=bool)
            for net in set(reference[~skip]) - {""}:
                if not is_ground(net):
                    length = weights[(reference == net) & ~skip].sum() / len(nets)
                    result.power_reference[net] = result.power_reference.get(net, 0.0) + float(length)
            missing = np.flatnonzero((reference == "") & ~skip)
            present = np.flatnonzero((reference != "") & ~skip)
            if not len(missing):
                continue
            tree = cKDTree(points[present]) if len(present) else None
            for group in _clusters(points[missing]):
                members = missing[group]
                length = max(weights[members[side[members] == s]].sum() for s in range(len(nets)))
                around = set()
                if tree is not None:
                    for hits in tree.query_ball_point(points[members], CLUSTER):
                        around |= set(reference[present[hits]])
                if len(around) > 1 or length >= self.limits.plane_gap:
                    middle = tuple(float(v) for v in points[members].mean(axis=0))
                    result.breaks.append(PlaneBreak(
                        middle, layer, float(length), sorted(around), self.board.shown(middle)))


class _Stack:
    """Turns the board's stackup into cross-sections for the field solver."""

    def __init__(self, board):
        self.layers = board.copper_layers
        self.items = [s for s in board.stackup if s.kind in ("copper", "dielectric")]
        self.place = {s.name: i for i, s in enumerate(self.items) if s.kind == "copper"}
        self.masks = [s for s in board.stackup if s.kind == "mask"]
        self.problem = ""
        if not self.items:
            self.problem = "the board has no stackup"
        elif set(self.layers) - set(self.place):
            self.problem = "the stackup does not list every copper layer"
        elif any(not s.thickness or (s.kind == "dielectric" and not s.epsilon_r) for s in self.items):
            self.problem = "the stackup is missing thicknesses or dielectric constants"

    def distance(self, a, b):
        if self.problem:
            return abs(self.layers.index(a) - self.layers.index(b))
        low, high = sorted((self.place[a], self.place[b]))
        return sum(s.thickness for s in self.items[low + 1:high])

    def section(self, layer, width, gap, second, left, right, plane_below, plane_above):
        here = self.place[layer]
        down = self._sheets(self.items[here + 1:], plane_below)
        up = self._sheets(self.items[:here][::-1], plane_above)
        below, above = bool(plane_below), bool(plane_above)
        mask = None
        if layer == self.layers[-1] and layer != self.layers[0]:
            down, up, below, above = up, down, above, below
        if layer in (self.layers[0], self.layers[-1]):
            cover = [m for m in self.masks if m.name[0] == layer[0]]
            if cover and cover[0].thickness:
                mask = (cover[0].thickness, cover[0].epsilon_r or MASK_ER)
            beside = 1.0
        else:
            beside = (down[0][1] + up[0][1]) / 2
        return CrossSection(
            width=round(width, 4),
            thickness=self.items[here].thickness,
            below=down, above=up, plane_below=below, plane_above=above,
            gap=None if gap is None else round(gap, 2),
            second_width=None if second is None else round(second, 4),
            side_left=_round_side(left), side_right=_round_side(right),
            fill_er=beside, mask=mask,
        )

    @staticmethod
    def _sheets(items, plane):
        sheets, er = [], 1.0
        for item in items:
            if item.name == plane:
                break
            er = item.epsilon_r if item.kind == "dielectric" else er
            sheets.append((item.thickness, er))
        return tuple(sheets)


def _round_side(distance):
    """Group nearly equal spacings so that each is solved only once."""
    if distance > BESIDE:
        return None
    step = 0.01 if distance < 0.3 else 0.05 if distance < 0.6 else 0.1
    return round(max(round(distance / step) * step, 0.02), 3)


def _sample(pieces, step):
    """Points along the pieces, the length each stands for, and its piece."""
    if not len(pieces):
        return np.empty((0, 2)), np.empty(0), np.empty(0, dtype=int)
    lengths = np.hypot(pieces[:, 2] - pieces[:, 0], pieces[:, 3] - pieces[:, 1])
    counts = np.maximum(1, np.ceil(lengths / step).astype(int))
    piece = np.repeat(np.arange(len(pieces)), counts)
    offset = np.arange(counts.sum()) - np.repeat(np.cumsum(counts) - counts, counts)
    share = ((offset + 0.5) / counts[piece])[:, None]
    points = pieces[piece, :2] + share * (pieces[piece, 2:4] - pieces[piece, :2])
    return points, (lengths / counts)[piece], piece


def _clusters(points):
    links = cKDTree(points).query_pairs(CLUSTER, output_type="ndarray")
    graph = coo_matrix((np.ones(len(links)), (links[:, 0], links[:, 1])), (len(points), len(points)))
    count, label = connected_components(graph, directed=False)
    return [np.flatnonzero(label == i) for i in range(count)]
