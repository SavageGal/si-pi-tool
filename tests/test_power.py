import json

import pytest

from sipi.cli import main
from sipi.dcsolver import COPPER
from sipi.model import Board, Pad, Part, StackupLayer, Track
from sipi.power import PowerFileError, PowerSetup, check_power, quantity, read_setup, template
from sipi.report import text_report
from sipi.signal import Limits
from tests.test_board import BOARD

T = 0.035
SQUARE = COPPER / T  # ohms per square at 20 C


def board():
    """J1 feeds U1 (a regulator), which feeds U2 through bead FB1. GND is a wide track on the back.

    x = 0      10     20     30
        J1 --- U1 --- FB1 --- U2, with C1 beside U2
    """
    def pad(part, number, x, net, function="", y=0.0):
        layer = "B.Cu" if net == "GND" else "F.Cu"
        return Pad(part, number, (x, y), (0.2, 0.2), (layer,), net, function=function)

    def track(x0, x1, net, layer="F.Cu", width=0.5, y=0.0):
        return Track((x0, y), (x1, y), width, layer, net)

    return Board(
        title="Power", copper_layers=["F.Cu", "B.Cu"],
        stackup=[StackupLayer("F.Cu", "copper", T), StackupLayer("dielectric 1", "dielectric", 0.2, "", 4.2),
                 StackupLayer("B.Cu", "copper", T)],
        nets=["GND", "+3V3", "+1V2", "CORE"],
        parts=[Part(r, v, p, (0, 0)) for r, v, p in (
            ("J1", "Conn", "Header"), ("U1", "LDO", "SOT-23-5"), ("FB1", "FB_1kZ", "FB_0805"),
            ("U2", "Chip", "BGA"), ("C1", "C_4u7_0603", "C_0603_1608Metric"), ("C2", "10uF", "C_0805"))],
        pads=[pad("J1", "1", 0, "+3V3"), pad("J1", "2", 0, "GND"),
              pad("U1", "1", 9.5, "+3V3", "VIN"), pad("U1", "2", 10, "GND", "GND"), pad("U1", "5", 10.5, "+1V2", "VOUT"),
              pad("FB1", "1", 19.5, "+1V2"), pad("FB1", "2", 20.5, "CORE"),
              pad("U2", "1", 30, "CORE", "VDD"), pad("U2", "2", 30, "GND", "VSS"),
              pad("C1", "1", 28, "CORE"), pad("C1", "2", 28, "GND"),
              pad("C2", "1", 5, "+3V3"), pad("C2", "2", 5, "GND"),
              pad("C3", "1", 12, "+1V2"), pad("C3", "2", 12, "GND")],
        tracks=[track(0, 9.5, "+3V3"), track(10.5, 19.5, "+1V2"), track(20.5, 30, "CORE"),
                track(0, 30, "GND", "B.Cu", 5.0)])


def setup(**changes):
    data = dict(
        sources=[{"part": "J1", "net": "+3V3", "volts": 3.3}],
        regulators=[{"part": "U1", "input": "+3V3", "output": "+1V2", "volts": 1.2}],
        series=[{"part": "FB1", "ohms": 0.3}],
        loads=[{"part": "U2", "net": "CORE", "amps": 0.1, "min_volts": 1.1}], copper_celsius=20)
    return PowerSetup(**{**data, **changes})


def test_drop_through_copper_bead_and_ground():
    (r,) = check_power(board(), setup())
    assert r.supply == 1.2
    assert r.series_drop == pytest.approx(0.03)
    assert r.copper_drop == pytest.approx(0.1 * (9 + 9.5) / 0.5 * SQUARE, rel=0.03)
    # The regulator holds 1.2 V against its own ground pin at x = 10, so only 20 mm of ground counts.
    assert r.ground_rise == pytest.approx(0.1 * 20 / 5 * SQUARE, rel=0.03)
    assert r.volts == pytest.approx(1.2 - r.series_drop - r.copper_drop - r.ground_rise)
    assert r.drop_status == "pass"


def test_regulator_current_reaches_its_supply():
    sensor = {"part": "U1", "net": "+3V3", "amps": 0.0}
    r = check_power(board(), setup(loads=[*setup().loads, sensor]))[1]
    assert r.copper_drop == pytest.approx(0.1 * 9.5 / 0.5 * SQUARE, rel=0.03)


def test_switching_regulator_draws_less_from_a_higher_voltage():
    reg = [{**setup().regulators[0], "efficiency": 0.8}]
    sensor = {"part": "U1", "net": "+3V3", "amps": 0.0}
    r = check_power(board(), setup(regulators=reg, loads=[*setup().loads, sensor]))[1]
    assert r.copper_drop == pytest.approx(0.1 * 1.2 / (3.3 * 0.8) * 9.5 / 0.5 * SQUARE, rel=0.03)


def test_too_low_a_voltage_fails():
    loads = [{"part": "U2", "net": "CORE", "amps": 0.1, "min_volts": 1.18}]
    assert check_power(board(), setup(loads=loads))[0].drop_status == "fail"
    # Without a minimum, 3% of 1.2 V may be lost: 36 mV.
    loads = [{"part": "U2", "net": "CORE", "amps": 0.2}]
    assert check_power(board(), setup(loads=loads))[0].drop_status == "fail"


