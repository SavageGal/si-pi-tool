"""Work out what the nets on a board are for, from names and copper."""

import re
from collections import defaultdict
from dataclasses import dataclass
from typing import List, Optional

_GROUND = re.compile(r"(?:^|[/_\-])[ADP]?(?:GND|VSS)[AD]?(?:$|[_\-\d])", re.I)
_VOLTAGE = re.compile(r"(?<![A-Z0-9])[+-]?(\d+)V(\d*)(?![A-Z0-9])|(?<![\dV])(\d+\.\d+)V", re.I)
_SUPPLY = re.compile(r"(?:^|[/_\-+])(?:[ADP]?V(?:CC|DD|EE|IN|OUT|BUS|BAT|SYS)|VBAT|PWR|POWER)", re.I)
_REFERENCE = re.compile(r"(?:^|[/_])VREF", re.I)
_SWITCH_NODE = re.compile(r"_(?:SW|LX)\d*$", re.I)
_PAIR_ENDS = (("_P", "_N"), ("+", "-"), ("DP", "DM"), ("P", "N"))


@dataclass
class NetCopper:
    net: str
    length: float
    vias: int
    layers: List[str]
    widths: List[float]


@dataclass
class Pair:
    name: str
    positive: NetCopper
    negative: NetCopper
    net_class: str

    @property
    def mismatch(self):
        return abs(self.positive.length - self.negative.length)


@dataclass
class Rail:
    net: str
    voltage: Optional[float]
    pads: int
    capacitors: List[str]
    area_by_layer: dict
    min_width: Optional[float]


def is_ground(net):
    return bool(_GROUND.search(net))


def quiet_nets(board):
    """Supplies, grounds and reference voltages, which carry no fast signal."""
    return ({n for n in board.nets if is_ground(n) or _REFERENCE.search(n) or _SUPPLY.search(n)
             or _VOLTAGE.fullmatch(n.rsplit("/", 1)[-1])}
            | {r.net for r in find_rails(board)})


def net_copper(board):
    """Routed copper per net. Length is all track on the net, branches included."""
    tracks, vias = defaultdict(list), defaultdict(int)
    for track in board.tracks:
        tracks[track.net].append(track)
    for via in board.vias:
        vias[via.net] += 1
    return {
        net: NetCopper(
            net=net,
            length=sum(t.length for t in tracks[net]),
            vias=vias[net],
            layers=[c for c in board.copper_layers if any(t.layer == c for t in tracks[net])],
            widths=sorted({t.width for t in tracks[net]}),
        )
        for net in board.nets
    }


def find_pairs(board):
    """The pairs the board declares, then any others with paired names."""
    copper = net_copper(board)
    pairs, taken = [], set()
    for name, positive, negative in board.pairs:
        if positive in copper and negative in copper and not {positive, negative} & taken:
            taken |= {positive, negative}
            pairs.append(Pair(name, copper[positive], copper[negative], board.net_classes.get(positive, "")))
    for positive_end, negative_end in _PAIR_ENDS:
        for net in board.nets:
            # KiCad names unlabelled nets "Net-(U1-TX_P)".
            tail = ")" if net.endswith(")") else ""
            body = net[:len(net) - len(tail)]
            if net in taken or not body.endswith(positive_end):
                continue
            stem = body[:-len(positive_end)]
            other = stem + negative_end + tail
            if other not in copper or other in taken:
                continue
            taken |= {net, other}
            pairs.append(Pair(
                name=(stem + tail).rstrip("_"),
                positive=copper[net],
                negative=copper[other],
                net_class=board.net_classes.get(net, ""),
            ))
    return sorted(pairs, key=lambda p: p.name)


def find_rails(board):
    """Supply nets: a supply-like name backed by a capacitor to ground or a copper area.

    The copper evidence keeps out signals such as "SCL_3V3", which are named
    after a voltage without supplying it.
    """
    by_part, by_net = defaultdict(list), defaultdict(list)
    for pad in board.pads:
        by_part[pad.footprint].append(pad)
        by_net[pad.net].append(pad)
    capacitors = defaultdict(list)
    for part, pads in by_part.items():
        nets = {p.net for p in pads}
        if re.match(r"C\d", part) and len(nets) == 2:
            for net in nets:
                if any(is_ground(other) for other in nets - {net}):
                    capacitors[net].append(part)
    areas = defaultdict(lambda: defaultdict(float))
    for fill in board.fills:
        areas[fill.net][fill.layer] += fill.area
    copper = net_copper(board)

    rails = []
    for net in board.nets:
        voltage = _VOLTAGE.search(net)
        if is_ground(net) or not (voltage or _SUPPLY.search(net)):
            continue
        if not capacitors[net] and (not areas[net] or _SWITCH_NODE.search(net)):
            continue  # a regulator's switching node has copper but no capacitor to ground
        rails.append(Rail(
            net=net,
            voltage=_volts(voltage),
            pads=len(by_net[net]),
            capacitors=sorted(capacitors[net], key=lambda c: int(re.sub(r"\D", "", c))),
            area_by_layer={c: areas[net][c] for c in board.copper_layers if c in areas[net]},
            min_width=min(copper[net].widths, default=None),
        ))
    return rails


def ground_area(board):
    """Filled ground copper on each layer, in square millimetres."""
    return {
        layer: sum(f.area for f in board.fills if f.layer == layer and is_ground(f.net))
        for layer in board.copper_layers
    }


def _volts(match):
    if match is None:
        return None
    if match[3]:
        return float(match[3])
    volts = float(f"{match[1]}.{match[2] or 0}")
    return -volts if match[0].startswith("-") else volts
