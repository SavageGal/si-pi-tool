import json
import math
import subprocess
import sys
from pathlib import Path

import pytest

from sipi.analysis import find_pairs, find_rails, ground_area, is_ground
from sipi.kicad import BoardError, read_board
from sipi.report import html_report, text_report
from sipi.signal import Limits, check_signals
from sipi.sexpr import ParseError, parse

BOARD = """(kicad_pcb (version 20221018)
  (title_block (title "A <b> board"))
  (layers (0 "F.Cu" signal) (31 "B.Cu" signal) (1 "In1.Cu" signal) (44 "Edge.Cuts" user))
  (setup (stackup
    (layer "F.Cu" (type "copper") (thickness 0.035))
    (layer "dielectric 1" (type "core") (thickness 0.1) (epsilon_r 4.2) addsublayer (thickness 0.2) (epsilon_r 3.9))
    (layer "In1.Cu" (type "copper") (thickness 0.018))))
  (net 0 "") (net 1 "GND") (net 2 "+3V3") (net 3 "TX_P") (net 4 "TX_N") (net 5 "SCL_3V3")
  (gr_rect (start 0 0) (end 20 10) (layer "Edge.Cuts"))
  (footprint "C" (layer "F.Cu") (at 5 5 90) (fp_text reference "C1" (at 0 0))
    (pad "1" smd rect (at 1 0 90) (size 0.5 0.6) (layers "F.Cu" "F.Mask") (net 2 "+3V3"))
    (pad "2" smd rect (at -1 0 90) (size 0.5 0.6) (layers "F.Cu" "F.Mask") (net 1 "GND"))
    (pad "" np_thru_hole circle (at 0 0) (size 1 1) (layers "F.Mask")))
  (segment (start 0 0) (end 3 4) (width 0.1) (layer "F.Cu") (net 3))
  (segment (start 0 0) (end 3 0) (width 0.1) (layer "F.Cu") (net 4))
  (arc (start 1 0) (mid 0 1) (end -1 0) (width 0.1) (layer "B.Cu") (net 4))
  (via (at 1 1) (size 0.4) (drill 0.2) (layers "F.Cu" "B.Cu") (net 4))
  (segment (start 0 0) (end 1 0) (width 0.2) (layer "F.Cu") (net 5))
  (zone (net 1) (net_name "GND") (layer "In1.Cu")
    (filled_polygon (layer "In1.Cu") (pts (xy 0 0) (xy 10 0) (xy 10 10) (xy 0 10))))
  (zone (net 1) (net_name "GND") (layer "B.Cu") (polygon (pts (xy 0 0) (xy 1 0) (xy 1 1))))
  (zone (net 0) (net_name "") (layer "F.Cu") (keepout (tracks allowed)) (polygon (pts (xy 0 0)))))
"""


@pytest.fixture
def path(tmp_path):
    file = tmp_path / "b.kicad_pcb"
    file.write_text(BOARD, encoding="utf-8")
    return file


def text(board):
    return text_report(board, check_signals(board), Limits())


def test_layers_run_top_to_bottom(path):
    assert read_board(path).copper_layers == ["F.Cu", "In1.Cu", "B.Cu"]


def test_dielectric_sublayers_are_kept_apart(path):
    stackup = read_board(path).stackup
    assert [(s.thickness, s.epsilon_r) for s in stackup if s.kind == "dielectric"] == [(0.1, 4.2), (0.2, 3.9)]


def test_pair_lengths_include_arcs(path):
    (pair,) = find_pairs(read_board(path))
    assert pair.name == "TX"
    assert pair.positive.length == pytest.approx(5)
    assert pair.negative.length == pytest.approx(3 + math.pi)
    assert (pair.positive.vias, pair.negative.vias) == (0, 1)
    assert pair.negative.layers == ["F.Cu", "B.Cu"]


def test_rotated_footprint_pad_positions(path):
    # KiCad turns footprints anticlockwise, with y pointing down.
    pads = {p.number: p.at for p in read_board(path).pads}
    assert pads["1"] == pytest.approx((5, 4))
    assert pads["2"] == pytest.approx((5, 6))


def test_rail_needs_copper_evidence(path):
    # SCL_3V3 is named after a voltage but supplies nothing.
    (rail,) = find_rails(read_board(path))
    assert (rail.net, rail.voltage, rail.capacitors) == ("+3V3", 3.3, ["C1"])


def test_switch_node_is_not_a_rail(path):
    path.write_text(BOARD.replace("SCL_3V3", "12V_SW").replace(
        '(net 1) (net_name "GND") (layer "In1.Cu")', '(net 5) (net_name "12V_SW") (layer "In1.Cu")'))
    assert [r.net for r in find_rails(read_board(path))] == ["+3V3"]


def test_ground_area_and_unfilled_zones(path):
    board = read_board(path)
    assert ground_area(board) == {"F.Cu": 0, "In1.Cu": 100, "B.Cu": 0}
    assert board.unfilled_zones == 1
    assert "not filled" in text(board)


def test_kicad_10_names_nets_directly(path, tmp_path):
    board = BOARD.replace('(net 0 "") (net 1 "GND") (net 2 "+3V3") (net 3 "TX_P") (net 4 "TX_N") (net 5 "SCL_3V3")', "")
    for number, name in enumerate(["", "GND", "+3V3", "TX_P", "TX_N", "SCL_3V3"]):
        board = board.replace(f'(net {number} "{name}")', f'(net "{name}")').replace(f"(net {number})", f'(net "{name}")')
    newer = tmp_path / "newer.kicad_pcb"
    newer.write_text(board, encoding="utf-8")
    assert text(read_board(newer)) == text(read_board(path))


def test_net_classes_use_project_wildcards(path):
    path.with_suffix(".kicad_pro").write_text(json.dumps({"net_settings": {
        "netclass_patterns": [{"netclass": "Fast", "pattern": "TX_?"}], "netclass_assignments": None}}))
    assert read_board(path).net_classes == {"TX_P": "Fast", "TX_N": "Fast"}


@pytest.mark.parametrize("net, expected", [
    ("GND", True), ("/IO/AGND", True), ("GND_2", True), ("VSSA", True), ("GNDSENSE", False), ("+3V3", False)])
def test_is_ground(net, expected):
    assert is_ground(net) is expected


def test_html_escapes_board_text(path):
    page = html_report(read_board(path), "b.kicad_pcb", [], Limits())
    assert "A &lt;b&gt; board" in page and "A <b>" not in page


@pytest.mark.parametrize("text", ["(a", "(a))", "a", ""])
def test_broken_files_are_rejected(text):
    with pytest.raises(ParseError):
        parse(text)


def test_quoted_text():
    assert parse(r'(a "x \"y\" (z)" b)') == ["a", 'x "y" (z)', "b"]


def test_other_files_give_a_clear_error(tmp_path):
    other = tmp_path / "x.kicad_pcb"
    other.write_text("(kicad_sch)")
    with pytest.raises(BoardError, match="not a KiCad board"):
        read_board(other)


def test_command_line(path, tmp_path):
    page = tmp_path / "out.html"
    root = Path(__file__).parents[1]
    done = subprocess.run([sys.executable, "-m", "sipi", str(path), "--html", str(page)],
                          cwd=root, capture_output=True, text=True, encoding="utf-8")
    assert done.returncode in (0, 1), done.stderr
    assert "DIFFERENTIAL PAIRS" in done.stdout and page.exists()
