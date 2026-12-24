import pytest

from sipi.altium import read_size_rules
from sipi.fieldsolver import CrossSection, solve
from sipi.fixes import factory_range, resize
from sipi.report import problems, text_report
from sipi.signal import Limits, check_signals
from tests.test_signal import SOLID, board, check, neighbour

PAIR = CrossSection(width=0.2, thickness=0.035, below=((0.1, 4.2),), gap=0.12, second_width=0.2)


@pytest.mark.parametrize("change", ["width", "gap"])
def test_resizing_reaches_the_impedance(change):
    size, reached = resize(PAIR, 90 if change == "width" else 80, change)
    assert reached == pytest.approx(90 if change == "width" else 80, rel=0.02)


def test_no_size_is_suggested_when_none_works():
    assert resize(PAIR, 300, "width") is None


def test_the_suggested_width_passes_when_it_is_used():
    r = check(board(SOLID, width=0.2))
    assert r.impedance_status == "fail"
    width = next(f.new_width for f in r.fixes if f.new_width)
    assert check(board(SOLID, width=width)).impedance == pytest.approx(100, rel=0.03)
    (_, text), = [p for p in problems([r], Limits()) if "impedance" in p[1]]
    assert f"{width:g} mm wide tracks instead of 0.2 mm" in text and "on F.Cu" in text


def test_the_suggested_space_passes_when_it_is_used():
    limits = {"crosstalk": 2}
    r = check(neighbour(0.1), **limits)
    assert r.crosstalk_status == "fail" and r.clear_space > 0.1
    assert check(neighbour(r.clear_space), **limits).crosstalk_status == "pass"
    assert f"Keeping {r.clear_space:g} mm clear" in problems([r], Limits(**limits))[0][1]


def test_wider_tracks_and_thinner_insulation_lower_the_factory_range():
    middle = solve(PAIR).impedance
    low, high = factory_range(PAIR, 20, 10)
    assert low < middle < high
    assert factory_range(PAIR, 0, 0) == pytest.approx((middle, middle))
    only_height = factory_range(PAIR, 0, 10)
    assert low < only_height[0] and high > only_height[1]


def test_a_pass_that_the_factory_can_undo_is_noted():
    b = board(SOLID)
    r = check(b)
    assert r.impedance_status == "pass"
    assert "Ask the factory for controlled impedance" in text_report(b, [r], Limits())
    exact = check(b, width_variation=0, height_variation=0)
    assert "Ask the factory" not in text_report(b, [exact], Limits())


def test_the_shorter_track_is_named():
    r = check(board(SOLID, length=(20, 19)))
    assert "Lengthen D_N to match" in problems([r], Limits())[0][1]


def test_altium_size_rules_mark_what_they_do_not_allow():
    b = board(SOLID, width=0.2)
    b.pairs = [("D", "D_P", "D_N")]
    rule = {"RULEKIND": "DiffPairsRouting", "ENABLED": "TRUE", "PRIORITY": "1", "SCOPE1EXPRESSION": "InDifferentialPair('D')",
            "TOPLAYER_MINWIDTH": "0.15mm", "TOPLAYER_MAXWIDTH": "0.25mm", "MINLIMIT": "0.1mm", "MAXLIMIT": "1mm"}
    read_size_rules(b, [rule], [])
    assert b.size_limits["D_P", "F.Cu"]["width"] == (0.15, 0.25)
    (r,) = check_signals(b)
    assert not next(f for f in r.fixes if f.new_width).allowed
    assert "outside the board's own rules" in problems([r], Limits())[0][1]


def test_a_pair_far_apart_is_told_to_come_closer():
    r = check(board(SOLID, gap=0.9, width=0.1, net_class="80ohm"))
    fix, = r.fixes
    assert fix.new_gap == 0.15 and fix.new_width
    assert check(board(SOLID, gap=0.15, width=fix.new_width)).impedance == pytest.approx(80, rel=0.03)
