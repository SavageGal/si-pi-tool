"""The toolbar button in KiCad's PCB Editor: check the open board and show the report."""

import hashlib
import io
import json
import shutil
import sys
import tempfile
import webbrowser
from contextlib import redirect_stderr
from html import escape
from pathlib import Path

from kipy import KiCad
from kipy.errors import ApiError
from kipy.proto.board.board_commands_pb2 import DrcSeverity, InjectDrcError, InjectDrcErrorResponse
from kipy.proto.common.types import KIID

from sipi.cli import main


def show_marks(kicad, board, original, marks):
    """Put the problems in KiCad's list of design rule violations, in place of those from the last run."""
    key = hashlib.sha256(str(original).encode()).hexdigest()[:16]
    memory = Path(tempfile.gettempdir()) / f"sipi-marks-{key}.json"
    try:
        old = json.loads(memory.read_text(encoding="utf-8"))
        # One that was already deleted in KiCad is no problem.
        board.remove_items_by_id([KIID(value=i) for i in old])
    except (OSError, ValueError, ApiError):
        pass
    shown = []
    try:
        for line in marks.read_text(encoding="utf-8").splitlines()[2:]:
            x, y, label, text = line.split("\t")
            command = InjectDrcError(severity=DrcSeverity.DRS_WARNING, message=f"sipi: {label}. {text}")
            command.board.CopyFrom(board.document)
            command.position.x_nm, command.position.y_nm = int(x) * 1000, int(y) * 1000
            shown.append(kicad._client.send(command, InjectDrcErrorResponse).marker.value)
    finally:
        memory.write_text(json.dumps(shown), encoding="utf-8")


def check(folder):
    """Write the report, or a page that says what went wrong, and return its path."""
    report, marks = folder / "report.html", folder / "marks.txt"
    kicad = KiCad()
    board = kicad.get_board()
    name = Path(board.name).name
    # The text holds the edits that are not saved yet. KiCad's save_as would
    # rewrite the user's project file, so it is not used here.
    copy = folder / name
    copy.write_text(board.get_as_string(), encoding="utf-8")
    original = Path(board.get_project().path) / name
    project = original.with_suffix(".kicad_pro")
    if project.is_file():
        shutil.copy(project, folder)
    arguments = [str(copy), "--html", str(report), "--marks", str(marks),
                 "--accepted", str(original.with_suffix(".accepted.json"))]
    power = original.with_suffix(".power.json")
    if power.is_file():
        arguments += ["--power", str(power)]
    errors = io.StringIO()
    with redirect_stderr(errors):
        code = main(arguments)
    if code == 2:
        raise RuntimeError(errors.getvalue().strip() or "The board could not be checked.")
    try:
        show_marks(kicad, board, original, marks)
    except ApiError as error:  # the report is complete without them
        print(f"The problems could not be marked on the board: {error}", file=sys.stderr)
    return report


def problem_page(folder, error):
    page = folder / "problem.html"
    page.write_text("<!DOCTYPE html><meta charset=utf-8><title>sipi</title>"
                    "<body style='font:16px system-ui;max-width:40em;margin:3em auto;padding:0 1em'>"
                    f"<h1>The board was not checked</h1><p>{escape(str(error) or type(error).__name__)}</p>",
                    encoding="utf-8")
    return page


if __name__ == "__main__":
    # The browser reads the page after this program ends, so the folder stays.
    target = Path(tempfile.mkdtemp(prefix="sipi-"))
    try:
        shown = check(target)
    except Exception as error:  # KiCad shows no output, so any failure needs a page
        shown = problem_page(target, error)
    webbrowser.open(shown.as_uri())
