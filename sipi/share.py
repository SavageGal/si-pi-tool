"""Save a report as PDF or as a spreadsheet."""

import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from openpyxl import Workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Alignment, Font
from openpyxl.utils import get_column_letter

# These columns hold names, even where a name looks like a number.
NAMES = {"Signal", "Net", "Part", "Pair", "Layer", "Where", "Type", "Material", "Net class", "Reason", "Capacitors"}
WAIT = 90  # seconds for the browser


class ShareError(ValueError):
    """The report could not be saved that way."""


def find_browser():
    """Edge or Chrome, which turn the web page into a PDF. Windows 10 and 11 come with Edge."""
    if sys.platform == "win32":
        folders = [os.environ.get(n) for n in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA")]
        places = [Path(f) / p for p in (r"Microsoft\Edge\Application\msedge.exe", r"Google\Chrome\Application\chrome.exe")
                  for f in folders if f]
    elif sys.platform == "darwin":
        places = [Path(f"/Applications/{n}.app/Contents/MacOS/{n}") for n in ("Google Chrome", "Microsoft Edge", "Chromium")]
    else:
        names = ("google-chrome", "chromium", "chromium-browser", "microsoft-edge")
        places = [Path(p) for p in map(shutil.which, names) if p]
    return next((str(p) for p in places if p.is_file()), None)


def write_pdf(path, html):
    """Print the report's web page to a PDF."""
    browser = find_browser()
    other = "Save the report as a web page instead, open it and print it to PDF."
    if not browser:
        raise ShareError(f"Saving a PDF needs Microsoft Edge or Google Chrome, and neither was found. {other}")
    # Its own profile keeps this apart from a browser that is already open.
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) if sys.version_info >= (3, 10) else tempfile.TemporaryDirectory() as folder:
        page, made = Path(folder) / "report.html", Path(folder) / "report.pdf"
        page.write_text(html, encoding="utf-8")
        command = [browser, "--headless=new", "--disable-gpu", "--no-first-run", "--disable-extensions", "--no-pdf-header-footer",
                   f"--user-data-dir={Path(folder) / 'profile'}", f"--print-to-pdf={made}", page.as_uri()]
        if hasattr(os, "geteuid") and os.geteuid() == 0:
            command.insert(1, "--no-sandbox")  # Chrome does not start as root without it
        try:
            subprocess.run(command, capture_output=True, timeout=WAIT, stdin=subprocess.DEVNULL,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except subprocess.TimeoutExpired:
            pass  # it may still have written the file
        if not made.is_file() or made.read_bytes()[:5] != b"%PDF-":
            raise ShareError(f"{Path(browser).stem} did not make the PDF. {other}")
        shutil.copyfile(made, path)


def _number(text):
    """(value, number format) for a number, which may end in % or in the star of an estimate."""
    found = re.fullmatch(r"(-?\d+(?:\.(\d+))?)([%*]?)", text)
    if not found:
        return None
    digits = "0." + "0" * len(found[2]) if found[2] else "0"
    if found[3] == "%":
        return float(found[1]) / 100, digits + "%"
    return float(found[1]), digits + ('"*"' if found[3] else "")


def write_spreadsheet(path, title, facts, tables):
    """One sheet for each table, with numbers as numbers, after a first sheet about the board."""
    book = Workbook()
    first = book.active
    first.title = "About"
    for line in (title, *facts):
        _put(first, first.max_row + (first.max_row > 1 or first["A1"].value is not None), 1, line)
    first["A1"].font = Font(bold=True, size=14)
    first.column_dimensions["A"].width = 100
    for name, note, headings, rows in tables:
        sheet = book.create_sheet(_sheet_name(name, book.sheetnames))
        for i, heading in enumerate(headings, 1):
            _put(sheet, 1, i, heading).font = Font(bold=True)
        for y, row in enumerate(rows, 2):
            for x, text in enumerate(row):
                number = None if headings[x] in NAMES else _number(text)
                if number:
                    sheet.cell(y, x + 1, number[0]).number_format = number[1]
                else:
                    _put(sheet, y, x + 1, text)
        for i, heading in enumerate(headings):
            longest = max([len(heading), *(len(r[i]) for r in rows)])
            sheet.column_dimensions[get_column_letter(i + 1)].width = min(longest + 3, 90)
            if longest > 87:
                for y in range(2, len(rows) + 2):
                    sheet.cell(y, i + 1).alignment = Alignment(wrap_text=True, vertical="top")
        sheet.freeze_panes = "B2"
        if rows:
            sheet.auto_filter.ref = f"A1:{get_column_letter(len(headings))}{len(rows) + 1}"
        else:
            _put(sheet, 2, 1, "None found.")
        if note:
            _put(sheet, max(len(rows), 1) + 3, 1, note)
    book.save(path)


def _put(sheet, row, column, text):
    """Write text as text, so that a net named =A1 is not taken for a formula."""
    cell = sheet.cell(row, column, ILLEGAL_CHARACTERS_RE.sub("", text))
    cell.data_type = "s"
    return cell


def _sheet_name(title, taken):
    name = base = re.sub(r"[\[\]:*?/\\]", " ", title).strip("' ")[:31]
    count = 2
    while name.lower() in (t.lower() for t in taken):
        name, count = f"{base[:28]} {count}", count + 1
    return name
