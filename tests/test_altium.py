import os
from pathlib import Path

import pytest

from sipi.altium import _length, _origin, fields, find_kicad_cli, layer_stack, open_board, restore_stackup
from sipi.analysis import find_pairs
from sipi.cli import main
from sipi.kicad import BoardError
from sipi.model import Board, Part, StackupLayer, Track
from sipi.signal import check_signals

TITAN = Path(__file__).parents[1] / "examples" / "titan" / "003-00004.PcbDoc"

V9 = ("|V9_STACK_LAYER0_NAME=Top Paste|V9_STACK_LAYER1_NAME=Top Solder|V9_STACK_LAYER1_DIELTYPE=3"
      "|V9_STACK_LAYER1_DIELCONST=3.500|V9_STACK_LAYER1_DIELHEIGHT=0.8mil"
      "|V9_STACK_LAYER2_NAME=Top|V9_STACK_LAYER2_COPTHICK=1.4mil"
      "|V9_STACK_LAYER3_NAME=Core|V9_STACK_LAYER3_DIELTYPE=1|V9_STACK_LAYER3_DIELCONST=4.200"
      "|V9_STACK_LAYER3_DIELHEIGHT=10mil|V9_STACK_LAYER3_DIELMATERIAL="
      "|V9_STACK_LAYER4_NAME=Bottom|V9_STACK_LAYER4_COPTHICK=1.4mil\0")
OLD = ("|LAYER1NAME=Top|LAYER1COPTHICK=1.4mil|LAYER1DIELCONST=4.8|LAYER1DIELHEIGHT=12.6mil|LAYER1NEXT=39"
       "|LAYER39NAME=Plane|LAYER39COPTHICK=1.4mil|LAYER39DIELCONST=0|LAYER39DIELHEIGHT=5mil|LAYER39NEXT=32"
       "|LAYER32NAME=Bottom|LAYER32COPTHICK=1.4mil|LAYER32DIELCONST=9|LAYER32DIELHEIGHT=9mil|LAYER32NEXT=0")


def test_lengths_are_millimetres():
    assert _length("10mil") == pytest.approx(0.254)
    assert _length("1.5mm") == 1.5
    assert _length(None) is None and _length("wide") is None


def test_layer_stack():
    assert [s[0] for s in layer_stack(fields(V9))] == ["mask", "copper", "dielectric", "copper"]
    assert layer_stack(fields(V9))[2][1:] == (pytest.approx(0.254), 4.2)


def test_older_layer_stack_follows_the_chain():
    stack = layer_stack(fields(OLD))
    assert [s[0] for s in stack] == ["copper", "dielectric", "copper", "dielectric", "copper"]
    assert stack[1][2] == 4.8 and stack[3][2] is None  # zero is not a dielectric constant


def converted():
    return Board("", ["F.Cu", "B.Cu"], [StackupLayer("F.Mask", "mask", 0.01), StackupLayer("F.Cu", "copper", 0.035),
                                         StackupLayer("dielectric 1", "dielectric", 0.254),
                                         StackupLayer("B.Cu", "copper", 0.035)])


def test_missing_dielectric_constant_is_restored():
    board = converted()
    restore_stackup(board, fields(V9))
    assert board.stackup[2].epsilon_r == 4.2
    assert board.stackup[0].epsilon_r == 3.5 and board.stackup[0].thickness == pytest.approx(0.02032)


def test_a_different_stack_is_left_alone():
    board = converted()
    restore_stackup(board, fields(OLD))
    assert board.stackup == converted().stackup


def test_positions_use_altium_coordinates():
    board = Board("", ["F.Cu"], parts=[Part(f"R{i}", "", "", (100 + i, 50.0 - i)) for i in range(4)])
    components = [{"SOURCEDESIGNATOR": f"R{i}", "X": f"{20 + i}mm", "Y": f"{30 + i}mm"} for i in range(4)]
    board.origin = _origin(board, {"ORIGINX": "5mm", "ORIGINY": "10mm"}, components)
    assert board.shown((100.0, 50.0)) == pytest.approx((15, 20))


def test_declared_pairs_need_no_special_names():
    board = Board("", ["F.Cu"], nets=["TOP", "TOP_BAR"], pairs=[("LINK", "TOP", "TOP_BAR")],
                  tracks=[Track((0, 0), (1, 0), 0.1, "F.Cu", "TOP"), Track((0, 1), (1, 1), 0.1, "F.Cu", "TOP_BAR")])
    assert [p.name for p in find_pairs(board)] == ["LINK"]
    (result,) = check_signals(board, targets=[("LI*", 90.0)])
    assert result.target == 90


def test_unreadable_files_are_explained(tmp_path, capsys):
    text = tmp_path / "board.PcbDoc"
    text.write_text("not a board")
    assert main([str(text)]) == 2
    assert "not a binary Altium board" in capsys.readouterr().err
    assert main([str(tmp_path / "none.PcbDoc")]) == 2


def kicad():
    command = os.environ.get("KICAD_CLI")
    try:
        return command or find_kicad_cli()
    except BoardError:
        return None


def test_real_board():
    """Counts taken from the Altium file itself. Needs KiCad 10."""
    if not kicad():
        pytest.skip("KiCad is not installed")
    try:
        board = open_board(TITAN, kicad())
    except BoardError as error:
        if "or newer" in str(error):
            pytest.skip(str(error))
        raise
    lengths = {}
    for t in board.tracks:
        lengths[t.net] = lengths.get(t.net, 0) + t.length
    assert len(board.tracks) == 6050 and len(board.parts) == 215 and len(board.pairs) == 31
    assert lengths["PER0_P"] == pytest.approx(51.517, abs=0.001)
    assert all(s.epsilon_r for s in board.stackup if s.kind == "dielectric")
    assert board.program == "Altium"
