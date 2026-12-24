"""Board data that every reader produces and every check uses.

Lengths are in millimetres. The y axis points down, as in KiCad.
"""

import math
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

Point = Tuple[float, float]


@dataclass
class StackupLayer:
    name: str
    kind: str  # "copper", "dielectric" or "mask"
    thickness: Optional[float] = None
    material: str = ""
    epsilon_r: Optional[float] = None
    loss_tangent: Optional[float] = None


@dataclass
class Track:
    start: Point
    end: Point
    width: float
    layer: str
    net: str
    mid: Optional[Point] = None  # set for arcs only

    @property
    def length(self):
        if self.mid is None:
            return math.dist(self.start, self.end)
        circle = arc_circle(self.start, self.mid, self.end)
        if circle is None:
            return math.dist(self.start, self.end)
        _, radius, sweep = circle
        return radius * abs(sweep)


@dataclass
class Via:
    at: Point
    size: float
    drill: float
    layers: Tuple[str, ...]
    net: str


@dataclass
class Pad:
    footprint: str
    number: str
    at: Point
    size: Tuple[float, float]
    layers: Tuple[str, ...]
    net: str
    angle: float = 0.0  # degrees, anticlockwise
    drill: float = 0.0  # 0 for surface pads
    function: str = ""  # pin name from the schematic, such as "VOUT"


@dataclass
class Part:
    reference: str
    value: str
    package: str
    at: Point


@dataclass
class Fill:
    """One filled copper polygon."""

    layer: str
    net: str
    points: List[Point]

    @property
    def area(self):
        total = 0.0
        x0, y0 = self.points[-1]
        for x1, y1 in self.points:
            total += x0 * y1 - x1 * y0
            x0, y0 = x1, y1
        return abs(total) / 2


@dataclass
class Board:
    title: str
    copper_layers: List[str]
    stackup: List[StackupLayer] = field(default_factory=list)
    nets: List[str] = field(default_factory=list)
    tracks: List[Track] = field(default_factory=list)
    vias: List[Via] = field(default_factory=list)
    pads: List[Pad] = field(default_factory=list)
    parts: List[Part] = field(default_factory=list)
    fills: List[Fill] = field(default_factory=list)
    unfilled_zones: int = 0
    outline: List[List[Point]] = field(default_factory=list)
    net_classes: Dict[str, str] = field(default_factory=dict)
    pairs: List[Tuple[str, str, str]] = field(default_factory=list)  # declared: name, positive net, negative net
    length_limits: Dict[str, float] = field(default_factory=dict)  # net: mm its pair may differ by, from the board's rules
    size_limits: Dict[Tuple[str, str], Dict[str, Tuple[float, float]]] = field(default_factory=dict)  # by net and layer: allowed "width" and "gap" in mm
    warnings: List[str] = field(default_factory=list)  # what a reader could not bring across
    factory: str = ""  # whose layers are used, if not the board's own
    program: str = "KiCad"  # whose coordinates the reports use
    origin: Optional[Point] = None  # set when that program's y axis points up from here

    def shown(self, point):
        """The point's coordinates in the program the board came from."""
        if self.origin is None:
            return point
        return point[0] - self.origin[0], self.origin[1] - point[1]

    @property
    def bounds(self):
        points = [p for line in self.outline for p in line]
        if not points:
            points = [p for t in self.tracks for p in (t.start, t.end)]
            points += [p.at for p in self.pads]
        if not points:
            return None
        xs = [p[0] for p in points]
        ys = [p[1] for p in points]
        return min(xs), min(ys), max(xs), max(ys)


def arc_circle(start, mid, end):
    """Centre, radius and signed sweep of the arc, or None if it is straight."""
    (ax, ay), (bx, by), (cx, cy) = start, mid, end
    d = 2 * (ax * (by - cy) + bx * (cy - ay) + cx * (ay - by))
    if abs(d) < 1e-12:
        return None
    a2, b2, c2 = ax * ax + ay * ay, bx * bx + by * by, cx * cx + cy * cy
    ux = (a2 * (by - cy) + b2 * (cy - ay) + c2 * (ay - by)) / d
    uy = (a2 * (cx - bx) + b2 * (ax - cx) + c2 * (bx - ax)) / d
    first = math.atan2(ay - uy, ax - ux)
    to_mid = (math.atan2(by - uy, bx - ux) - first) % (2 * math.pi)
    sweep = (math.atan2(cy - uy, cx - ux) - first) % (2 * math.pi)
    if to_mid > sweep:
        sweep -= 2 * math.pi
    return (ux, uy), math.hypot(ax - ux, ay - uy), sweep


def arc_points(start, mid, end, step=math.radians(10)):
    """Points along the arc, for drawing."""
    circle = arc_circle(start, mid, end)
    if circle is None:
        return [start, end]
    (ux, uy), radius, sweep = circle
    first = math.atan2(start[1] - uy, start[0] - ux)
    count = max(2, math.ceil(abs(sweep) / step))
    inner = [
        (ux + radius * math.cos(first + sweep * i / count),
         uy + radius * math.sin(first + sweep * i / count))
        for i in range(1, count)
    ]
    return [start, *inner, end]
