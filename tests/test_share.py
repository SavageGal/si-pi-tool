import openpyxl
import pytest

import sipi.share
from sipi.share import ShareError, find_browser, write_pdf, write_spreadsheet


def test_spreadsheet_has_numbers_as_numbers_and_names_as_text(tmp_path):
    file = tmp_path / "r.xlsx"
    rows = [["=1+1", "pass", "88.10", "5*", "36%", "-"], ["12", "fail", "-3", "7", "100%", "2 to 3"]]
    tables = [("Voltage: drop/one", "A note.", ["Net", "Result", "mA", "Guess", "Share", "Range"], rows),
              ("Voltage: drop/one", "", ["Net"], [])]
    write_spreadsheet(file, "=Board", ["facts\x07"], tables)
    book = openpyxl.load_workbook(file)
    about, sheet, empty = book
    assert about["A1"].value == "=Board" and about["A1"].data_type == "s" and about["A2"].value == "facts"
    assert [c.value for c in sheet[2]] == ["=1+1", "pass", 88.1, 5, 0.36, "-"] and sheet["A2"].data_type == "s"
    assert [c.value for c in sheet[3]] == ["12", "fail", -3, 7, 1, "2 to 3"]
    assert sheet["C2"].number_format == "0.00" and sheet["D2"].number_format == '0"*"' and sheet["E2"].number_format == "0%"
    assert sheet["A5"].value == "A note." and empty["A2"].value == "None found."


@pytest.mark.skipif(not find_browser(), reason="needs Edge or Chrome")
def test_pdf_is_made(tmp_path):
    file = tmp_path / "naïve name.pdf"
    write_pdf(file, "<!DOCTYPE html><title>t</title><h1>Hello</h1>")
    assert file.read_bytes().startswith(b"%PDF-") and file.stat().st_size > 1000


def test_no_browser_is_explained_and_leaves_no_file(tmp_path, monkeypatch):
    monkeypatch.setattr(sipi.share, "find_browser", lambda: None)
    with pytest.raises(ShareError, match="web page"):
        write_pdf(tmp_path / "r.pdf", "")
    assert not list(tmp_path.iterdir())
