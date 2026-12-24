import json
import shutil
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from sipi.app import Api, missing_values
from sipi.kicad import BoardError, read_board
from sipi.power import read_setup
from sipi.share import find_browser

SAMPLE = next((Path(__file__).parent.parent / "examples" / "hdmi-mipi-bridge").glob("*.kicad_pcb"))

LIMITS = {"tolerance": 10, "skew": 2, "plane_gap": 0.5, "crosstalk": 5, "data_rate": 5, "return_via": 5, "width_variation": 20, "height_variation": 10}


@pytest.fixture
def board(tmp_path):
    for ending in (".kicad_pcb", ".kicad_pro", ".power.json"):
        shutil.copy(SAMPLE.with_suffix(ending), tmp_path / f"board{ending}")
    return tmp_path / "board.kicad_pcb"


@pytest.fixture
def api(tmp_path):
    return Api(data=tmp_path / "data")


def test_saved_values_survive_opening_and_saving(api, board):
    file = board.with_suffix(".power.json")
    before = json.loads(file.read_text(encoding="utf-8"))
    opened = api.open_board(str(board))
    assert "error" not in opened
    api.save_power(opened["rows"], opened["extra"])
    assert json.loads(file.read_text(encoding="utf-8")) == before


def test_unticked_row_leaves_the_file_and_comes_back_unticked(api, board):
    opened = api.open_board(str(board))
    opened["rows"]["loads"][0]["used"] = False
    gone = opened["rows"]["loads"][0]
    api.save_power(opened["rows"], opened["extra"])
    setup = read_setup(board.with_suffix(".power.json"), read_board(board))
    assert (gone["part"], gone["net"]) not in {(r["part"], r["net"]) for r in setup.loads}
    again = api.open_board(str(board))["rows"]["loads"]
    assert [r["used"] for r in again if (r["part"], r["net"]) == (gone["part"], gone["net"])] == [False]


def test_board_without_a_power_file_says_what_is_missing(api, board):
    board.with_suffix(".power.json").unlink()
    opened = api.open_board(str(board))
    assert not opened["saved"]
    assert any("resistance of FB" in text for text in missing_values(opened["rows"]))
    done = api.check(opened["rows"], opened["extra"], LIMITS)
    assert "resistance" in done["note"] and "Signal checks" in done["report"]
    assert not board.with_suffix(".power.json").exists()  # checking must not write beside the board


def test_changed_current_changes_the_report(api, board):
    opened = api.open_board(str(board))
    opened["rows"]["loads"] = [next(r for r in opened["rows"]["loads"] if r["amps"])]
    first = api.check(opened["rows"], opened["extra"], LIMITS)
    assert first["note"] is None and "Voltage drop" in first["report"]
    opened["rows"]["loads"][0]["amps"] = 20.0
    second = api.check(opened["rows"], opened["extra"], LIMITS)
    assert "The worst pin gets" in second["report"] and "The worst pin gets" not in first["report"]


def test_broken_power_file_still_shows_the_signals(api, board):
    file = board.with_suffix(".power.json")
    file.write_text("{", encoding="utf-8")
    opened = api.open_board(str(board))
    assert "not readable" in opened["powerNote"]
    assert "Signal checks" in api.check(opened["rows"], opened["extra"], LIMITS)["report"]
    assert file.read_text(encoding="utf-8") == "{"


def test_unusable_files_are_explained(api, tmp_path):
    (tmp_path / "bad.kicad_pcb").write_text("(kicad_sch)", encoding="utf-8")
    assert "not a KiCad board" in api.open_board(str(tmp_path / "bad.kicad_pcb"))["error"]
    assert "gone.kicad_pcb" in api.open_board(str(tmp_path / "gone.kicad_pcb"))["error"]
    assert "Choose a KiCad" in api.open_board(str(tmp_path / "notes.txt"))["error"]


def test_recent_boards_are_remembered_but_not_the_sample(api, board):
    api.open_board(str(board))
    assert [r["file"] for r in api.start()["recent"]] == [board.name]
    assert "error" not in api.open_sample()
    assert [r["file"] for r in api.start()["recent"]] == [board.name]


def test_altium_board_without_kicad_asks_for_it(api, tmp_path, monkeypatch):
    def missing():
        raise BoardError("not found")
    monkeypatch.setattr("sipi.app.find_kicad_cli", missing)
    assert "KiCad 10" in api.open_board(str(tmp_path / "board.PcbDoc"))["needsKicad"]


