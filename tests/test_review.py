import json

import pytest

from sipi.cli import main
from sipi.model import Track
from sipi.report import html_report, text_report
from sipi.review import AcceptedFileError, accept, compare, find_problems, read_accepted, review
from sipi.signal import Limits, check_signals
from tests.test_app import SAMPLE
from tests.test_signal import SOLID, board

LIMITS = Limits()


def changes(old, new):
    found, same = compare((check_signals(old), []), (check_signals(new), []), LIMITS)
    return [(c[0], c[2]) for c in found], same


def test_new_fixed_worse_and_better():
    good, bad, worse = board(SOLID), board(SOLID, length=(20, 19)), board(SOLID, length=(20, 17))
    assert changes(good, bad) == ([("New", "Length mismatch")], 0)
    assert changes(bad, good) == ([("Fixed", "Length mismatch")], 0)
    assert changes(bad, worse) == ([("Worse", "Length mismatch")], 0)
    assert changes(worse, bad) == ([("Better, still fails", "Length mismatch")], 0)
    assert changes(bad, bad) == ([], 1)


def test_a_problem_is_only_fixed_if_the_check_ran_and_passed():
    bad = board(SOLID, width=0.3)
    without = board(SOLID, width=0.3)
    without.stackup = []
    assert ("Not checked now", "Impedance") in changes(bad, without)[0]
    gone = board(SOLID)
    gone.nets, gone.tracks = ["CLK"], [Track((0, 0), (20, 0), 0.12, "F.Cu", "CLK")]
    assert changes(bad, gone)[0] == [("No longer there", "Impedance")]


def test_accepted_problem_stops_failing_until_it_gets_worse(tmp_path):
    file = tmp_path / "board.accepted.json"
    results = check_signals(board(SOLID, length=(20, 19)))
    (problem,) = find_problems(results, LIMITS)
    accept(file, problem, "slow signal")
    after, _, found = review(results, LIMITS, (), read_accepted(file))
    assert after[0].status == "accepted" and not found.problems
    assert results[0].status == "fail"  # the originals are kept for comparing
    assert "slow signal" in text_report(board(SOLID), after, LIMITS, (), found)

    worse = check_signals(board(SOLID, length=(20, 18)))
    after, _, found = review(worse, LIMITS, (), read_accepted(file))
    assert after[0].status == "fail" and "it is worse now" in found.problems[0].texts[-1]

    _, _, found = review(check_signals(board(SOLID)), LIMITS, (), read_accepted(file))
    assert [e["where"] for e in found.stale] == ["D"]
    accept(file, problem, None)
    assert read_accepted(file) == []


def test_a_reason_cannot_put_code_in_the_report(tmp_path):
    file = tmp_path / "a.json"
    results = check_signals(board(SOLID, length=(20, 19)))
    accept(file, find_problems(results, LIMITS)[0], "<script>x</script>")
    after, power, found = review(results, LIMITS, (), read_accepted(file))
    assert "<script>" not in html_report(board(SOLID), "b", after, LIMITS, power, found)


@pytest.mark.parametrize("text", ["{", "[]", '{"accepted": [{"where": "D"}]}',
                                  '{"accepted": [{"where": "D", "check": "Luck", "size": 1, "reason": "x"}]}'])
def test_a_damaged_list_is_reported(tmp_path, text):
    (tmp_path / "a.json").write_text(text, encoding="utf-8")
    with pytest.raises(AcceptedFileError):
        read_accepted(tmp_path / "a.json")


def test_command_line_accepts_and_compares(tmp_path, capsys):
    accepted = tmp_path / "accepted.json"
    name = "/Channel 1/HDMI1_CLK"
    main([str(SAMPLE), "--accepted", str(accepted), "--accept", name, "impedance", "short", "--compare", str(SAMPLE)])
    said = capsys.readouterr().out
    assert json.loads(accepted.read_text(encoding="utf-8"))["accepted"][0]["reason"] == "short"
    assert f"CHANGES SINCE {SAMPLE.name.upper()}" in said and "are the same as before" in said
    assert "ACCEPTED" in said
    assert main([str(SAMPLE), "--accepted", str(accepted), "--accept", "Nope", "vias", "x"]) == 2
