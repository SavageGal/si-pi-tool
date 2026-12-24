"""Direct current through a net's copper.

Copper areas become a grid of square cells, tracks become chains of resistors,
and vias join the layers. Pads and vias hold one voltage over their whole face.
"""

import math

import numpy as np
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components
from scipy.sparse.linalg import LinearOperator, cg, spsolve

from .geometry import CopperAreas, chords

COPPER = 1.724e-5  # ohm mm at 20 C
TEMPERATURE_COEFFICIENT = 0.00393
DEFAULT_THICKNESS = 0.035  # mm, when the stackup does not say
MAX_CELLS = 60_000  # per net; four times as many moved results by about 3%
FINEST, COARSEST = 0.05, 0.5  # mm, cell size
TRACK_STEP = 0.2  # mm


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
        area = sum(f.area for f in fills)
        cell = min(max(math.sqrt(area / MAX_CELLS), FINEST), COARSEST)
        for pad, node in zip(pads, self._nodes(len(pads))):
            self.pad_node[id(pad)] = node

        barrels = [(v.at, v.size / 2, v.drill, self._span(v.layers)) for v in vias]
        barrels += [(p.at, min(p.size) / 2, p.drill, p.layers) for p in pads if p.drill and len(p.layers) > 1]
        barrel_nodes = [dict(zip(layers, self._nodes(len(layers)))) for *_, layers in barrels]
        for (_, _, drill, layers), nodes in zip(barrels, barrel_nodes):
            wall = math.pi * (drill + self.plating) * self.plating
            for a, b in zip(layers, layers[1:]):
                self.add_resistor(nodes[a], nodes[b], self.rho * abs(self.heights[a] - self.heights[b]) / wall)

        for layer in board.copper_layers:
            grid = _Grid(self, [f for f in fills if f.layer == layer], cell, self._sheet(layer))
            self._layer(layer, grid, [t for t in board.tracks if t.net == net and t.layer == layer],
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

    def _layer(self, layer, grid, tracks, pads, barrels):
        pieces = chords(tracks)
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
                self.resistors.append((chain[:-1][real], chain[1:][real],
                                       self._sheet(layer) * width / gaps[real]))

    def _join(self, node, others):
        self.joined += [(node, o) for o in others]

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
    if len(right) < 5000:
        return np.atleast_1d(spsolve(matrix.tocsc(), right))
    # Large grids: conjugate gradients need far less memory and time.
    scale = 1 / matrix.diagonal()
    answer, failed = cg(matrix, right, rtol=1e-9, maxiter=50_000,
                        M=LinearOperator(matrix.shape, lambda x: scale * x, dtype=float))
    if failed:
        raise RuntimeError("the voltage drop calculation did not settle")
    return answer


class _Grid:
    """The filled cells of one net on one layer."""

    def __init__(self, network, fills, cell, sheet):
        self.network, self.cell = network, cell
        self.node = np.empty((0, 0), dtype=int)
        if not fills:
            return
        points = np.concatenate([np.asarray(f.points) for f in fills])
        self.origin = points.min(axis=0)
        nx, ny = np.maximum(np.ceil((points.max(axis=0) - self.origin) / cell).astype(int), 1)
        x = self.origin[0] + (np.arange(nx) + 0.5) * cell
        y = self.origin[1] + (np.arange(ny) + 0.5) * cell
        centres = np.stack(np.meshgrid(x, y), axis=-1).reshape(-1, 2)
        filled = (CopperAreas(fills).covering(centres) >= 0).reshape(ny, nx)
        self.node = np.full((ny, nx), -1)
        self.node[filled] = network._nodes(filled.sum())
        for a, b in ((self.node[:, :-1], self.node[:, 1:]), (self.node[:-1], self.node[1:])):
            both = (a >= 0) & (b >= 0)
            network.resistors.append((a[both], b[both], np.full(both.sum(), sheet)))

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
