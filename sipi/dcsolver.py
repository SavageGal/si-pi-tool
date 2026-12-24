"""Direct current through a net's copper.

Copper areas become square cells, small beside edges and contacts and larger
in open copper. Tracks become chains of resistors, and vias join the layers. Pads and vias hold one voltage over their whole face.
"""

import math
from dataclasses import dataclass
from typing import Tuple

import numpy as np
from scipy.ndimage import distance_transform_edt, maximum_filter, minimum_filter
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components
from scipy.sparse.linalg import splu

from .geometry import CopperAreas, chords

COPPER = 1.724e-5  # ohm mm at 20 C
TEMPERATURE_COEFFICIENT = 0.00393
DEFAULT_THICKNESS = 0.035  # mm, when the stackup does not say
CELL = 0.05  # mm, the smallest cells; the narrow copper between vias needs them
MAX_RASTER = 4_000_000  # smallest cells per layer of a net, before merging
LEVELS = 5  # how often four cells may merge into one
MARGIN = 3  # open blocks needed around a merged one; with 1, results move by about 2%
TRACK_STEP = 0.2  # mm
NARROW = 2.0  # mm; copper areas wider than this are not looked at for heating


@dataclass
class Flow:
    """Current through one place in the copper."""

    kind: str  # "via", "hole", "track" or "copper area"
    at: Tuple[float, float]
    layer: str  # empty for a via or a hole
    width: float  # mm; the drill for a via or a hole
    section: float  # mm² of copper
    amps: float


