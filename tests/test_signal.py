import pytest

from sipi.kicad import read_board
from sipi.model import Board, Fill, Pad, StackupLayer, Track, Via
from sipi.report import problems, text_report
from sipi.signal import Limits, check_signals, target_impedance


def rect(layer, net, x0, y0, x1, y1):
    return Fill(layer, net, [(x0, y0), (x1, y0), (x1, y1), (x0, y1)])


def board(*planes, length=(20, 20), layer="F.Cu", net_class="100ohm", gap=0.12, width=0.12, extra=()):
    """A straight pair along x, over the given copper areas."""
    pitch = width + gap
    names = ["F.Cu", "In1.Cu", "In2.Cu", "B.Cu"]
    stackup = []
    for i, name in enumerate(names):
        stackup.append(StackupLayer(name, "copper", 0.035))
        if i < 3:
            stackup.append(StackupLayer(f"dielectric {i + 1}", "dielectric", 0.1, "FR4", 4.2, 0.02))
    return Board(
        title="Test", copper_layers=names, stackup=stackup, nets=["D_P", "D_N"],
        tracks=[Track((0, 0), (length[0], 0), width, layer, "D_P"),
                Track((0, pitch), (length[1], pitch), width, layer, "D_N"), *extra],
        fills=list(planes), net_classes={"D_P": net_class, "D_N": net_class})


SOLID = rect("In1.Cu", "GND", -5, -5, 25, 5)


def check(b, **limits):
    (result,) = check_signals(b, Limits(**limits))
    return result


def test_good_pair_passes():
    r = check(board(SOLID))
    assert r.status == "pass" and not r.breaks
    assert r.impedance == pytest.approx(100, rel=0.1)
    assert r.within == 1


def test_wide_tracks_fail_impedance():
    r = check(board(SOLID, width=0.3))
    assert r.impedance_status == "fail" and r.impedance < 75
    assert problems([r], Limits())[0][0] == "D"


def test_tracks_far_apart_have_twice_the_single_impedance():
    apart = check(board(SOLID, gap=1.5, net_class="100ohm"))
    b = board(SOLID, extra=[Track((0, 3), (20, 3), 0.12, "F.Cu", "CLK")])
    b.nets.append("CLK")
    b.net_classes["CLK"] = "50ohm"
    single = {r.name: r for r in check_signals(b)}["CLK"]
    assert apart.impedance == pytest.approx(2 * single.impedance)


def test_copper_beside_the_pair_lowers_impedance():
    beside = [rect("F.Cu", "GND", -5, -5, 25, -0.16), rect("F.Cu", "GND", -5, 0.4, 25, 5)]
    assert check(board(SOLID, *beside)).impedance < check(board(SOLID)).impedance - 1


def test_impedance_uses_the_next_plane_down_when_one_is_missing():
    deeper = rect("In2.Cu", "GND", -5, -5, 25, 5)
    r = check(board(deeper))
    assert r.impedance > check(board(SOLID)).impedance + 5
    assert r.plane_status == "fail"  # the next layer has no copper there


def test_length_mismatch_in_picoseconds():
    r = check(board(SOLID, length=(20, 19)))
    assert r.mismatch == pytest.approx(1)
    assert 5 < r.skew < 7  # about 6 ps per mm on an outer layer
    assert r.skew_status == "fail"
    assert check(board(SOLID, length=(20, 19)), skew=10).skew_status == "pass"


def test_mismatch_on_a_branched_net_is_left_open():
    b = board(SOLID, length=(20, 19))
    b.pads = [Pad("U1", str(i), (i, 0), (0.1, 0.1), ("F.Cu",), "D_P") for i in range(3)]
    r = check(b)
    assert r.skew_status == "not checked" and "more than two pads" in r.skew_note
    assert r.status == "part checked"


def test_slot_in_the_plane_is_found_where_it_is():
    r = check(board(rect("In1.Cu", "GND", -5, -5, 9, 5), rect("In1.Cu", "GND", 11, -5, 25, 5)))
    (b,) = r.breaks
    assert b.at == pytest.approx((10, 0.12), abs=0.1)
    assert b.length == pytest.approx(2, abs=0.1)
    assert b.nets == ["GND"]
    assert "no plane next to the track for 2.0" in b.text


def test_narrow_slot_in_one_net_is_allowed_but_a_split_is_not():
    left = rect("In1.Cu", "GND", -5, -5, 9.9, 5)
    assert not check(board(left, rect("In1.Cu", "GND", 10.1, -5, 25, 5))).breaks
    (b,) = check(board(left, rect("In1.Cu", "+3V3", 10.1, -5, 25, 5))).breaks
    assert b.nets == ["+3V3", "GND"] and "crosses a split" in b.text


