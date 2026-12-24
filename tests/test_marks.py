import pytest

from sipi.cli import main
from sipi.marks import find_marks, write_marks
from sipi.model import Track
from sipi.review import Problem, Review, review
from sipi.signal import Limits, check_signals
from tests.test_app import SAMPLE
from tests.test_signal import SOLID, board


def marked(b):
    results, _, found = review(check_signals(b), Limits())
    return find_marks(b, results, found)


def test_a_whole_signal_is_marked_on_its_longest_track():
    b = board(SOLID, length=(20, 19))
    marks, unplaced = marked(b)
    assert unplaced == 0 and [m.label for m in marks] == ["D: Length mismatch"]
    longest = max((t for t in b.tracks), key=lambda t: abs(t.end[0] - t.start[0]))
    assert marks[0].shown == pytest.approx(((longest.start[0] + longest.end[0]) / 2, longest.start[1]))


def test_altium_boards_get_altium_coordinates(tmp_path):
    b = board(SOLID, length=(20, 19))
    (before,), _ = marked(b)
    b.program, b.origin = "Altium", (100.0, 50.0)
    (after,), _ = marked(b)
    assert after.shown == pytest.approx((before.shown[0] - 100, 50 - before.shown[1]))
    b.origin = None  # then every place would be wrong
    results, _, found = review(check_signals(b), Limits())
    assert write_marks(tmp_path / "m", "b.PcbDoc", b, results, found) == 0
    assert "could not be matched" in (tmp_path / "m").read_text().splitlines()[1]


def test_problems_with_places_get_one_mark_each_and_lost_ones_are_counted():
    b = board(SOLID)
    found = Review([Problem("D", "Vias", 2, "", ["One.", "Two.", "Worse now."], [(1, 1), (2, 2)]),
                    Problem("U99 on VCC", "Capacitors", 1, "", ["None."])])
    marks, unplaced = find_marks(b, check_signals(b), found)
    assert [(m.shown, m.text) for m in marks] == [((1, 1), "One. Worse now."), ((2, 2), "Two. Worse now.")]
    assert unplaced == 1


def test_the_file_has_four_fields_for_every_open_problem(tmp_path):
    file = tmp_path / "marks.txt"
    main([str(SAMPLE), "--marks", str(file)])
    name, message, *lines = file.read_text(encoding="utf-8").splitlines()
    assert name == SAMPLE.name and message == "" and lines
    for line in lines:
        x, y, label, text = line.split("\t")
        assert 0 < int(x) < 400_000 and 0 < int(y) < 300_000 and label and text