class Network:
    """Resistors of one or more nets, with a node for every pad."""

    def __init__(self, board, celsius=20.0, plating=0.02):
        self.board = board
        self.rho = COPPER * (1 + TEMPERATURE_COEFFICIENT * (celsius - 20))
        self.plating = plating
        self.size = 0
        self.resistors = []  # arrays of node, node, siemens
        self.joined = []  # pairs of nodes at the same voltage
        self.pad_node = {}  # id(pad): node
        self.heights = layer_depths(board)
        self.barrels, self.strips, self.grids = [], [], []  # where flows() looks

    def _nodes(self, count):
        first = self.size
        self.size += count
        return np.arange(first, self.size)

    def add_resistor(self, a, b, ohms):
        if ohms <= 0:
            self.joined.append((a, b))
        else:
            self.resistors.append(([a], [b], [1 / ohms]))

    def add_net(self, net):
        board = self.board
        pads = [p for p in board.pads if p.net == net]
        vias = [v for v in board.vias if v.net == net]
        fills = [f for f in board.fills if f.net == net]
        for pad, node in zip(pads, self._nodes(len(pads))):
            self.pad_node[id(pad)] = node

        barrels = [(v.at, v.size / 2, v.drill, self._span(v.layers)) for v in vias]
        barrels += [(p.at, min(p.size) / 2, p.drill, p.layers) for p in pads if p.drill and len(p.layers) > 1]
        barrel_nodes = [dict(zip(layers, self._nodes(len(layers)))) for *_, layers in barrels]
        for number, ((at, _, drill, layers), nodes) in enumerate(zip(barrels, barrel_nodes)):
            wall = math.pi * (drill + self.plating) * self.plating
            ohms = [self.rho * abs(self.heights[a] - self.heights[b]) / wall for a, b in zip(layers, layers[1:])]
            self.barrels.append(("via" if number < len(vias) else "hole", at, drill, wall, [nodes[n] for n in layers], ohms))
            for a, b in zip(layers, layers[1:]):
                self.add_resistor(nodes[a], nodes[b], self.rho * abs(self.heights[a] - self.heights[b]) / wall)

        for layer in board.copper_layers:
            self._layer(layer, [f for f in fills if f.layer == layer],
                        [t for t in board.tracks if t.net == net and t.layer == layer],
                        [p for p in pads if layer in p.layers],
                        [(at, radius, n[layer]) for (at, radius, _, _), n in zip(barrels, barrel_nodes) if layer in n])

    def _span(self, ends):
        layers = self.board.copper_layers
        places = sorted(layers.index(e) for e in ends if e in layers)
        return tuple(layers[places[0]:places[-1] + 1])

    def _sheet(self, layer):
        for s in self.board.stackup:
            if s.name == layer and s.thickness:
                return s.thickness / self.rho
        return DEFAULT_THICKNESS / self.rho

    def _layer(self, layer, fills, tracks, pads, barrels):
        pieces = chords(tracks)
        contacts = [(*p.at, max(p.size) / 2 * math.sqrt(2)) for p in pads] + [(*at, radius) for at, radius, _ in barrels]
        for x0, y0, x1, y1, width in pieces:
            count = max(2, math.ceil(math.hypot(x1 - x0, y1 - y0) / TRACK_STEP) + 1)
            contacts += [(x, y, width / 2) for x, y in zip(np.linspace(x0, x1, count), np.linspace(y0, y1, count))]
        grid = _Grid(self, fills, self._sheet(layer), contacts)
        self.grids.append((layer, grid))
        ends = pieces[:, :4].reshape(-1, 2)
        spots = np.concatenate([ends, np.array([p.at for p in pads] + [b[0] for b in barrels]).reshape(-1, 2)])
        nodes = np.concatenate([self._nodes(len(ends)), [self.pad_node[id(p)] for p in pads],
                                [b[2] for b in barrels]]).astype(int)

        for pad in pads:
            node = self.pad_node[id(pad)]
            self._join(node, nodes[_in_pad(pad, spots)])
            grid.touch(node, pad.at, max(pad.size) / 2 * math.sqrt(2), lambda p, pad=pad: _in_pad(pad, p))
        for at, radius, node in barrels:
            near = np.hypot(*(spots - at).T) <= radius
            self._join(node, nodes[near])
            grid.touch(node, at, radius)

        for x0, y0, x1, y1, width in pieces:
            start, direction = np.array([x0, y0]), np.array([x1 - x0, y1 - y0])
            length = math.hypot(*direction)
            along = np.clip((spots - start) @ direction / length, 0, length)
            gap = np.hypot(*(spots - start - along[:, None] * direction / length).T)
            on = np.flatnonzero(gap <= width / 2 + 1e-6)
            steps = np.linspace(0, length, max(1, math.ceil(length / TRACK_STEP)) + 1)[1:-1]
            t = np.concatenate([along[on], steps])
            chain = np.concatenate([nodes[on], self._nodes(len(steps))])
            order = np.argsort(t, kind="stable")
            t, chain = t[order], chain[order]
            places = start + t[:, None] * direction / length
            inside = grid.holds(places)
            for node, place in zip(chain[inside], places[inside]):
                grid.touch(node, place, width / 2)
            gaps = np.diff(t)
            same = gaps < 1e-6
            self.joined += list(zip(chain[:-1][same], chain[1:][same]))
            # Track inside a copper area of its own net adds no copper.
            real = ~same & ~(inside[:-1] & inside[1:])
            if real.any():
                siemens = self._sheet(layer) * width / gaps[real]
                self.resistors.append((chain[:-1][real], chain[1:][real], siemens))
                self.strips.append((layer, width, chain[:-1][real], chain[1:][real], siemens,
                                    (places[:-1] + places[1:])[real] / 2))

    def _join(self, node, others):
        self.joined += [(node, o) for o in others]

    def flows(self, volts):
        """The current in every via and track piece, and in the narrow parts of copper areas."""
        for kind, at, drill, wall, nodes, ohms in self.barrels:
            v = volts[nodes]
            amps = [abs(a - b) / r for a, b, r in zip(v, v[1:], ohms) if r > 0 and not math.isnan(a - b)]
            if amps:
                yield Flow(kind, at, "", drill, wall, float(max(amps)))
        for layer, width, a, b, siemens, places in self.strips:
            amps = np.nan_to_num(np.abs(volts[a] - volts[b]) * siemens)
            worst = int(np.argmax(amps))
            yield Flow("track", tuple(map(float, places[worst])), layer, float(width),
                       float(width) * self._sheet(layer) * self.rho, float(amps[worst]))
        for layer, grid in self.grids:
            for at, width, amps in grid.necks(volts, self._sheet(layer)):
                yield Flow("copper area", at, layer, width, width * self._sheet(layer) * self.rho, amps)

    def solve(self, held, currents):
        """Voltage of every node; nan where no path leads to a held node.

        held maps nodes to volts. currents maps nodes to the amps leaving there.
        """
        links = np.array(self.joined, dtype=int).reshape(-1, 2)
        graph = coo_matrix((np.ones(len(links)), (links[:, 0], links[:, 1])), (self.size, self.size))
        count, group = connected_components(graph, directed=False)
        a = group[np.concatenate([np.asarray(r[0]) for r in self.resistors] or [np.empty(0, int)]).astype(int)]
        b = group[np.concatenate([np.asarray(r[1]) for r in self.resistors] or [np.empty(0, int)]).astype(int)]
        g = np.concatenate([np.asarray(r[2]) for r in self.resistors] or [np.empty(0)])
        keep = a != b
        a, b, g = a[keep], b[keep], g[keep]

        volts = np.full(count, np.nan)
        for node, v in held.items():
            volts[group[node]] = v
        _, island = connected_components(coo_matrix((g, (a, b)), (count, count)), directed=False)
        fed = np.isin(island, np.unique(island[~np.isnan(volts)]))
        demand = np.zeros(count)
        for node, amps in currents.items():
            demand[group[node]] += amps
        matrix = coo_matrix((np.concatenate([g, g, -g, -g]),
                             (np.concatenate([a, b, a, b]), np.concatenate([a, b, b, a]))), (count, count)).tocsr()
        free = np.flatnonzero(np.isnan(volts) & fed)
        fixed = np.flatnonzero(~np.isnan(volts))
        if len(free):
            rows = matrix[free]
            right = -demand[free] - rows[:, fixed] @ volts[fixed]
            volts[free] = _solve(rows[:, free], right)
        return volts[group]


