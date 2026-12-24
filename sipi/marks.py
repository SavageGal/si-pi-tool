"""Where the open problems are, for KiCad and Altium to show on the board itself.

The file has one line for the board's name, one for a message that is empty
when all is well, and then one line for each mark with tabs in between: x and y
in micrometres as the board's own program counts them, a short label, and the
whole text.
"""

import math
from dataclasses import dataclass
from typing import Tuple


@dataclass
class Mark:
    shown: Tuple[float, float]  # mm, as the board's own program gives it
    label: str
    text: str


def find_marks(board, results, reviewed):
    """(marks, how many problems have no place on the board)."""
    nets = {r.name: set(r.nets) for r in results}
    parts = {p.reference: p.at for p in board.parts}
    marks, unplaced = [], 0
    for problem in reviewed.problems:
        label = f"{problem.where}: {problem.check}"
        if problem.at:
            # A text after those with a place speaks of the problem as a whole.
            rest = "".join(f" {t}" for t in problem.texts[len(problem.at):])
            marks += [Mark(board.shown(at), label, text + rest) for at, text in zip(problem.at, problem.texts)]
            continue
        at = _longest_track(board, nets[problem.where]) if problem.where in nets else parts.get(problem.where.split(" on ")[0])
        if at is None:
            unplaced += 1
        else:
            marks.append(Mark(board.shown(at), label, " ".join(problem.texts)))
    return sorted(marks, key=lambda m: m.shown), unplaced


def _longest_track(board, nets):
    """The middle of the longest straight piece, for problems of a whole signal."""
    track = max((t for t in board.tracks if t.net in nets), key=lambda t: math.dist(t.start, t.end), default=None)
    return track and ((track.start[0] + track.end[0]) / 2, (track.start[1] + track.end[1]) / 2)


def write_marks(path, name, board, results, reviewed, encoding="utf-8"):
    """Write the file and return how many marks it has."""
    marks, unplaced = find_marks(board, results, reviewed)
    message = ""
    if board.program == "Altium" and board.origin is None:
        marks, message = [], "The places could not be matched to this board's coordinates. The report still has every problem."
    elif unplaced:
        message = f"{unplaced} more problem{'s have' if unplaced > 1 else ' has'} no place on the board. See the report."
    lines = [name, message]
    for mark in marks:
        fields = [f"{round(mark.shown[0] * 1000)}", f"{round(mark.shown[1] * 1000)}", mark.label, mark.text]
        lines.append("\t".join(" ".join(f.split()) for f in fields))
    part = path.with_name(path.name + ".part")  # the other program must not read half a file
    part.write_text("\n".join(lines) + "\n", encoding=encoding, errors="replace")
    part.replace(path)
    return len(marks)
