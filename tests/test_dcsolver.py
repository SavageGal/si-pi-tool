"""Compare the direct current solver with resistances worked out by hand."""

import math

import pytest

from sipi.dcsolver import COPPER, Network
from sipi.model import Board, Fill, Pad, StackupLayer, Track, Via

T = 0.035


def board(**items):
    stackup = [StackupLayer("F.Cu", "copper", T), StackupLayer("dielectric 1", "dielectric", 1.0, "", 4.2),
               StackupLayer("B.Cu", "copper", T)]
    return Board(title="", copper_layers=["F.Cu", "B.Cu"], stackup=stackup, nets=["V"], **items)


def pad(name, x, y=0.0, size=(0.2, 0.2), layers=("F.Cu",), angle=0.0):
    return Pad(name, "1", (x, y), size, layers, "V", angle)


def resistance(b):
    """Between the first and the last pad, at one amp."""
    network = Network(b)
    network.add_net("V")
    first, last = (network.pad_node[id(p)] for p in (b.pads[0], b.pads[-1]))
    return -network.solve({first: 0.0}, {last: 1.0})[last]


def track(x0, y0, x1, y1, width=0.2, layer="F.Cu"):
    return Track((x0, y0), (x1, y1), width, layer, "V")


def rect(x0, y0, x1, y1, layer="F.Cu"):
    return Fill(layer, "V", [(x0, y0), (x1, y0), (x1, y1), (x0, y1)])


def test_track():
    # The pads cover the ends of the centre line out to 0.1 mm.
    b = board(tracks=[track(0, 0, 10, 0)], pads=[pad("A", 0), pad("B", 10)])
    assert resistance(b) == pytest.approx(COPPER * 10 / (0.2 * T), rel=0.025)


def test_track_joining_the_middle_of_another():
    b = board(tracks=[track(0, 0, 10, 0), track(4, 0.05, 4, 5)], pads=[pad("A", 0), pad("B", 4, 5)])
    assert resistance(b) == pytest.approx(COPPER * 9 / (0.2 * T), rel=0.03)


def test_two_tracks_in_parallel():
    b = board(tracks=[track(0, 0, 10, 0), track(0, 0, 5, 0), track(5, 0, 10, 0)], pads=[pad("A", 0), pad("B", 10)])
    assert resistance(b) < COPPER * 10 / (0.2 * T) * 0.55


def test_copper_strip():
    # Pads as wide as the strip make the current flow straight.
    b = board(fills=[rect(0, 0, 20, 4)], pads=[pad("A", 0.5, 2, (1, 4)), pad("B", 19.5, 2, (1, 4))])
    assert resistance(b) == pytest.approx(COPPER * 18 / (4 * T), rel=0.015)


def test_rotated_pad_covers_the_same_copper():
    plain = board(fills=[rect(0, 0, 20, 4)], pads=[pad("A", 0.5, 2, (1, 4)), pad("B", 19.5, 2, (1, 4))])
    turned = board(fills=[rect(0, 0, 20, 4)],
                   pads=[pad("A", 0.5, 2, (4, 1), angle=90), pad("B", 19.5, 2, (4, 1), angle=90)])
    assert resistance(turned) == pytest.approx(resistance(plain), rel=1e-6)


def test_round_contacts_on_a_wide_sheet():
    # Two discs of radius a, centres d apart, on a large sheet:
    # R = acosh(d / 2a) / (pi t / rho).
    a, d = 0.5, 8.0
    vias = [Via((36, 40), 2 * a, 0.3, ("F.Cu", "B.Cu"), "V"), Via((44, 40), 2 * a, 0.3, ("F.Cu", "B.Cu"), "V")]
    pads = [pad("A", 36, 40, (0.1, 0.1)), pad("B", 44, 40, (0.1, 0.1))]
    b = board(fills=[rect(0, 0, 80, 80)], vias=vias, pads=pads)
    assert resistance(b) == pytest.approx(COPPER / (math.pi * T) * math.acosh(d / (2 * a)), rel=0.05)


def test_via():
    b = board(tracks=[track(0, 0, 5, 0), track(5, 0, 10, 0, layer="B.Cu")],
              vias=[Via((5, 0), 0.4, 0.2, ("F.Cu", "B.Cu"), "V")],
              pads=[pad("A", 0), pad("B", 10, layers=("B.Cu",))])
    barrel = COPPER * (1 + T) / (math.pi * 0.22 * 0.02)
    straight = resistance(board(tracks=[track(0, 0, 10, 0)], pads=[pad("A", 0), pad("B", 10)]))
    assert resistance(b) == pytest.approx(straight + barrel, rel=1e-6)


def test_unconnected_pad_has_no_voltage():
    b = board(tracks=[track(0, 0, 5, 0)], pads=[pad("A", 0), pad("B", 10)])
    assert math.isnan(resistance(b))


def test_track_into_a_copper_area():
    b = board(tracks=[track(0, 2, 6, 2)], fills=[rect(5, 0, 25, 4)],
              pads=[pad("A", 0, 2), pad("B", 24.5, 2, (1, 4))])
    r = resistance(b)
    assert COPPER / T * (5 / 0.2 + 18 / 4) * 0.97 < r < COPPER / T * (5.2 / 0.2 + 19 / 4 + 1.5)


def test_warm_copper_resists_more():
    b = board(tracks=[track(0, 0, 10, 0)], pads=[pad("A", 0), pad("B", 10)])
    hot = Network(b, celsius=70)
    hot.add_net("V")
    nodes = [hot.pad_node[id(p)] for p in b.pads]
    assert -hot.solve({nodes[0]: 0.0}, {nodes[1]: 1.0})[nodes[1]] == pytest.approx(resistance(b) * 1.1965, rel=1e-6)