def test_opening_around_the_signals_own_via_is_ignored():
    planes = rect("In1.Cu", "GND", -5, -5, 19.5, 5)
    b = board(planes)
    assert len(check(b).breaks) == 0 or check(b).breaks[0].length == pytest.approx(0.5, abs=0.05)
    b.vias = [Via((20, 0), 0.4, 0.2, ("F.Cu", "B.Cu"), "D_P"), Via((20, 0.24), 0.4, 0.2, ("F.Cu", "B.Cu"), "D_N")]
    assert not check(b).breaks


def test_power_plane_as_reference_is_noted():
    r = check(board(rect("In1.Cu", "+3V3", -5, -5, 25, 5)))
    assert r.plane_status == "pass"
    assert r.power_reference["+3V3"] == pytest.approx(20)


def test_inner_layer_uses_planes_on_both_sides():
    below = rect("In2.Cu", "GND", -5, -5, 25, 5)
    above = rect("F.Cu", "GND", -5, -5, 25, 5)
    one, both = check(board(below, layer="In1.Cu")), check(board(below, above, layer="In1.Cu"))
    assert both.impedance < one.impedance
    assert both.plane_status == "pass"


def test_hole_joined_to_the_outline_counts_as_open():
    # KiCad stores a hole as a detour of the outline along a doubled edge.
    ring = Fill("In1.Cu", "GND", [(-5, -5), (25, -5), (25, 5), (-5, 5), (-5, 0.0),
                                  (8, 0.0), (8, 1), (12, 1), (12, -1), (8, -1), (8, 0.0), (-5, 0.0)])
    (b,) = check(board(ring)).breaks
    assert b.length == pytest.approx(4, abs=0.1)


def test_missing_stackup_is_explained():
    b = board(SOLID)
    b.stackup = []
    r = check(b)
    assert r.impedance is None and "stackup" in r.impedance_note
    assert r.plane_status == "pass"
    assert "no stackup" in text_report(b, [r], Limits())


@pytest.mark.parametrize("name, ohms", [("100Ohm-diff-HDMI", 100), ("90 ohm", 90), ("50Ω", 50), ("Default", None)])
def test_target_from_net_class(name, ohms):
    assert target_impedance(name) == ohms


def test_single_net_with_its_own_class():
    b = board(SOLID, extra=[Track((0, 3), (20, 3), 0.18, "F.Cu", "CLK"), Track((0, 4), (20, 4), 0.1, "F.Cu", "EN")])
    b.nets += ["CLK", "EN"]
    b.net_classes.update(CLK="50ohm", EN="100ohm")  # EN only shares the pairs' class
    results = {r.name: r for r in check_signals(b)}
    assert set(results) == {"D", "CLK"}
    assert results["CLK"].impedance == pytest.approx(50, rel=0.1)


def neighbour(space, net="CLK", **more):
    return board(SOLID, extra=[Track((0, -space - 0.12), (20, -space - 0.12), 0.12, "F.Cu", net)], **more)


def test_crosstalk_grows_as_a_neighbour_comes_closer():
    alone, far, near = check(board(SOLID)), check(neighbour(0.8)), check(neighbour(0.1))
    assert alone.crosstalk == 0 and alone.crosstalk_status == "pass"
    assert 0 < far.crosstalk < 1 < near.crosstalk
    assert near.crosstalk_from[0] == ("CLK", pytest.approx(20))
    assert near.crosstalk > check(neighbour(0.1), data_rate=1).crosstalk


def test_crosstalk_over_the_limit_is_reported():
    r = check(neighbour(0.1), crosstalk=1)
    assert r.crosstalk_status == "fail"
    assert any("CLK (20.0 mm alongside)" in text for _, text in problems([r], Limits(crosstalk=1)))


def test_supplies_and_copper_in_between_cause_no_crosstalk():
    b = neighbour(0.3, "+3V3")
    b.nets.append("+3V3")
    assert check(b).crosstalk == 0
    guard = rect("F.Cu", "GND", -5, -0.26, 25, -0.16)
    b = neighbour(0.3)
    b.fills.append(guard)
    assert check(b).crosstalk == 0


def test_a_track_that_only_crosses_is_no_neighbour():
    assert check(board(SOLID, extra=[Track((10, -1), (10, -0.3), 0.12, "F.Cu", "CLK")])).crosstalk == 0
