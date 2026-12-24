"""The toolbar button in KiCad's PCB Editor: check the open board and show the report."""

import io
import shutil
import tempfile
import webbrowser
from contextlib import redirect_stderr
from html import escape
from pathlib import Path

from kipy import KiCad

from sipi.cli import main


def check(folder):
    """Write the report, or a page that says what went wrong, and return its path."""
    report = folder / "report.html"
    board = KiCad().get_board()
    name = Path(board.name).name
    # The text holds the edits that are not saved yet. KiCad's save_as would
    # rewrite the user's project file, so it is not used here.
    copy = folder / name
    copy.write_text(board.get_as_string(), encoding="utf-8")
    original = Path(board.get_project().path) / name
    project = original.with_suffix(".kicad_pro")
    if project.is_file():
        shutil.copy(project, folder)
    arguments = [str(copy), "--html", str(report)]
    power = original.with_suffix(".power.json")
    if power.is_file():
        arguments += ["--power", str(power)]
    errors = io.StringIO()
    with redirect_stderr(errors):
        code = main(arguments)
    if code == 2:
        raise RuntimeError(errors.getvalue().strip() or "The board could not be checked.")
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
