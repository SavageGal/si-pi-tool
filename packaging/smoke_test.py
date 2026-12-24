"""Click through the packaged Windows program: smoke_test.py sipi.exe folder [board.PcbDoc]

It drives the real window through its browser debugging port, and leaves
screenshots in the folder.
"""

import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from PIL import ImageGrab
from playwright.sync_api import sync_playwright

PORT = 9333


def attach(playwright, seconds=90):
    end = time.monotonic() + seconds
    while True:
        try:
            browser = playwright.chromium.connect_over_cdp(f"http://127.0.0.1:{PORT}")
            pages = [p for c in browser.contexts for p in c.pages]
            if pages:
                return pages[0]
        except Exception:
            if time.monotonic() > end:
                raise
        time.sleep(0.5)


def checked(page, seconds=240):
    page.wait_for_selector("#export:enabled", timeout=1000 * seconds)
    page.wait_for_timeout(700)
    return page.inner_text("#state")


def main(program, folder, altium=None):
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    data = tempfile.mkdtemp()
    marks = Path(data) / "marks.txt"
    env = dict(os.environ, SIPI_DEBUG_PORT=str(PORT), LOCALAPPDATA=data)
    began = time.monotonic()
    app = subprocess.Popen([program, *([str(Path(altium).resolve()), "--marks", str(marks)] if altium else [])], env=env)
    try:
        with sync_playwright() as p:
            page = attach(p)
            if altium:
                print("Altium:", checked(page, 400), "|", page.inner_text("#title"))
                assert page.inner_text("#file").lower().endswith(".pcbdoc")
                name, message, *lines = marks.read_text(encoding="mbcs").splitlines()
                assert name == Path(altium).name and not message and lines
                print(len(lines), "marks for Altium, such as", lines[0])
                ImageGrab.grab().save(folder / "altium.png")
                return
            page.wait_for_selector("#open:enabled", timeout=60000)
            print(f"ready after {time.monotonic() - began:.1f} s")
            ImageGrab.grab().save(folder / "start.png")
            page.click("#sample")
            print("sample:", checked(page))
            report = page.frame_locator("#report")
            assert report.get_by_role("heading", name="Voltage drop").count() == 1
            assert "The worst pin gets" not in report.locator("body").inner_text()
            ImageGrab.grab().save(folder / "sample.png")

            page.locator("#loads input[type=number]").first.fill("20000")
            page.click("#run")
            page.wait_for_selector("#busy", state="hidden", timeout=240000)
            page.wait_for_timeout(700)
            assert "The worst pin gets" in report.locator("body").inner_text()
            page.click("#save")
            page.wait_for_function("document.querySelector('#state').textContent.startsWith('Saved')")
            saved = next(Path(data).glob("sipi/sample-*/*.power.json")).read_text(encoding="utf-8")
            assert '"amps": 20' in saved
            print("changed a current, checked again and saved")

            page.locator("#d-factory summary").click()
            page.select_option("#factory", "JLCPCB 4 layers, JLC04161H-3313")
            page.click("#run")
            page.wait_for_selector("#busy", state="hidden", timeout=240000)
            page.wait_for_timeout(700)
            assert report.get_by_role("heading", name="Built with JLCPCB").count() == 1
            ImageGrab.grab().save(folder / "factory.png")
            for button, ending in (("Spreadsheet", "xlsx"), ("PDF", "pdf")):
                page.click("#export")
                page.click(f"#ask button:has-text('{button}')")
                time.sleep(4)  # Windows' own window for saving, which starts in the board's folder
                ImageGrab.grab().save(folder / f"save-{ending}.png")
                subprocess.run(["powershell", "-Command", "(New-Object -ComObject WScript.Shell).SendKeys('{ENTER}')"], check=True)
                page.wait_for_function("document.querySelector('#state').textContent.startsWith('Report saved')", timeout=120000)
                made = next(Path(data).glob(f"sipi/sample-*/*-report.{ending}"))
                assert made.stat().st_size > 5000
                shutil.copy(made, folder)
                page.evaluate("document.querySelector('#state').textContent = ''")
            print("used a factory's layers and saved a spreadsheet and a PDF")
    except Exception:
        ImageGrab.grab().save(folder / "failed.png")
        print("the program", "is still running" if app.poll() is None else f"stopped with {app.returncode}")
        raise
    finally:
        app.poll() is None and subprocess.run(["taskkill", "/T", "/F", "/PID", str(app.pid)], capture_output=True)


if __name__ == "__main__":
    main(*sys.argv[1:])
