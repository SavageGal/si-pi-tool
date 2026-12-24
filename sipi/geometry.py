"""Fast questions about copper areas: what covers a point, and what is beside it."""

import numpy as np

from .model import arc_points


class CopperAreas:
    """The filled areas on one layer."""

    def __init__(self, fills):
        self.fills = [f for f in fills if len(f.points) > 2]
        self._edges = [_edges(f.points) for f in self.fills]
        self.edges = np.concatenate(self._edges) if self._edges else np.empty((0, 4))

    def covering(self, points):
        """Index into fills of the area over each point, or -1."""
        found = np.full(len(points), -1)
        for index, edges in enumerate(self._edges):
            low = np.minimum(edges[:, :2], edges[:, 2:]).min(axis=0)
            high = np.maximum(edges[:, :2], edges[:, 2:]).max(axis=0)
            near = np.flatnonzero(((points >= low) & (points <= high)).all(axis=1) & (found < 0))
            if len(near):
                found[near[_inside(points[near], edges)]] = index
        return found


def _edges(points):
    p = np.asarray(points, dtype=float)
    return np.hstack([p, np.roll(p, -1, axis=0)])


def _inside(points, edges):
    """Even-odd test. KiCad joins holes to the outline with a doubled edge,
    which this test ignores because it is crossed twice."""
    order = np.argsort(points[:, 1], kind="stable")
    x, y = points[order, 0], points[order, 1]
    x0, y0, x1, y1 = edges[edges[:, 1] != edges[:, 3]].T
    first = np.searchsorted(y, np.minimum(y0, y1), side="left")
    last = np.searchsorted(y, np.maximum(y0, y1), side="left")
    crossings = np.zeros(len(points), dtype=np.int64)
    slope = (x1 - x0) / (y1 - y0)
    counts = last - first
    for start in _batches(counts, 2_000_000):
        n = counts[start]
        edge = np.repeat(np.arange(len(counts))[start], n)
        offset = np.arange(n.sum()) - np.repeat(np.cumsum(n) - n, n)
        point = first[edge] + offset
        hit = x[point] < x0[edge] + (y[point] - y0[edge]) * slope[edge]
        crossings += np.bincount(point[hit], minlength=len(points))
    result = np.empty(len(points), dtype=bool)
    result[order] = crossings % 2 == 1
    return result


def _batches(counts, limit):
    group = np.cumsum(counts) // limit
    starts = np.flatnonzero(np.diff(group, prepend=-1))
    return [slice(a, b) for a, b in zip(starts, [*starts[1:], len(counts)])]


def chords(tracks):
    """Tracks as straight pieces: rows of x0, y0, x1, y1, width."""
    rows = []
    for t in tracks:
        points = arc_points(t.start, t.mid, t.end) if t.mid else [t.start, t.end]
        rows += [(*a, *b, t.width) for a, b in zip(points, points[1:]) if a != b]
    return np.array(rows).reshape(-1, 5)


def crossings(chord, positions, edges, reach):
    """Where lines drawn square to a chord meet the edges.

    Returns an array of len(positions) by the number of nearby edges, holding
    the signed sideways distance or nan, and the indexes of those edges.
    """
    start, end = chord[:2], chord[2:4]
    low = np.minimum(start, end) - reach
    high = np.maximum(start, end) + reach
    near = np.flatnonzero(
        (np.maximum(edges[:, 0], edges[:, 2]) >= low[0]) & (np.minimum(edges[:, 0], edges[:, 2]) <= high[0])
        & (np.maximum(edges[:, 1], edges[:, 3]) >= low[1]) & (np.minimum(edges[:, 1], edges[:, 3]) <= high[1]))
    ux, uy = (end - start) / np.hypot(*(end - start))
    x, y = edges[near][:, [0, 2]] - start[0], edges[near][:, [1, 3]] - start[1]
    along, side = x * ux + y * uy, -x * uy + y * ux
    t = np.asarray(positions)[:, None]
    hit = (along[:, 0] <= t) != (along[:, 1] <= t)
    with np.errstate(divide="ignore", invalid="ignore"):
        where = side[:, 0] + (t - along[:, 0]) * (side[:, 1] - side[:, 0]) / (along[:, 1] - along[:, 0])
    return np.where(hit, where, np.nan), near
