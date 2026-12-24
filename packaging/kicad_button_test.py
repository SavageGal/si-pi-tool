"""Install the KiCad button the way a user does, on Windows, and press on what it runs.

kicad_button_test.py board.kicad_pcb folder

KiCad itself makes the button's Python environment from requirements.txt. The
test waits for that, then runs the button's program with it against the open board.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from PIL import ImageGrab
from pywinauto import Desktop

PLUGIN = "com.github.savagegal.sipi"


def answer_questions(process):
    """Click through what KiCad asks at its first start, and say what it was."""
    for window in Desktop(backend="win32").windows(process=process, visible_only=True):
        try:
            buttons = {b.window_text().replace("&", ""): b for b in window.descendants(class_name="Button") if b.is_visible()}
            if window.window_text().endswith("PCB Editor") or not buttons:
                continue
            print("KiCad shows", repr(window.window_text()), sorted(buttons), flush=True)
            for name in ("Finish", "Next >", "OK", "Yes", "Continue", "Close", "Cancel"):
                if name in buttons and buttons[name].is_enabled():
                    buttons[name].click()
                    break
        except Exception as error:  # the window may close meanwhile
            print("  ", type(error).__name__, error, flush=True)


def main(board, folder):
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    documents = Path(subprocess.run(["powershell", "-Command", "[Environment]::GetFolderPath('MyDocuments')"],
                                    capture_output=True, text=True, check=True).stdout.strip())
    source = Path(__file__).resolve().parent.parent / "kicad-plugin"
    shutil.copytree(source, documents / "KiCad" / "10.0" / "plugins" / "kicad-plugin", dirs_exist_ok=True)
    settings = Path(os.environ["APPDATA"]) / "kicad" / "10.0"
    settings.mkdir(parents=True, exist_ok=True)
    (settings / "kicad_common.json").write_text(json.dumps({"api": {"enable_server": True}}), encoding="utf-8")
    work = Path(tempfile.mkdtemp())
    for file in Path(board).parent.glob("*.kicad_p*"):
        shutil.copy(file, work)
    editor = next(Path(os.environ["ProgramFiles"]).glob("KiCad/*/bin/pcbnew.exe"))
    app = subprocess.Popen([str(editor), str(work / Path(board).name)])
    environment = Path(os.environ["LOCALAPPDATA"]) / "KiCad" / "10.0" / "python-environments" / PLUGIN
    code = "from kipy import KiCad; print(KiCad().get_board().name)"
    try:
        end, python = time.monotonic() + 420, None
        while True:
            time.sleep(5)
            ImageGrab.grab().save(folder / "kicad.png")
            python = python or next((p for p in environment.rglob("python.exe")), None)
            ready = python and subprocess.run([str(python), "-c", "import sipi.share, kipy"], capture_output=True).returncode == 0
            if ready:
                found = subprocess.run([str(python), "-c", code], capture_output=True, text=True)
                if found.returncode == 0:
                    break
                print("KiCad is not ready:", found.stderr.strip().splitlines()[-1:])
            if time.monotonic() > end:
                raise SystemExit(f"KiCad did not get ready. Environment: {python}, packages there: {bool(ready)}")
            answer_questions(app.pid)
        print("KiCad made the environment and has the board open:", found.stdout.strip())
        done = subprocess.run([str(python), str(source / "check_board.py")], capture_output=True, text=True, timeout=400)
        print(done.stdout[-300:], done.stderr[-2000:])
        reports = list(Path(tempfile.gettempdir()).glob("sipi-*/report.html"))
        marks = [json.loads(f.read_text()) for f in Path(tempfile.gettempdir()).glob("sipi-marks-*.json")]
        assert reports and "Signal checks" in reports[0].read_text(encoding="utf-8"), "no report"
        assert marks and len(marks[0]) > 10, "no marks"
        print(f"The button made a report and put {len(marks[0])} problems on the board")
    finally:
        ImageGrab.grab().save(folder / "kicad.png")
        app.poll() is None and subprocess.run(["taskkill", "/T", "/F", "/PID", str(app.pid)], capture_output=True)


if __name__ == "__main__":
    main(*sys.argv[1:])