def test_unknown_current_is_reported_not_guessed():
    (r,) = check_power(board(), setup(loads=[{"part": "U2", "net": "CORE", "amps": None}]))
    assert r.drop_status == "not checked" and "not given" in r.drop_note
    assert "current is not given" in text_report(board(), [], Limits(), [r])


def test_broken_track_fails():
    b = board()
    b.tracks = [t for t in b.tracks if t.net != "CORE"]
    (r,) = check_power(b, setup())
    assert r.drop_status == "fail" and "no copper" in r.drop_note


def test_net_without_a_supply_is_explained():
    (r,) = check_power(board(), setup(regulators=[]))
    assert r.drop_status == "not checked" and "no source" in r.drop_note


def test_capacitor_near_the_pin():
    (r,) = check_power(board(), setup())
    assert r.capacitors == ["C1"] and r.farthest_pin == pytest.approx(2)
    # 0.6 nH for an 0603, 0.8 nH per mm of via depth, 0.6 nH per mm of track.
    henries = (0.6 + 0.8 * 0.235 + 0.6 * 2) * 1e-9
    top = 2 * 3.14159265 * 20e6
    assert r.impedance == pytest.approx(top * henries, rel=0.03)
    assert r.target == pytest.approx(0.05 * 1.2 / 0.05)
    assert r.capacitor_status == "pass"


def test_missing_and_distant_capacitors_fail():
    b = board()
    b.pads = [p for p in b.pads if p.footprint != "C1"]
    assert check_power(b, setup())[0].capacitor_status == "fail"
    b = board()
    for p in b.pads:
        if p.footprint == "C1":
            p.at = (22, 0)
    assert check_power(b, setup())[0].capacitor_status == "fail"


def test_heavy_current_needs_lower_impedance():
    loads = [{"part": "U2", "net": "CORE", "amps": 2.0, "min_volts": 0.1}]
    r = check_power(board(), setup(loads=loads))[0]
    assert r.impedance > r.target and r.capacitor_status == "fail"


@pytest.mark.parametrize("text, value", [
    ("C_4u7_0603", 4.7e-6), ("C_100n_0402", 1e-7), ("0.1uF", 1e-7), ("10uF", 1e-5), ("4.7µF", 4.7e-6),
    ("100nF/16V", 1e-7), ("470p", 4.7e-10), ("R_0R_0603", 0), ("0R", 0), ("R_2k_0402", 2000), ("4R7", 4.7),
    ("FB_1kZ", None), ("DNP", None), ("0402", None)])
def test_quantity(text, value):
    assert quantity(text) == (value if value is None else pytest.approx(value))


def test_template_finds_the_power_tree():
    data = json.loads(template(board()))
    assert data["sources"] == [{"part": "J1", "net": "+3V3", "volts": 3.3}]
    assert data["regulators"] == [{"part": "U1", "input": "+3V3", "output": "+1V2", "volts": 1.2}]
    assert data["series"] == [{"part": "FB1", "ohms": None}]
    (load,) = data["loads"]
    assert (load["part"], load["net"], load["amps"], load["note"]) == ("U2", "CORE", None, "VDD")


@pytest.mark.parametrize("data, words", [
    ({"loads": [{"part": "U9", "net": "CORE"}]}, "U9 has no pad on CORE"),
    ({"sources": [{"part": "J1", "net": "+3V3", "volts": None}]}, "needs volts"),
    ({"series": [{"part": "FB1", "ohms": None}]}, "needs ohms"),
    ({"load": []}, "unknown entry load")])
def test_mistakes_in_the_file_are_explained(tmp_path, data, words):
    file = tmp_path / "b.power.json"
    file.write_text(json.dumps(data))
    with pytest.raises(PowerFileError, match=words):
        read_setup(file, board())


def test_command_line_never_replaces_a_power_file(tmp_path, capsys):
    pcb, power = tmp_path / "b.kicad_pcb", tmp_path / "b.power.json"
    pcb.write_text(BOARD, encoding="utf-8")
    assert main([str(pcb), "--power-template", str(power)]) == 0
    before = power.read_text(encoding="utf-8")
    assert main([str(pcb), "--power-template", str(power)]) == 2
    assert power.read_text(encoding="utf-8") == before
    main([str(pcb)])
    assert "Power was not checked" in capsys.readouterr().out


def test_template_treats_solder_jumpers_as_links():
    b = Board("", ["F.Cu"], nets=["3V3", "VDD_CORE", "GND"], pads=[
        Pad(part, number, (0, 0), (1, 1), ("F.Cu",), net) for part, number, net in [
            ("C1", "1", "3V3"), ("C1", "2", "GND"), ("C2", "1", "VDD_CORE"), ("C2", "2", "GND"),
            ("SJ1", "1", "3V3"), ("SJ1", "2", "VDD_CORE"), ("U1", "1", "VDD_CORE")]])
    data = json.loads(template(b))
    assert [s["part"] for s in data["series"]] == ["SJ1"]
    assert [l["part"] for l in data["loads"]] == ["U1"]
