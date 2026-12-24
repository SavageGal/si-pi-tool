"""Impedance of one or two tracks from a 2D electrostatic solution.

The cross-section is cut into a grid of rectangles that is finest at the
copper edges, where the field is strongest. Solving it once with the real
dielectrics and once with air gives the impedance and the signal speed.
Copper is treated as lossless and dielectric constants as fixed.
"""

import math
from dataclasses import dataclass, replace
from functools import lru_cache
from typing import Optional, Tuple

import numpy as np
from scipy.sparse import coo_matrix
from scipy.sparse.linalg import splu, spsolve

EPS0 = 8.8541878128e-12
C0 = 299792458.0


@dataclass(frozen=True)
class CrossSection:
    """All sizes in millimetres. Dielectrics are (thickness, constant) pairs,
    listed outwards from the track."""

    width: float
    thickness: float
    below: Tuple[Tuple[float, float], ...]
    above: Tuple[Tuple[float, float], ...] = ()
    plane_below: bool = True
    plane_above: bool = False
    gap: Optional[float] = None  # to the other track of a pair, edge to edge
    second_width: Optional[float] = None
    side_left: Optional[float] = None  # to copper on the same layer
    side_right: Optional[float] = None
    fill_er: float = 1.0  # the material beside the track
    mask: Optional[Tuple[float, float]] = None  # solder mask over an outer track


@dataclass(frozen=True)
class Line:
    impedance: float  # ohms; differential when there are two tracks
    effective_er: float

    @property
    def delay(self):
        """Picoseconds per millimetre."""
        return math.sqrt(self.effective_er) / C0 * 1e9


@lru_cache(maxsize=None)
def solve(section, detail=12):
    """Impedance of the cross-section. Higher detail means a finer grid."""
    if not section.plane_below and not section.plane_above \
            and section.side_left is None and section.side_right is None and section.gap is None:
        raise ValueError("a single track needs a plane or copper beside it")
    problem = _Problem(section, detail)
    filled = problem.capacitance(problem.er)
    air = problem.capacitance(np.ones_like(problem.er))
    return Line(1 / (C0 * math.sqrt(filled * air)), filled / air)


