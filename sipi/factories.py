"""Layers that board factories publish, to check a board as a factory would build it."""

from dataclasses import dataclass, field, replace
from typing import List, Optional, Tuple

from .model import StackupLayer

READ_ON = "2026-12-24"  # when the pages below were read


class FactoryError(ValueError):
    """The factory's layers cannot be used for this board."""


@dataclass
class Factory:
    name: str
    layers: List[Tuple[str, float, Optional[float]]]  # material, or "" for copper; mm; dielectric constant
    source: str = ""
    mask: Optional[Tuple[float, Optional[float]]] = None  # mm over copper, dielectric constant
    note: str = ""

    @property
    def copper_count(self):
        return sum(not material for material, _, _ in self.layers)


def _mirrored(outer, inner, *sheets):
    """Layers from the top to the middle sheet and back; every sheet is (material, mm, constant)."""
    top = [("", outer, None)]
    for sheet in sheets[:-1]:
        top += [sheet, ("", inner, None)]
    return top + [sheets[-1]] + top[::-1]


_JLC = "https://jlcpcb.com/impedance"
_PCBWAY = "https://www.pcbway.com/multi-layer-laminated-structure.html"
_OSH = "https://docs.oshpark.com/services/"
_JLC_MASK = (0.0152, 3.8)
_JLC_NOTE = "JLCPCB builds to these layers only if they are chosen in the order."
_PCBWAY_NOTE = ("PCBWay lists the insulation for inner layers that are about 70% copper. It is thinner with less copper, "
                "so ask PCBWay to confirm the layers.")
_MIL = 0.0254


def _jlc(name, *sheets):
    return Factory(name, _mirrored(0.035, 0.0152, *sheets), _JLC, _JLC_MASK, _JLC_NOTE)


FACTORIES = [
    _jlc("JLCPCB 4 layers, JLC04161H-7628", ("7628", 0.2104, 4.4), ("Core", 1.065, 4.6)),
    _jlc("JLCPCB 4 layers, JLC04161H-3313", ("3313", 0.0994, 4.1), ("Core", 1.265, 4.6)),
    _jlc("JLCPCB 4 layers, JLC04161H-2116", ("2116", 0.1164, 4.16), ("Core", 1.265, 4.6)),
    _jlc("JLCPCB 4 layers, JLC04161H-1080", ("1080", 0.0764, 3.91), ("Core", 1.265, 4.6)),
    _jlc("JLCPCB 6 layers, JLC06161H-3313", ("3313", 0.0994, 4.1), ("Core", 0.55, 4.6), ("2116", 0.1088, 4.16)),
    _jlc("JLCPCB 6 layers, JLC06161H-7628", ("7628", 0.2104, 4.4), ("Core", 0.4, 4.6), ("7628", 0.2028, 4.4)),
    _jlc("JLCPCB 6 layers, JLC06161H-1080", ("1080", 0.0764, 3.91), ("Core", 0.55, 4.6), ("7628", 0.2028, 4.4)),
    Factory("PCBWay 4 layers, 1.6 mm", _mirrored(0.035, 0.035, ("7628", 0.1855, 4.74), ("Core", 1.03, 4.6)),
            _PCBWAY, note=_PCBWAY_NOTE),
    Factory("PCBWay 6 layers, 1.6 mm",
            _mirrored(0.035, 0.035, ("2116", 0.1195, 4.45), ("Core", 0.43, 4.6), ("7628", 0.175, 4.74)),
            _PCBWAY, note=_PCBWAY_NOTE),
    Factory("OSH Park 4 layers", _mirrored(1.7 * _MIL, 0.68 * _MIL, ("FR408HR 2113", 7.87 * _MIL, 3.61),
                                           ("FR408HR core", 39 * _MIL, 3.61)),
            _OSH + "four-layer/", (0.6 * _MIL, None)),
    Factory("OSH Park 6 layers", _mirrored(1.7 * _MIL, 0.68 * _MIL, ("FR408HR 106", 4.36 * _MIL, 3.23),
                                           ("FR408HR 2113 core", 4 * _MIL, 3.66), ("FR408HR core", 36.44 * _MIL, 3.66)),
            _OSH + "six-layer/", (0.6 * _MIL, None),
            "OSH Park gives no dielectric constant for the middle core, so that of its other cores is used."),
]


def find_factory(name):
    """The one factory profile whose name has all the words given."""
    words = name.lower().replace(",", " ").split()
    found = [f for f in FACTORIES if all(w in f.name.lower() for w in words)]
    if len(found) != 1:
        raise FactoryError(f"{name!r} fits {'no' if not found else 'more than one'} factory profile. The names are: "
                           + "; ".join(f.name for f in found or FACTORIES))
    return found[0]


def own_layers(board):
    """The board's layers as a starting point for typed values, even if it does not list them all."""
    inside = [s for s in board.stackup if s.kind != "mask"]
    if [s.name for s in inside if s.kind == "copper"] == board.copper_layers:
        return [("" if s.kind == "copper" else s.material or "Insulation", s.thickness, s.epsilon_r) for s in inside]
    layers = [("", None, None)]
    for _ in board.copper_layers[1:]:
        layers += [("Insulation", None, None), ("", None, None)]
    return layers


def apply_factory(board, factory):
    """The board with the factory's layers in place of its own."""
    if factory.copper_count != len(board.copper_layers):
        raise FactoryError(f"{factory.name} has {factory.copper_count} copper layers, but this board has {len(board.copper_layers)}")
    for material, thickness, constant in factory.layers:
        if not thickness or not thickness > 0 or (material and not (constant and constant >= 1)):
            raise FactoryError(f"{factory.name}: every layer needs a thickness, and insulation a dielectric constant of 1 or more")
    names, stackup, sheets = iter(board.copper_layers), [], 0
    for material, thickness, constant in factory.layers:
        if material:
            sheets += 1
            stackup.append(StackupLayer(f"dielectric {sheets}", "dielectric", thickness, material, constant))
        else:
            stackup.append(StackupLayer(next(names), "copper", thickness))
    masks = [s for s in board.stackup if s.kind == "mask"]
    if factory.mask:
        ends = board.copper_layers[0], board.copper_layers[-1]
        masks = [StackupLayer(f"{end[0]}.Mask", "mask", factory.mask[0], "", factory.mask[1]) for end in ends]
    stackup = [m for m in masks if m.name[0] == board.copper_layers[0][0]] + stackup + [
        m for m in masks if m.name[0] != board.copper_layers[0][0]]
    return replace(board, stackup=stackup, factory=factory.name)


@dataclass
class FactoryChange:
    """What the factory's layers do to the impedance of each signal."""

    factory: Factory
    rows: List[List[str]] = field(default_factory=list)


def compare_layers(factory, own, built):
    """Impedance with the board's own layers against the factory's, for signals with either."""
    def ohms(r):
        return "-" if r.impedance is None else f"{r.impedance:.0f}"
    before = {r.name: r for r in own}
    return FactoryChange(factory, [
        [r.name, r.target_text, ohms(before[r.name]), before[r.name].impedance_status, ohms(r), r.impedance_status]
        for r in built if r.impedance is not None or before[r.name].impedance is not None])
