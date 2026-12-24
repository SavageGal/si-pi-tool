import pytest

from sipi.interfaces import interface_of
from sipi.report import problems, text_report
from sipi.signal import Limits, check_signals

from .test_signal import SOLID, board


@pytest.mark.parametrize("name, expected", [
    ("USB_D", "USB"), ("Net-(J1-USB_D)", "USB"), ("USBC1_DP", "USB"), ("PER0", "PCI Express"), ("PCIE_TX3", "PCI Express"),
    ("/CSI/CSI2_D1", "MIPI"), ("/Channel 1/HDMI1_CLK", "HDMI"), ("EDP_TX0", "DisplayPort"), ("ETH0_TX", "Ethernet"),
    ("/USB hub/ETH_TX", "Ethernet"),  # the sheet's name does not decide
])
def test_known_names(name, expected):
    assert interface_of(name).name == expected


@pytest.mark.parametrize("name", ["USB4_TX", "DDR3_CK0", "A_DQ0-0", "REFCLK", "PERST", "METHOD", "DP", "CLK"])
def test_names_that_do_not_tell(name):
    assert interface_of(name) is None


def named(name, net_class="", **options):
    b = board(SOLID, net_class=net_class, **options)
    b.nets = [f"{name}_P", f"{name}_N"]
    for t, net in zip(b.tracks, b.nets):
        t.net = net
    b.net_classes = {n: net_class for n in b.nets}
    return b


def one(b, limits=Limits(), targets=()):
    (result,) = check_signals(b, limits, targets)
    return result


def test_typical_target_is_marked_as_assumed():
    b = named("USB_D", width=0.3)
    r = one(b)
    assert (r.target, r.interface, r.impedance_status) == (90, "USB", "fail")
    assert "typical for USB" in problems([r], Limits())[0][1]
    text = text_report(b, [r], Limits())
    assert "90*" in text and "is assumed, which is typical for USB" in text


def test_given_targets_and_net_classes_win():
    assert one(named("USB_D", "95ohm")).target == 95 and not one(named("USB_D", "95ohm")).interface
    given = one(named("USB_D"), targets=[("USB*", 80.0)])
    assert given.target == 80 and not given.interface
    assert one(named("USB_D"), Limits(typical_targets=False)).target is None


def test_a_range_passes_from_end_to_end():
    r = one(named("PCIE_TX0"))
    assert r.target_text == "85 to 100"
    assert r.impedance > 95 and r.impedance_status == "pass"  # outside 85 ohm plus 10%, inside 100
    assert one(named("PCIE_TX0", width=0.3)).impedance_status == "fail"


def test_board_length_rule_replaces_the_general_limit():
    b = named("USB_D", length=(20, 19.5))
    assert one(b).skew_status == "fail"  # about 3 ps
    b.length_limits = {"USB_D_P": 0.6, "USB_D_N": 0.6}
    assert one(b).skew_status == "pass"
    assert one(b, Limits(board_rules=False)).skew_status == "fail"
    b.length_limits["USB_D_N"] = 0.4  # the stricter side decides
    r = one(b)
    assert r.skew_status == "fail"
    assert "0.4 mm, from the board's own rules" in dict((t[:9], t) for _, t in problems([r], Limits()))["The two s"]


def test_length_rule_works_without_a_stackup():
    b = named("USB_D", length=(20, 19))
    b.stackup, b.length_limits = [], {"USB_D_P": 0.5}
    r = one(b)
    assert r.skew is None and r.skew_status == "fail"
    assert "ps" not in problems([r], Limits())[0][1]
