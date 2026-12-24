import pytest

from sipi.model import Board, Pad, StackupLayer, Track, Via
from sipi.report import problems, text_report
from sipi.signal import Limits, check_signals
from tests.test_signal import rect


def crossing(*planes, vias=(), pads=(), to="B.Cu", thick=0.1):
    """A signal that changes layer at (10, 0), over the given copper areas."""
    names = ["F.Cu", "In1.Cu", "In2.Cu", "B.Cu"]
    stackup = []
    for i, name in enumerate(names):
        stackup.append(StackupLayer(name, "copper", 0.035))
        if i < 3:
            stackup.append(StackupLayer(f"dielectric {i + 1}", "dielectric", thick, "FR4", 4.2, 0.02))
    return Board(title="Test", copper_layers=names, stackup=stackup, nets=["CLK", "GND", "+3V3"],
                 tracks=[Track((0, 0), (10, 0), 0.15, "F.Cu", "CLK"), Track((10, 0), (20, 0), 0.15, to, "CLK")],
                 vias=[Via((10, 0), 0.4, 0.2, ("F.Cu", "B.Cu"), "CLK"), *vias], pads=list(pads),
                 fills=list(planes), net_classes={"CLK": "50ohm"})


def plane(layer, net):
    return rect(layer, net, -5, -5, 25, 5)


def check(b, **limits):
    (result,) = check_signals(b, Limits(**limits))
    return result


def ground_via(x):
    return Via((x, 0), 0.4, 0.2, ("F.Cu", "B.Cu"), "GND")


TWO_GROUNDS = plane("In1.Cu", "GND"), plane("In2.Cu", "GND")


def test_a_ground_via_nearby_is_enough():
    r = check(crossing(*TWO_GROUNDS, vias=[ground_via(11)]))
    assert r.layer_changes == 1 and r.via_status == "pass"


def test_a_ground_via_too_far_away_is_reported():
    b = crossing(*TWO_GROUNDS, vias=[ground_via(18)])
    r = check(b)
    assert r.via_status == "fail" and r.status == "fail"
    (_, text), = [p for p in problems([r], Limits()) if "via" in p[1]]
    assert "GND via within 5 mm" in text and "8.0 mm away" in text
    assert "GND via within" in text_report(b, [r], Limits())
    assert check(b, return_via=9).via_status == "pass"


def test_no_ground_via_at_all_is_reported():
    assert "none was found" in check(crossing(*TWO_GROUNDS)).via_problems[0].text


def test_a_plane_shared_by_both_layers_needs_no_via():
    r = check(crossing(plane("In1.Cu", "GND"), to="In2.Cu"))
    assert r.layer_changes == 1 and r.via_status == "pass"


def test_planes_of_different_nets_need_a_capacitor():
    planes = plane("In1.Cu", "GND"), plane("In2.Cu", "+3V3")
    r = check(crossing(*planes, vias=[ground_via(11)]))
    assert "needs a capacitor" in r.via_problems[0].text

    def pads(x):
        return [Pad("C1", "1", (x, 1), (0.5, 0.5), ("F.Cu",), "GND"), Pad("C1", "2", (x + 1, 1), (0.5, 0.5), ("F.Cu",), "+3V3")]

    assert check(crossing(*planes, pads=pads(11))).via_status == "pass"
    assert check(crossing(*planes, pads=pads(17))).via_status == "fail"


def test_unused_via_length_depends_on_the_data_rate():
    b = crossing(plane("In1.Cu", "GND"), to="In2.Cu", thick=0.5)
    r = check(b)
    assert r.stub == pytest.approx(0.5, abs=0.04)
    assert r.via_status == "pass"  # 1.52 mm is allowed at 5 Gb/s
    r = check(b, data_rate=25)
    assert [v.kind for v in r.via_problems] == ["stub"] and "0.30 mm" in r.via_problems[0].text


def test_a_blind_via_has_no_unused_length():
    b = crossing(plane("In1.Cu", "GND"), to="In2.Cu", thick=0.5)
    b.vias[0] = Via((10, 0), 0.4, 0.2, ("F.Cu", "In2.Cu"), "CLK")
    assert check(b, data_rate=25).stub == 0


def test_a_via_at_the_end_of_a_track_is_no_layer_change():
    b = crossing(*TWO_GROUNDS)
    b.tracks.pop()
    assert check(b).layer_changes == 0
