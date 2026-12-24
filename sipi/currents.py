"""Copper that is too thin for its current, by the formula of IPC-2221."""

from dataclasses import dataclass, field
from typing import List, Tuple

OUTER, INNER = 0.048, 0.024  # the formula's factors; inner copper cools less well
MIL2 = 1550.0031  # square mils in a square millimetre


@dataclass
class HotSpot:
    kind: str
    shown: Tuple[float, float]
    at: Tuple[float, float]
    layer: str
    width: float
    amps: float
    allowed: float
    needed: float  # mm of width, or number of vias

    @property
    def text(self):
        where = f"({self.shown[0]:.2f}, {self.shown[1]:.2f})"
        load = f"carries {self.amps:.2f} A. The limit is {self.allowed:.2f} A"
        if self.layer:
            what = f"{self.layer}: the {self.width:.2f} mm wide {self.kind}"
            return f"{what} at {where} {load}, and {self.needed:.2f} mm would be wide enough"
        return f"The {self.width:g} mm {self.kind} at {where} {load}, so share it between {self.needed:.0f} or more"


@dataclass
class NetCurrent:
    """The busiest copper of a supply or ground, relative to what it can carry."""

    net: str
    amps: float  # all that the source gives
    worst: HotSpot
    over: List[HotSpot] = field(default_factory=list)  # the worst of each kind and layer
    current_status: str = "not checked"

    @property
    def status(self):
        return self.current_status


def allowed(section, outer, rise):
    """Amps that warm copper of this cross-section, in mm², by the rise in degrees."""
    return (OUTER if outer else INNER) * rise ** 0.44 * (section * MIL2) ** 0.725


def busiest(board, net, amps, flows, rise):
    outer = {board.copper_layers[0], board.copper_layers[-1]}
    worst = {}
    for f in flows:
        limit = allowed(f.section, f.layer in outer, rise)  # a via counts as inner copper, to be careful
        key = f.kind, f.layer
        if key not in worst or f.amps / limit > worst[key][0]:
            worst[key] = f.amps / limit, limit, f
    spots = []
    for share, limit, f in sorted(worst.values(), key=lambda w: -w[0]):
        needed = f.width * share ** (1 / 0.725) if f.layer else max(2, -(-share // 1))
        spots.append((share, HotSpot(f.kind, board.shown(f.at), f.at, f.layer, f.width, f.amps, limit, needed)))
    over = [spot for share, spot in spots if share > 1]
    return NetCurrent(net, amps, spots[0][1] if spots else None, over, "fail" if over else "pass" if spots else "not checked")
