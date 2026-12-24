"""Vias in fast signals: the way back for the return current, and unused length."""

import math
from dataclasses import dataclass
from typing import Tuple

import numpy as np

from .geometry import chords

NEAR, AWAY = 0.5, 2.0  # mm from the via, where the planes under its tracks are looked up
TOUCH = 0.05  # mm between a track's end and the via's middle


@dataclass
class ViaProblem:
    kind: str  # "return" or "stub"
    at: Tuple[float, float]
    shown: Tuple[float, float]
    detail: str

    @property
    def text(self):
        return f"The via at ({self.shown[0]:.2f}, {self.shown[1]:.2f}) {self.detail}"


def check_vias(checker, nets):
    """(layer changes, longest unused length in mm or None, problems) for the nets' vias."""
    board, limits, layers = checker.board, checker.limits, checker.board.copper_layers
    changes, longest, problems = 0, None, []
    for net in nets:
        tracks = {c: chords(checker.tracks[net, c]) for c in layers if checker.tracks[net, c]}
        for via in checker.vias[net]:
            used = [c for c in layers if c in tracks and _touches(tracks[c], via)]
            if len(used) < 2:
                continue  # it only reaches a plane, a pad or a test point
            changes += 1
            if not checker.stack.problem:
                span = sorted(layers.index(c) for c in via.layers) if via.layers else [0, len(layers) - 1]
                first, last = layers.index(used[0]), layers.index(used[-1])
                unused = max(checker.stack.distance(layers[span[0]], layers[first]) if first > span[0] else 0.0,
                             checker.stack.distance(layers[last], layers[span[-1]]) if last < span[-1] else 0.0)
                longest = max(longest or 0.0, unused)
                if unused > limits.stub:
                    problems.append(ViaProblem("stub", via.at, board.shown(via.at),
                                               f"continues {unused:.2f} mm past the last layer it uses. The limit at "
                                               f"{limits.data_rate:g} Gb/s is {limits.stub:.2f} mm"))
            detail = _return(checker, via, used, tracks)
            if detail:
                problems.append(ViaProblem("return", via.at, board.shown(via.at), detail))
    return changes, longest, problems


def _touches(pieces, via):
    ends = np.concatenate([pieces[:, :2], pieces[:, 2:4]])
    return bool((np.hypot(*(ends - via.at).T) <= TOUCH).any())


def _return(checker, via, used, tracks):
    """What stops the return current from following the signal through the via, or nothing."""
    before, after = (_planes(checker, c, tracks[c], via) for c in (used[0], used[-1]))
    if not before or not after or before & after:
        return None  # a missing plane is reported on its own; a shared one needs no way across
    limit = checker.limits.return_via
    for net in {n for _, n in before} & {n for _, n in after}:
        layers = {c for c, n in before | after if n == net}
        nearest = min((math.dist(via.at, at) for at, reach in checker.joints[net] if len(layers & reach) > 1),
                      default=math.inf)
        if nearest <= limit:
            return None
        where = "none was found" if math.isinf(nearest) else f"the nearest is {nearest:.1f} mm away"
        return f"needs a {net} via within {limit:g} mm for the return current, but {where}"
    one, other = (sorted({n for _, n in side}) for side in (before, after))
    nearest = min((math.dist(via.at, at) for a in one for b in other for at in checker.capacitors.get(frozenset((a, b)), ())),
                  default=math.inf)
    if nearest <= limit:
        return None
    where = "none was found" if math.isinf(nearest) else f"the nearest is {nearest:.1f} mm away"
    return (f"moves the return current from {' or '.join(one)} to {' or '.join(other)}. That needs a capacitor "
            f"between them within {limit:g} mm, but {where}")


def _planes(checker, layer, pieces, via):
    """(layer, net) of the copper right above and below the net's track close to the via."""
    points = []
    for x0, y0, x1, y1, _ in pieces:
        steps = np.linspace(0, 1, max(2, math.ceil(math.dist((x0, y0), (x1, y1)) / 0.1) + 1))[:, None]
        points.append(np.array([x0, y0]) + steps * np.array([x1 - x0, y1 - y0]))
    points = np.concatenate(points)
    distance = np.hypot(*(points - via.at).T)
    points = points[(distance >= NEAR) & (distance <= AWAY)]
    if not len(points):
        return set()
    layers = checker.board.copper_layers
    here = layers.index(layer)
    found = set()
    for other in layers[max(here - 1, 0):here + 2]:
        if other == layer:
            continue
        area = checker.areas[other]
        index = area.covering(points)
        nets = [area.fills[i].net for i in index[index >= 0]]
        if len(nets) > len(points) / 2:
            net = max(set(nets), key=nets.count)
            if net:
                found.add((other, net))
    return found