class _Problem:
    def __init__(self, s, detail, tracks=None):
        height_below = sum(t for t, _ in s.below)
        height_above = sum(t for t, _ in s.above)
        pair = s.gap is not None
        second = (s.second_width or s.width) if pair else 0.0
        if tracks is None:
            tracks = [(0.0, s.width)]
            if pair:
                tracks.append((s.width + s.gap, s.width + s.gap + second))
        total = tracks[-1][1]
        planes = [h for h, used in ((height_below, s.plane_below), (height_above, s.plane_above)) if used]
        reach = 8 * max([*planes, total])

        # Open sides end in still air (or board) far from the tracks.
        bottom = -height_below - (0 if s.plane_below else reach)
        top = s.thickness + height_above + (0 if s.plane_above else reach)
        left = -(s.side_left + 3 * s.thickness + s.width if s.side_left is not None else reach)
        right = total + (s.side_right + 3 * s.thickness + s.width if s.side_right is not None else reach)

        x_marks = {left, right, *(x for t in tracks for x in t)}
        if s.side_left is not None:
            x_marks.add(-s.side_left)
        if s.side_right is not None:
            x_marks.add(total + s.side_right)
        y_marks = {bottom, 0.0, s.thickness, top}
        y = 0.0
        for t, _ in s.below:
            y -= t
            y_marks.add(y)
        y = s.thickness
        for t, _ in s.above:
            y += t
            y_marks.add(y)
        if s.mask:
            m = s.mask[0]
            y_marks |= {m, s.thickness + m}
            for a, b in tracks:
                x_marks |= {x for x in (a - m, b + m) if left < x < right}

        x_edges = sorted(x for t in tracks for x in t)
        if s.side_left is not None:
            x_edges.append(-s.side_left)
        if s.side_right is not None:
            x_edges.append(total + s.side_right)
        smallest = min([*(b - a for a, b in tracks), *(c - b for (_, b), (c, _) in zip(tracks, tracks[1:])), *planes,
                        *(d for d in (s.side_left, s.side_right) if d)])
        finest = smallest / (3 * detail)
        self.x = _grid(sorted(x_marks), x_edges, finest)
        self.y = _grid(sorted(y_marks), [0.0, s.thickness], min(finest, s.thickness / 4))

        xc = (self.x[1:] + self.x[:-1]) / 2
        yc = (self.y[1:] + self.y[:-1]) / 2
        er = np.ones((len(yc), len(xc)))
        er[(yc > 0) & (yc < s.thickness)] = s.fill_er
        y = 0.0
        for t, e in s.below:
            er[(yc < y) & (yc > y - t)] = e
            y -= t
        y = s.thickness
        for t, e in s.above:
            er[(yc > y) & (yc < y + t)] = e
            y += t
        if s.mask:
            m, e = s.mask
            er[(yc > 0) & (yc < m)] = e
            copper = list(tracks)
            if s.side_left is not None:
                copper.append((left, -s.side_left))
            if s.side_right is not None:
                copper.append((total + s.side_right, right))
            for a, b in copper:
                coat = np.ix_((yc > 0) & (yc < s.thickness + m), (xc > a - m) & (xc < b + m))
                er[coat] = e
        self.er = er

        tiny = finest * 1e-6
        nx, ny = len(self.x), len(self.y)
        fixed = np.full((ny, nx), np.nan)
        if s.plane_below:
            fixed[0] = 0
        if s.plane_above:
            fixed[-1] = 0
        rows = (self.y > -tiny) & (self.y < s.thickness + tiny)
        if s.side_left is not None:
            fixed[np.ix_(rows, self.x < -s.side_left + tiny)] = 0
        if s.side_right is not None:
            fixed[np.ix_(rows, self.x > total + s.side_right - tiny)] = 0
        volts = (0.5, -0.5) if pair else [1.0] * len(tracks)
        for (a, b), v in zip(tracks, volts):
            fixed[np.ix_(rows, (self.x > a - tiny) & (self.x < b + tiny))] = v
        self.fixed = fixed.ravel()
        node = np.arange(nx * ny).reshape(ny, nx)
        self.copper = [node[np.ix_(rows, (self.x > a - tiny) & (self.x < b + tiny))].ravel() for a, b in tracks]

    def _links(self, er):
        """Capacitance between neighbouring grid points: ends, values and the matrix, without EPS0."""
        dx, dy = np.diff(self.x), np.diff(self.y)
        nx, ny = len(self.x), len(self.y)
        node = np.arange(nx * ny).reshape(ny, nx)
        # Each cell shares its permittivity between its two parallel edges.
        across = np.zeros((ny, nx - 1))
        across[:-1] += er * dy[:, None] / 2
        across[1:] += er * dy[:, None] / 2
        across /= dx
        along = np.zeros((ny - 1, nx))
        along[:, :-1] += er * dx / 2
        along[:, 1:] += er * dx / 2
        along /= dy[:, None]
        a = np.concatenate([node[:, :-1].ravel(), node[:-1].ravel()])
        b = np.concatenate([node[:, 1:].ravel(), node[1:].ravel()])
        g = np.concatenate([across.ravel(), along.ravel()])
        size = nx * ny
        matrix = coo_matrix(
            (np.concatenate([g, g, -g, -g]),
             (np.concatenate([a, b, a, b]), np.concatenate([a, b, b, a]))), (size, size)).tocsr()
        return a, b, g, matrix

    def capacitance(self, er):
        """Farads per metre, from the stored energy at one volt."""
        a, b, g, matrix = self._links(er)
        free = np.isnan(self.fixed)
        v = np.where(free, 0.0, self.fixed)
        rest = matrix[free]
        v[free] = spsolve(rest[:, free].tocsc(), -(rest @ v), permc_spec="MMD_AT_PLUS_A")
        return EPS0 * float(np.sum(g * (v[a] - v[b]) ** 2))


class Conductors(_Problem):
    """Any number of tracks side by side, given as (left, right), in the section's surroundings."""

    def __init__(self, section, detail, tracks):
        super().__init__(replace(section, gap=None, second_width=None), detail, list(tracks))
        self.fixed[np.concatenate(self.copper)] = 0.0  # one at a time is raised to a volt

    def charges(self, er):
        """The capacitance matrix in farads per metre."""
        *_, matrix = self._links(er)
        free = np.isnan(self.fixed)
        rest = matrix[free]
        volts = np.zeros((len(self.fixed), len(self.copper)))
        for i, nodes in enumerate(self.copper):
            volts[nodes, i] = 1.0
        volts[free] = splu(rest[:, free].tocsc(), permc_spec="MMD_AT_PLUS_A").solve(-(rest @ volts))
        flux = matrix @ volts
        found = EPS0 * np.array([flux[nodes].sum(axis=0) for nodes in self.copper])
        return (found + found.T) / 2


def _grid(marks, edges, finest, growth=1.1):
    """Grid lines through every mark, growing away from the copper edges."""
    lines = [marks[0]]
    for a, b in zip(marks, marks[1:]):
        if b - a < 1e-9:
            continue

        def size(x):
            return finest + (growth - 1) * min(abs(x - e) for e in edges)

        points, x = [a], a
        while x < b:
            step = size(x)
            step = min(step, size(min(x + step, b)))
            x += step
            points.append(x)
        # Squeeze the steps so that the last one lands on b.
        points = np.array(points)
        lines.extend(a + (points[1:] - a) * (b - a) / (points[-1] - a))
    return np.array(lines)
