import math

import numpy as np
import pytest

from sipi.currents import allowed
from sipi.dcsolver import Network
from sipi.decoupling import EPS0, KEPT, REGULATOR, _Supply
from sipi.model import Via
from sipi.power import PowerSetup, check_power
from sipi.review import find_problems, review
from sipi.report import html_report
from sipi.signal import Limits
from tests import test_dcsolver as dc
from tests import test_power as power


@pytest.mark.parametrize("amps, rise, width", [(1, 10, 0.30), (2, 20, 0.51), (5, 10, 2.77), (10, 20, 4.72)])
def test_limit_agrees_with_published_track_widths(amps, rise, width):
    assert allowed(width * 0.035, True, rise) == pytest.approx(amps, rel=0.02)


def flows(b, amps=1.0):
    network = Network(b)
    network.add_net("V")
    first, last = (network.pad_node[id(p)] for p in (b.pads[0], b.pads[-1]))
    found = {}
    for f in network.flows(network.solve({first: 0.0}, {last: amps})):
        found.setdefault(f.kind, []).append(f)
    return found


def test_current_in_a_track():
    ends = [dc.pad("A", 0), dc.pad("B", 10)]
    (one,) = flows(dc.board(tracks=[dc.track(0, 0, 10, 0)], pads=ends))["track"]
    assert one.amps == pytest.approx(1, rel=1e-6) and one.section == pytest.approx(0.2 * dc.T)


def test_current_in_vias_side_by_side():
    b = dc.board(tracks=[dc.track(0, 0, 5, 0), dc.track(5, 0, 10, 0, layer="B.Cu"),
                         dc.track(5, 0, 5, 1), dc.track(5, 0, 5, 1, layer="B.Cu")],
                 vias=[Via((5, 0), 0.4, 0.2, ("F.Cu", "B.Cu"), "V"), Via((5, 1), 0.4, 0.2, ("F.Cu", "B.Cu"), "V")],
                 pads=[dc.pad("A", 0), dc.pad("B", 10, layers=("B.Cu",))])
    near, far = (f.amps for f in flows(b)["via"])
    assert near + far == pytest.approx(1, rel=1e-6) and near > far > 0


def test_current_in_a_narrow_part_of_an_area():
    # Two wide areas joined by a neck 0.5 mm wide and 4 mm long.
    fills = [dc.Fill("F.Cu", "V", [(0, 0), (8, 0), (8, 3.75), (12, 3.75), (12, 0), (20, 0), (20, 8), (12, 8),
                                   (12, 4.25), (8, 4.25), (8, 8), (0, 8)])]
    b = dc.board(fills=fills, pads=[dc.pad("A", 1, 4, (1, 6)), dc.pad("B", 19, 4, (1, 6))])
    neck = max(flows(b)["copper area"], key=lambda f: f.amps / f.width)
    assert 7.9 < neck.at[0] < 12.1 and neck.at[1] == pytest.approx(4, abs=0.06)
    assert neck.width == pytest.approx(0.5, abs=0.06) and neck.amps == pytest.approx(1, rel=0.1)


def test_too_much_current_is_reported_with_a_width_that_is_enough():
    b = power.board()
    heavy = power.setup(loads=[{"part": "U2", "net": "CORE", "amps": 3.0}])
    results = check_power(b, heavy)
    core = next(c for c in results.currents if c.net == "+1V2")
    assert core.status == "fail" and core.worst.width == 0.5 and core.worst.amps == pytest.approx(3, rel=1e-3)
    assert allowed(core.worst.needed * 0.035, True, 20) == pytest.approx(3, rel=0.01)
    problem = next(p for p in find_problems([], Limits(), results) if p.where == "+1V2")
    assert "would be wide enough" in problem.texts[0]
    accepted = [{"where": "+1V2", "check": "Copper current", "size": problem.size, "reason": "pulse"}]
    _, after, found = review([], Limits(), results, accepted)
    assert next(c for c in after.currents if c.net == "+1V2").status == "accepted"
    assert "Current in the copper" in html_report(b, "b", [], Limits(), after, found)


def impedance(b, setup, net, at, hertz):
    return float(abs(1 / _Supply(b, setup).admittance(net, [at], np.array([2 * math.pi * hertz])))[0])


def test_one_capacitor_alone():
    b = power.board()
    alone = PowerSetup()
    low = impedance(b, alone, "CORE", (28, 0), 1e4)
    assert low == pytest.approx(1 / (2 * math.pi * 1e4 * 4.7e-6 * KEPT), rel=0.01)
    henries = (0.6 + 0.8 * 0.235) * 1e-9  # 0603, with the way down through 0.235 mm
    assert impedance(b, alone, "CORE", (28, 0), 1e8) == pytest.approx(2 * math.pi * 1e8 * henries, rel=0.01)


def test_the_regulator_holds_the_supply_at_low_frequency():
    b, setup = power.board(), power.setup()
    assert impedance(b, setup, "+1V2", (10.5, 0), 1e3) == pytest.approx(REGULATOR[0], rel=0.05)
    # Behind the bead its resistance is added.
    assert impedance(b, setup, "CORE", (20.5, 0), 1e3) == pytest.approx(REGULATOR[0] + 0.3, rel=0.05)


def test_planes_on_top_of_each_other_are_a_capacitor():
    b = power.board()
    b.fills = [dc.Fill("F.Cu", "+3V3", [(0, 0), (20, 0), (20, 10), (0, 10)]),
               dc.Fill("B.Cu", "GND", [(10, 0), (40, 0), (40, 10), (10, 10)])]
    farads, apart = _Supply(b, PowerSetup()).planes("+3V3")
    assert farads == pytest.approx(EPS0 * 4.2 * 100 / 0.2, rel=0.03) and apart == 0.2


def test_each_chip_gets_a_chart():
    b = power.board()
    results = check_power(b, power.setup())
    page = html_report(b, "b", [], Limits(), results)
    assert page.count("<figure>") == 1 and "U2 on CORE" in page and results[0].curve[0][0] == pytest.approx(1e4)