def _solve(matrix, right):
    # This ordering suits symmetric grids; the default one is many times slower here.
    return splu(matrix.tocsc(), permc_spec="MMD_AT_PLUS_A", diag_pivot_thresh=0,
                options={"SymmetricMode": True}).solve(right)


class _Grid:
    """The filled cells of one net on one layer."""

    def __init__(self, network, fills, sheet, contacts):
        self.network, self.cell = network, CELL
        self.node = np.empty((0, 0), dtype=int)
        if not fills:
            return
        points = np.concatenate([np.asarray(f.points) for f in fills])
        self.origin = points.min(axis=0)
        width, height = points.max(axis=0) - self.origin
        self.cell = cell = max(CELL, math.sqrt(width * height / MAX_RASTER))
        block = 2 ** LEVELS
        nx, ny = (max(math.ceil(side / cell / block), 1) * block for side in (width, height))
        x = self.origin[0] + (np.arange(nx) + 0.5) * cell
        y = self.origin[1] + (np.arange(ny) + 0.5) * cell
        centres = np.stack(np.meshgrid(x, y), axis=-1).reshape(-1, 2)
        filled = (CopperAreas(fills).covering(centres) >= 0).reshape(ny, nx)
        level = self._levels(filled, contacts)
        # Every cell of a merged block is known by the block's first cell.
        rows, columns = np.nonzero(filled)
        size = 1 << level[rows, columns]
        first = rows // size * size * nx + columns // size * size
        blocks, number = np.unique(first, return_inverse=True)
        self.node = np.full((ny, nx), -1)
        self.node[rows, columns] = network._nodes(len(blocks))[number]
        side = 2.0 ** level
        for near, far in ((np.s_[:, :-1], np.s_[:, 1:]), (np.s_[:-1], np.s_[1:])):
            a, b = self.node[near], self.node[far]
            both = (a >= 0) & (b >= 0) & (a != b)
            # Copper one small cell wide, between the middles of the two blocks.
            network.resistors.append((a[both], b[both], sheet * 2 / (side[near] + side[far])[both]))

    def _levels(self, filled, contacts):
        """How often each cell merges: only well inside open copper."""
        clear = filled.copy()
        for x, y, radius in contacts:
            (x0, x1), (y0, y1) = self._index([(x - radius, y - radius), (x + radius, y + radius)])
            clear[max(y0 - 1, 0):max(y1 + 2, 0), max(x0 - 1, 0):max(x1 + 2, 0)] = False
        level = np.zeros(filled.shape, dtype=np.int64)
        for n in range(1, LEVELS + 1):
            clear = clear.reshape(clear.shape[0] // 2, 2, clear.shape[1] // 2, 2).all(axis=(1, 3))
            merged = minimum_filter(clear, 2 * MARGIN + 1, mode="constant", cval=False)
            level[np.repeat(np.repeat(merged, 2 ** n, axis=0), 2 ** n, axis=1)] = n
        return level

    def necks(self, volts, sheet):
        """(place, width, amps) along the middle of the narrow parts."""
        if not self.node.size:
            return []
        node, filled = self.node, self.node >= 0
        clear = distance_transform_edt(np.pad(filled, 1))[1:-1, 1:-1]
        widths = (2 * clear - 0.5) * self.cell  # half a cell between an odd and an even count
        middle = filled & (clear >= maximum_filter(clear, 3) - 1e-9) & (widths <= NARROW)
        rows, columns = np.nonzero(middle)
        if not len(rows):
            return []
        # The current through each block, from the faces it shares with its neighbours.
        used, number = np.unique(node[filled], return_inverse=True)
        index = np.full(node.shape, -1)
        index[filled] = number
        cells = np.bincount(number)
        v = volts[used]
        side = np.sqrt(cells)
        density = np.zeros(len(used))
        for near, far in ((np.s_[:, :-1], np.s_[:, 1:]), (np.s_[:-1], np.s_[1:])):
            a, b = index[near], index[far]
            both = (a >= 0) & (b >= 0) & (a != b)
            a, b = a[both], b[both]
            amps = np.nan_to_num(sheet * 2 / (side[a] + side[b]) * (v[a] - v[b]))
            through = np.bincount(a, amps, len(used)) + np.bincount(b, amps, len(used))
            density += (through / 2 / (side * self.cell)) ** 2
        amps = np.sqrt(density)[index[rows, columns]] * widths[rows, columns]
        # Only the busiest of each width can matter.
        order = np.argsort(-amps, kind="stable")
        _, first = np.unique(np.round(widths[rows, columns][order], 2), return_index=True)
        return [((float(self.origin[0] + (columns[i] + 0.5) * self.cell), float(self.origin[1] + (rows[i] + 0.5) * self.cell)),
                 float(widths[rows[i], columns[i]]), float(amps[i])) for i in order[first]]

    def _index(self, points):
        return np.floor((np.asarray(points) - self.origin) / self.cell).astype(int).T

    def holds(self, points):
        if not self.node.size:
            return np.zeros(len(points), dtype=bool)
        x, y = self._index(points)
        ok = (x >= 0) & (y >= 0) & (x < self.node.shape[1]) & (y < self.node.shape[0])
        ok[ok] = self.node[y[ok], x[ok]] >= 0
        return ok

    def touch(self, node, at, radius, shape=None):
        """Join a node to the cells under a pad, via or track end."""
        if not self.node.size:
            return
        if shape is None:
            radius += self.cell / 2  # so that the edge falls at the radius on average
        (x0, x1), (y0, y1) = self._index([np.subtract(at, radius), np.add(at, radius)])
        x0, y0 = max(x0, 0), max(y0, 0)
        x1, y1 = min(x1 + 1, self.node.shape[1]), min(y1 + 1, self.node.shape[0])
        if x0 >= x1 or y0 >= y1:
            return
        ys, xs = np.mgrid[y0:y1, x0:x1]
        centres = self.origin + (np.stack([xs, ys], axis=-1).reshape(-1, 2) + 0.5) * self.cell
        under = shape(centres) if shape else np.hypot(*(centres - at).T) <= radius
        cells = self.node[ys.ravel()[under], xs.ravel()[under]]
        cells = cells[cells >= 0]
        if not len(cells) and self.holds([at])[0]:
            x, y = self._index([at])
            cells = self.node[y, x]
        self.network._join(node, cells)


def _in_pad(pad, points):
    offset = np.asarray(points) - pad.at
    angle = math.radians(pad.angle)
    cos, sin = math.cos(angle), math.sin(angle)
    u = offset[:, 0] * cos - offset[:, 1] * sin
    v = offset[:, 0] * sin + offset[:, 1] * cos
    return (np.abs(u) <= pad.size[0] / 2 + 1e-6) & (np.abs(v) <= pad.size[1] / 2 + 1e-6)


def layer_depths(board):
    """Depth of the middle of each copper layer below the top, in mm."""
    heights, depth = {}, 0.0
    for s in board.stackup:
        if s.kind == "mask":
            continue
        t = s.thickness or 0.0
        if s.kind == "copper":
            heights[s.name] = depth + t / 2
        depth += t
    if set(board.copper_layers) <= set(heights):
        return heights
    # Without a stackup, assume a 1.6 mm board with evenly spaced layers.
    step = 1.6 / max(len(board.copper_layers) - 1, 1)
    return {name: i * step for i, name in enumerate(board.copper_layers)}