def test_target_impedance_is_used_and_remembered(api, board):
    opened = api.open_board(str(board))
    opened["rows"]["loads"] = []
    pair = opened["signals"][0]
    api.check(opened["rows"], opened["extra"], LIMITS, [[pair, 63.0]])
    assert [r.target for r in api._signals[1] if r.name == pair] == [63.0]
    assert api.open_board(str(board))["targets"] == [[pair, 63.0]]


def test_assumed_targets_are_shown_and_can_be_switched_off(api, board):
    opened = api.open_board(str(board))
    assert opened["rules"] == []
    assert [(a["name"], a["ohms"]) for a in opened["assumed"]] == []  # its tracked pairs all have a net class target
    board.with_suffix(".kicad_pro").unlink()
    opened = api.open_board(str(board))
    assert {a["name"]: a["ohms"] for a in opened["assumed"]} == {"HDMI": "100", "MIPI": "100"}
    opened["rows"]["loads"] = []
    api.check(opened["rows"], opened["extra"], dict(LIMITS, typical_targets=False))
    assert not any(r.target for r in api._signals[1])


def test_accepting_and_comparing(api, board, tmp_path):
    opened = api.open_board(str(board))
    opened["rows"]["loads"] = []
    first = api.check(opened["rows"], opened["extra"], LIMITS)
    problem = first["problems"][0]
    assert api.accept(problem["where"], problem["check"], "seen") == {"file": "board.accepted.json"}
    older = tmp_path / "older.kicad_pcb"
    shutil.copy(board, older)
    assert api.compare_with(str(older)) == {"file": "older.kicad_pcb"}
    second = api.check(opened["rows"], opened["extra"], LIMITS)
    assert [p["reason"] for p in second["problems"] if p["where"] == problem["where"] and p["check"] == problem["check"]] == ["seen"]
    assert "Changes since older.kicad_pcb" in second["report"]
    api.accept(problem["where"], problem["check"], None)
    api.compare_with("")
    third = api.check(opened["rows"], opened["extra"], LIMITS)
    assert third["problems"] == first["problems"] and "Changes since" not in third["report"]


def test_factory_layers_are_used_remembered_and_dropped(api, board):
    opened = api.open_board(str(board))
    opened["rows"]["loads"] = []
    names = [f["name"] for f in opened["factories"]]
    assert "JLCPCB 4 layers, JLC04161H-3313" in names and not any("6 layers" in n for n in names) and opened["factory"] is None

    def failing(factory):
        done = api.check(opened["rows"], opened["extra"], LIMITS, (), factory)
        return {p["where"] for p in done["problems"] if p["check"] == "Impedance"}, done["report"]
    own, _ = failing(None)
    built, report = failing({"name": "JLCPCB 4 layers, JLC04161H-3313"})
    assert "CSI1_D1" in own - built and "Built with JLCPCB" in report
    assert api.open_board(str(board))["factory"] == {"name": "JLCPCB 4 layers, JLC04161H-3313"}
    same, report = failing({"layers": [list(layer) for layer in opened["layers"]]})
    assert same == own and "the layers you typed in" in report
    assert "needs a thickness" in api.check(opened["rows"], opened["extra"], LIMITS, (), {"layers": [["", None, None]] + opened["layers"][1:]})["error"]
    failing(None)
    assert api.open_board(str(board))["factory"] is None


@pytest.mark.parametrize("kind, start", [("html", b"<!DOCTYPE"), ("xlsx", b"PK"), ("pdf", b"%PDF-")])
def test_report_is_saved_in_each_form(api, board, tmp_path, monkeypatch, kind, start):
    if kind == "pdf" and not find_browser():
        pytest.skip("needs Edge or Chrome")
    target = tmp_path / f"saved.{kind}"
    monkeypatch.setitem(sys.modules, "webview", SimpleNamespace(FileDialog=SimpleNamespace(SAVE=1)))
    api._window = SimpleNamespace(create_file_dialog=lambda *a, **k: [str(target)], confirm_close=False)
    opened = api.open_board(str(board))
    opened["rows"]["loads"] = []
    api.check(opened["rows"], opened["extra"], LIMITS)
    assert api.save_report(kind) == {"file": str(target)}
    assert target.read_bytes().startswith(start)
